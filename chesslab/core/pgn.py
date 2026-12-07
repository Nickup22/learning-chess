"""PGN (Portable Game Notation) reading and writing.

Supports tag pairs, comments ({...} and ;), NAGs and suffix annotations (!, ?, !? ...),
nested variations (parsed and skipped, the mainline is kept), SetUp/FEN starting
positions and multi-game files. Clock (`[%clk]`) and eval (`[%eval]`) comments
are preserved as ordinary comments and can be read back with helpers below.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .board import STARTING_FEN, Board, IllegalMoveError, InvalidFenError, Move

SEVEN_TAG_ROSTER = ("Event", "Site", "Date", "Round", "White", "Black", "Result")
RESULTS = ("1-0", "0-1", "1/2-1/2", "*")
_SUFFIX_NAGS = {"!": 1, "?": 2, "!!": 3, "??": 4, "!?": 5, "?!": 6}
NAG_SYMBOLS = {v: k for k, v in _SUFFIX_NAGS.items()}

_TOKEN_RE = re.compile(r"""
    (?P<tag>\[\s*(?P<tagname>[A-Za-z0-9_+#=:-]+)\s+"(?P<tagvalue>(?:[^"\\]|\\.)*)"\s*\])
  | (?P<comment>\{(?P<commenttext>[^}]*)\})
  | (?P<linecomment>;[^\n]*)
  | (?P<escape>^%[^\n]*)
  | (?P<open>\()
  | (?P<close>\))
  | (?P<nag>\$(?P<nagnum>\d+))
  | (?P<result>1-0|0-1|1/2-1/2|\*)
  | (?P<movenum>\d+\s*\.(?:\s*\.)*)
  | (?P<suffix>[!?]{1,2})
  | (?P<san>(?:O-O-O|O-O|0-0-0|0-0|[NBRQK]?[a-h]?[1-8]?x?[a-h][1-8](?:=?[NBRQnbrq])?|--|Z0)[+#]?)
  | (?P<ws>\s+)
  | (?P<junk>[^\s\[\]{}();]+)
""", re.VERBOSE | re.MULTILINE)


class PgnError(ValueError):
    pass


@dataclass
class PgnGame:
    """A game: headers plus the mainline moves with per-move comments and NAGs."""

    headers: dict = field(default_factory=dict)
    moves: list = field(default_factory=list)          # list[Move]
    comments: dict = field(default_factory=dict)       # ply index (1-based, after move) -> text; 0 = before first move
    nags: dict = field(default_factory=dict)           # ply index -> list[int]

    @property
    def initial_fen(self) -> str:
        return self.headers.get("FEN") or STARTING_FEN

    @property
    def result(self) -> str:
        return self.headers.get("Result", "*")

    def board(self) -> Board:
        """The final position."""
        board = Board(self.initial_fen)
        for m in self.moves:
            board.push(m)
        return board

    def san_moves(self) -> list[str]:
        return Board(self.initial_fen).variation_san(self.moves)

    def uci_moves(self) -> list[str]:
        return [m.uci() for m in self.moves]

    def to_pgn(self, wrap: int = 80, comments: bool = True) -> str:
        return write_pgn(self, wrap=wrap, comments=comments)


def _unescape(value: str) -> str:
    return value.replace('\\"', '"').replace("\\\\", "\\")


def _escape(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def read_games(text: str, strict: bool = False):
    """Parse every game in a PGN text.

    Yields PgnGame objects. Games with errors (illegal moves, bad FEN) are skipped
    and reported as PgnError instances in the yielded stream when ``strict`` is
    False; with ``strict`` the first error is raised.
    """
    game = PgnGame()
    board = None
    in_movetext = False
    depth = 0           # variation nesting depth
    error = None
    last_ply_comment_target = 0

    def finish():
        nonlocal game, board, in_movetext, depth, error, last_ply_comment_target
        result = None
        if error is not None:
            result = error
        elif game.headers or game.moves:
            game.headers.setdefault("Result", "*")
            for tag in SEVEN_TAG_ROSTER:
                game.headers.setdefault(tag, "?" if tag != "Result" else "*")
            result = game
        game, board, in_movetext, depth, error, last_ply_comment_target = PgnGame(), None, False, 0, None, 0
        return result

    for m in _TOKEN_RE.finditer(text):
        kind = m.lastgroup
        if kind in ("ws", "linecomment", "escape"):
            continue
        if kind == "tag":
            if in_movetext:
                done = finish()
                if done is not None:
                    if strict and isinstance(done, PgnError):
                        raise done
                    yield done
            if error is None:
                game.headers[m.group("tagname")] = _unescape(m.group("tagvalue"))
            continue
        if kind == "result" and depth == 0:
            if error is None:
                game.headers["Result"] = m.group("result")
            done = finish()
            if done is not None:
                if strict and isinstance(done, PgnError):
                    raise done
                yield done
            continue

        in_movetext = True
        if error is not None:
            continue
        if board is None:
            try:
                fen = game.headers.get("FEN") or STARTING_FEN
                board = Board(fen)
            except InvalidFenError as exc:
                error = PgnError(f"bad FEN tag: {exc}")
                continue

        if kind == "open":
            depth += 1
        elif kind == "close":
            depth = max(0, depth - 1)
        elif depth > 0:
            continue
        elif kind == "comment":
            text_ = " ".join(m.group("commenttext").split())
            ply = len(game.moves)
            if text_:
                game.comments[ply] = (game.comments[ply] + " " + text_) if ply in game.comments else text_
        elif kind == "nag":
            game.nags.setdefault(len(game.moves), []).append(int(m.group("nagnum")))
        elif kind == "suffix":
            nag = _SUFFIX_NAGS.get(m.group("suffix"))
            if nag and game.moves:
                game.nags.setdefault(len(game.moves), []).append(nag)
        elif kind == "san":
            token = m.group("san")
            if token in ("--", "Z0"):
                error = PgnError("null moves are not supported")
                continue
            try:
                move = board.parse_san(token)
            except IllegalMoveError as exc:
                error = PgnError(f"move {len(game.moves) // 2 + 1}: {exc}")
                continue
            board.push(move)
            game.moves.append(move)
        elif kind == "junk":
            if m.group(0).lower() in ("e.p.", "ep"):
                continue
            error = PgnError(f"unexpected token {m.group(0)!r}")
        # movenum: ignored

    done = finish()
    if done is not None:
        if strict and isinstance(done, PgnError):
            raise done
        yield done


def read_game(text: str) -> PgnGame:
    """Parse exactly the first game of a PGN text (raises PgnError on problems)."""
    for item in read_games(text, strict=True):
        return item
    raise PgnError("no game found")


def write_pgn(game: PgnGame, wrap: int = 80, comments: bool = True) -> str:
    headers = dict(game.headers)
    lines = []
    for tag in SEVEN_TAG_ROSTER:
        value = headers.pop(tag, "*" if tag == "Result" else "?")
        lines.append(f'[{tag} "{_escape(value)}"]')
    headers.pop("SetUp", None)
    headers.pop("FEN", None)
    if game.initial_fen != STARTING_FEN:
        lines.append('[SetUp "1"]')
        lines.append(f'[FEN "{_escape(game.initial_fen)}"]')
    for tag, value in headers.items():
        lines.append(f'[{tag} "{_escape(value)}"]')

    tokens = []
    board = Board(game.initial_fen)
    if comments and game.comments.get(0):
        tokens.append("{" + game.comments[0].replace("}", ")") + "}")
    need_number = True
    for i, move in enumerate(game.moves, 1):
        san = board.san(move)
        if board.turn == 0:
            san = f"{board.fullmove}. {san}"
        elif need_number:
            san = f"{board.fullmove}... {san}"
        need_number = False
        tokens.append(san)
        board.push(move)
        for nag in game.nags.get(i, ()):
            tokens.append(f"${nag}")
        if comments and game.comments.get(i):
            tokens.append("{" + game.comments[i].replace("}", ")") + "}")
            need_number = True
    tokens.append(game.headers.get("Result", "*"))

    movetext, line = [], ""
    for tok in tokens:
        if line and len(line) + 1 + len(tok) > wrap:
            movetext.append(line)
            line = tok
        else:
            line = f"{line} {tok}" if line else tok
    if line:
        movetext.append(line)
    return "\n".join(lines) + "\n\n" + "\n".join(movetext) + "\n"


# -- comment helpers ---------------------------------------------------------

_CLK_RE = re.compile(r"\[%clk\s+(\d+):(\d+):(\d+(?:\.\d+)?)\]")
_EVAL_RE = re.compile(r"\[%eval\s+(#?-?[\d.]+)[^\]]*\]")


def format_clock(ms: int) -> str:
    """Milliseconds -> h:mm:ss (the [%clk] format)."""
    ms = max(0, int(ms))
    s = ms / 1000
    h, rem = divmod(int(s), 3600)
    m, sec = divmod(rem, 60)
    frac = s - int(s)
    text = f"{h}:{m:02d}:{sec:02d}"
    if frac >= 0.05 and h == 0 and m == 0 and sec < 20:
        text += f".{int(frac * 10)}"
    return text


def parse_clock(comment: str) -> int | None:
    """Extract milliseconds from a [%clk h:mm:ss] comment."""
    m = _CLK_RE.search(comment or "")
    if not m:
        return None
    return int((int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))) * 1000)


def parse_eval(comment: str):
    """Extract an eval from [%eval 0.25] / [%eval #-3]: returns ("cp", int) or ("mate", int)."""
    m = _EVAL_RE.search(comment or "")
    if not m:
        return None
    value = m.group(1)
    if value.startswith("#"):
        return ("mate", int(value[1:]))
    return ("cp", int(round(float(value) * 100)))


def game_from_moves(moves, headers: dict | None = None, fen: str = STARTING_FEN,
                    comments: dict | None = None) -> PgnGame:
    """Build a PgnGame from UCI/SAN move strings (validates every move)."""
    board = Board(fen)
    parsed = []
    for text in moves:
        mv = text if isinstance(text, Move) else board.parse_move(text)
        board.push(mv)
        parsed.append(mv)
    hdrs = dict(headers or {})
    if fen != STARTING_FEN:
        hdrs["SetUp"] = "1"
        hdrs["FEN"] = fen
    return PgnGame(headers=hdrs, moves=parsed, comments=dict(comments or {}))
