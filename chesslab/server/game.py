"""Live games: rules + clocks, independent of networking."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass

from ..core.board import BLACK, COLOR_NAMES, STARTING_FEN, WHITE, Board, IllegalMoveError, InvalidFenError
from ..core.pgn import PgnGame, format_clock, write_pgn
from ..rating import perf_for_time_control

# Statuses: started, aborted, mate, resign, stalemate, timeout, draw (agreement),
# repetition, fifty, insufficient, imported.
FINISHED_DRAW_STATUSES = {"stalemate", "draw", "repetition", "fifty", "insufficient"}
FIRST_MOVE_TIMEOUT = 30.0  # seconds to make the first move before the game is aborted
# Correspondence (заочные) games: days per move instead of a clock.
CORRESPONDENCE_DAYS = (1, 3, 7, 14)
DEFAULT_CORRESPONDENCE_DAYS = 3
DAY = 86400.0
# After a restart the side to move gets at least this long: nobody could move while the server was down.
CORRESPONDENCE_RESTART_GRACE = 12 * 3600.0


def wall_time() -> float:
    """Wall clock for correspondence deadlines: unlike time.monotonic() it survives a restart.
    Tests replace it to jump days ahead."""
    return time.time()


class GameError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class TimeControl:
    base: int      # seconds
    inc: int       # seconds
    days: int = 0  # correspondence: days per move (base and inc are 0 then)

    @staticmethod
    def daily(days) -> "TimeControl":
        """A correspondence time control: one of CORRESPONDENCE_DAYS days per move."""
        if isinstance(days, bool):
            days = None
        try:
            days = int(days)
        except (TypeError, ValueError):
            days = None
        if days not in CORRESPONDENCE_DAYS:
            raise GameError("bad_time_control", "заочная партия: 1, 3, 7 или 14 дней на ход")
        return TimeControl(0, 0, days)

    @staticmethod
    def parse(value) -> "TimeControl | None":
        """'5+3' (minutes + seconds), '1/2+0', {'base': 300, 'inc': 3}; None/'-'/'unlimited' -> no clock;
        '3d', {'days': 3} or 'correspondence' (3 days) -> correspondence."""
        if value in (None, "", "-", "unlimited", "none"):
            return None
        if value in ("correspondence", "daily"):
            return TimeControl.daily(DEFAULT_CORRESPONDENCE_DAYS)
        if isinstance(value, dict) and "days" in value:
            return TimeControl.daily(value.get("days"))
        if isinstance(value, str):
            m = re.match(r"^\s*(\d{1,3})\s*d\s*$", value, re.IGNORECASE)
            if m:
                return TimeControl.daily(m.group(1))
        if isinstance(value, dict):
            try:
                base, inc = int(value.get("base", 0)), int(value.get("inc", 0))
            except (TypeError, ValueError):
                raise GameError("bad_time_control", "invalid time control") from None
        else:
            m = re.match(r"^\s*(\d+(?:\.\d+)?|\d+/\d+)\s*\+\s*(\d+)\s*$", str(value))
            if not m:
                raise GameError("bad_time_control", f"invalid time control: {value!r}")
            minutes = m.group(1)
            if "/" in minutes:
                num, den = minutes.split("/")
                if int(den) == 0:
                    raise GameError("bad_time_control", "invalid time control")
                base = round(int(num) * 60 / int(den))
            else:
                base = round(float(minutes) * 60)
            inc = int(m.group(2))
        if not (0 <= base <= 180 * 60 and 0 <= inc <= 180 and base + inc > 0):
            raise GameError("bad_time_control", "time control out of range")
        return TimeControl(base, inc)

    @property
    def correspondence(self) -> bool:
        return self.days > 0

    @property
    def per_move(self) -> float:
        """Seconds per move of a correspondence game."""
        return self.days * DAY

    @property
    def sort_key(self) -> float:
        """Rough length of the game in seconds, to list fast games first."""
        return self.per_move * 40 if self.days else self.base + 40 * self.inc

    @property
    def name(self) -> str:
        if self.days:
            return f"{self.days}d"
        minutes = self.base / 60
        text = str(int(minutes)) if minutes == int(minutes) else {0.25: "¼", 0.5: "½", 0.75: "¾"}.get(minutes, f"{minutes:g}")
        return f"{text}+{self.inc}"

    @property
    def perf(self) -> str:
        if self.days:
            return "correspondence"
        return perf_for_time_control(self.base, self.inc)

    @property
    def pgn(self) -> str:
        """PGN TimeControl tag: 'base+inc', or '1/seconds' (one move per period) for correspondence."""
        return f"1/{int(self.per_move)}" if self.days else f"{self.base}+{self.inc}"

    def to_json(self) -> dict:
        data = {"base": self.base, "inc": self.inc, "name": self.name}
        if self.days:
            data["days"] = self.days
        return data


def tc_from_row(row) -> TimeControl | None:
    """The time control stored with a game (correspondence games keep tc_base empty)."""
    days = row["tc_days"] if "tc_days" in row.keys() else None
    if days:
        return TimeControl(0, 0, days)
    return TimeControl(row["tc_base"], row["tc_inc"]) if row["tc_base"] is not None else None


@dataclass
class Player:
    id: int | None
    name: str
    rating: int | None = None
    provisional: bool = False
    bot: bool = False
    title: str | None = None
    profile: dict | None = None   # bot profile {"id", "name"} the bot plays this game with

    @property
    def profile_id(self) -> str:
        return self.profile["id"] if self.profile else ""

    def to_json(self) -> dict:
        return {"id": self.id, "name": self.name, "rating": self.rating, "provisional": self.provisional,
                "bot": self.bot, "title": self.title, "profile": self.profile}


def color_name(color: int | None) -> str | None:
    return None if color is None else COLOR_NAMES[color]


def parse_color(name) -> int | None:
    return {"white": WHITE, "black": BLACK, "w": WHITE, "b": BLACK}.get(name)


class LiveGame:
    def __init__(self, game_id: str, white: Player, black: Player, tc: TimeControl | None, rated: bool,
                 initial_fen: str = STARTING_FEN, created_at: float | None = None, extra: dict | None = None):
        self.id = game_id
        self.extra = dict(extra or {})   # assists, tournament, ... (stored as JSON)
        self.players = (white, black)
        self.tc = tc
        self.rated = rated
        self.perf = tc.perf if tc else "correspondence"
        try:
            self.board = Board(initial_fen)
        except InvalidFenError as exc:
            raise GameError("bad_fen", str(exc)) from None
        self.initial_fen = self.board.fen()
        self.fens: list[str] = [self.initial_fen]
        self.moves: list[str] = []
        self.sans: list[str] = []
        self.clock = [tc.base * 1000, tc.base * 1000] if tc and not tc.days else None
        self.clock_log: list[int] = []
        self.turn_started = time.monotonic()
        # Correspondence: wall-clock time (time.time()) by which the side to move must move.
        self.move_deadline: float | None = wall_time() + tc.per_move if tc and tc.days else None
        self.status = "started"
        self.result = "*"
        self.winner: int | None = None
        self.draw_offer: int | None = None
        self.takeback_offer: int | None = None
        self.eval_cache: dict[str, dict] = {}   # fen -> engine eval, for assists
        self.rating_diff: tuple[int, int] | None = None
        self.new_ratings: tuple[int, int] | None = None
        self.created_at = created_at or time.time()
        self.ended_at: float | None = None
        self.rematch_offer: int | None = None

    # -- accessors ---------------------------------------------------------------

    @property
    def white(self) -> Player:
        return self.players[WHITE]

    @property
    def black(self) -> Player:
        return self.players[BLACK]

    @property
    def ply(self) -> int:
        return len(self.moves)

    @property
    def turn(self) -> int:
        return self.board.turn

    @property
    def finished(self) -> bool:
        return self.status != "started"

    @property
    def assists(self) -> bool:
        """Hints, takebacks on demand and live evaluation (casual games against bots)."""
        return bool(self.extra.get("assists"))

    def color_of(self, user_id: int | None) -> int | None:
        if user_id is None:
            return None
        if self.white.id == user_id:
            return WHITE
        if self.black.id == user_id:
            return BLACK
        return None

    @property
    def correspondence(self) -> bool:
        return self.tc is not None and self.tc.correspondence

    @property
    def clock_running(self) -> bool:
        return self.clock is not None and self.ply >= 2 and self.status == "started"

    def remaining(self, color: int, now: float | None = None) -> int | None:
        if self.clock is None:
            return None
        left = self.clock[color]
        if self.clock_running and color == self.turn:
            left -= ((now or time.monotonic()) - self.turn_started) * 1000
        return max(0, int(left))

    def deadline(self) -> float | None:
        """Monotonic time at which the side to move flags (or must make a first move)."""
        if self.status != "started":
            return None
        if self.move_deadline is not None:
            return time.monotonic() + (self.move_deadline - wall_time())
        if self.clock_running:
            return self.turn_started + self.clock[self.turn] / 1000
        if self.ply < 2 and self.tc is not None:
            return self.turn_started + FIRST_MOVE_TIMEOUT
        return None

    def overdue(self) -> bool:
        """A correspondence game whose side to move let the deadline pass."""
        return self.move_deadline is not None and self.status == "started" and wall_time() >= self.move_deadline

    def ensure_time_left(self, seconds: float) -> bool:
        """Correspondence: give the side to move at least `seconds` (after a restart). True if changed."""
        if self.move_deadline is None or self.status != "started":
            return False
        least = wall_time() + seconds
        if self.move_deadline >= least:
            return False
        self.move_deadline = least
        return True

    def legal_moves(self) -> list[str]:
        if self.status != "started":
            return []
        return [m.uci() for m in self.board.legal_moves()]

    # -- actions -------------------------------------------------------------------

    def make_move(self, color: int, text: str, now: float | None = None):
        """Play a move. Returns ("ok", outcome|None) or ("flag", None) when the mover ran out of time."""
        now = now or time.monotonic()
        if self.status != "started":
            raise GameError("game_over", "game is over")
        if color != self.turn:
            raise GameError("not_your_turn", "not your turn")
        if not isinstance(text, str) or len(text) > 12:
            raise GameError("illegal_move", "bad move")
        try:
            move = self.board.parse_move(text)
        except IllegalMoveError as exc:
            raise GameError("illegal_move", str(exc)) from None
        if self.overdue():
            return "flag", None
        if self.clock_running:
            left = self.clock[color] - (now - self.turn_started) * 1000
            if left <= 0:
                self.clock[color] = 0
                return "flag", None
            self.clock[color] = int(left + self.tc.inc * 1000)
        san = self.board.san(move)
        self.board.push(move)
        self.moves.append(move.uci())
        self.sans.append(san)
        self.fens.append(self.board.fen())
        if self.clock is not None:
            self.clock_log.append(self.clock[color])
        if self.draw_offer is not None and self.draw_offer != color:
            self.draw_offer = None
        self.takeback_offer = None
        self.turn_started = now
        if self.move_deadline is not None:
            self.move_deadline = wall_time() + self.tc.per_move
        return "ok", self.board.outcome(claim_draw=True)

    def undo(self, plies: int, now: float | None = None) -> None:
        """Take back the last plies (takeback). Clocks keep their current values."""
        if not 0 < plies <= self.ply:
            raise GameError("bad_request", "нечего отменять")
        if self.clock_running:
            self.clock[self.turn] = self.remaining(self.turn, now)
        for _ in range(plies):
            self.board.pop()
            self.moves.pop()
            self.sans.pop()
            self.fens.pop()
            if self.clock_log:
                self.clock_log.pop()
        self.turn_started = now or time.monotonic()
        if self.move_deadline is not None:
            self.move_deadline = wall_time() + self.tc.per_move
        self.draw_offer = None
        self.takeback_offer = None

    def finish(self, status: str, winner: int | None) -> None:
        if self.clock is not None and self.clock_running:
            self.clock[self.turn] = self.remaining(self.turn)
        self.status = status
        self.winner = winner
        if status == "aborted":
            self.result = "*"
        else:
            self.result = "1/2-1/2" if winner is None else ("1-0" if winner == WHITE else "0-1")
        self.ended_at = time.time()
        self.draw_offer = None

    # -- serialization -------------------------------------------------------------

    def clock_json(self, now: float | None = None):
        if self.clock is None:
            return None
        now = now or time.monotonic()
        return {"white": self.remaining(WHITE, now), "black": self.remaining(BLACK, now),
                "running": self.clock_running}

    def deadline_ms(self) -> int | None:
        """Correspondence: when the side to move runs out of time, in ms since the epoch (for clients)."""
        if self.move_deadline is None or self.status != "started":
            return None
        return int(self.move_deadline * 1000)

    def to_json(self, now: float | None = None) -> dict:
        return {
            "id": self.id,
            "source": "live",
            "white": self.white.to_json(),
            "black": self.black.to_json(),
            "tc": self.tc.to_json() if self.tc else None,
            "perf": self.perf,
            "rated": self.rated,
            "initialFen": self.initial_fen,
            "moves": list(self.moves),
            "san": list(self.sans),
            "fens": list(self.fens),
            "fen": self.board.fen(),
            "turn": color_name(self.turn),
            "check": self.board.is_check(),
            "clock": self.clock_json(now),
            "deadline": self.deadline_ms(),
            "status": self.status,
            "result": self.result,
            "winner": color_name(self.winner),
            "drawOffer": color_name(self.draw_offer),
            "takebackOffer": color_name(self.takeback_offer),
            "legal": self.legal_moves(),
            "ratingDiff": ({"white": self.rating_diff[0], "black": self.rating_diff[1]}
                           if self.rating_diff else None),
            "createdAt": int(self.created_at * 1000),
            "assists": self.assists,
            "tournament": self.extra.get("tournament"),
        }

    def db_row(self) -> dict:
        return {
            "id": self.id, "source": "live",
            "white_id": self.white.id, "black_id": self.black.id,
            "white_name": self.white.name, "black_name": self.black.name,
            "white_rating": self.white.rating, "black_rating": self.black.rating,
            "rated": int(self.rated), "perf": self.perf,
            "tc_base": self.tc.base if self.clock else None, "tc_inc": self.tc.inc if self.clock else None,
            "tc_days": self.tc.days if self.correspondence else None, "deadline": self.move_deadline,
            "initial_fen": self.initial_fen, "moves": " ".join(self.moves),
            "clock_log": " ".join(map(str, self.clock_log)),
            "clock_white": self.clock[WHITE] if self.clock else None,
            "clock_black": self.clock[BLACK] if self.clock else None,
            "status": self.status, "result": self.result, "created_at": self.created_at,
            "updated_at": time.time(),
            "white_profile": json.dumps(self.white.profile, ensure_ascii=False) if self.white.profile else None,
            "black_profile": json.dumps(self.black.profile, ensure_ascii=False) if self.black.profile else None,
            "extra": json.dumps(self.extra, ensure_ascii=False) if self.extra else None,
        }

    @classmethod
    def from_row(cls, row, white: Player, black: Player) -> "LiveGame":
        tc = tc_from_row(row)
        game = cls(row["id"], white, black, tc, bool(row["rated"]), row["initial_fen"], row["created_at"],
                   row_extra(row))
        for uci in (row["moves"] or "").split():
            move = game.board.parse_uci(uci)
            game.sans.append(game.board.san(move))
            game.board.push(move)
            game.moves.append(uci)
            game.fens.append(game.board.fen())
        game.clock_log = [int(x) for x in (row["clock_log"] or "").split()]
        if game.clock is not None:
            game.clock = [row["clock_white"], row["clock_black"]]
        if game.correspondence and row["deadline"]:
            game.move_deadline = row["deadline"]
        game.turn_started = time.monotonic()
        return game


# -- stored games (database rows) ------------------------------------------------

TERMINATION = {"timeout": "Time forfeit", "aborted": "Abandoned"}


def row_profile(row, color: str) -> dict | None:
    value = row[f"{color}_profile"] if f"{color}_profile" in row.keys() else None
    return json.loads(value) if value else None


def row_extra(row) -> dict:
    value = row["extra"] if "extra" in row.keys() else None
    return json.loads(value) if value else {}


def row_to_json(row, analysis: dict | None = None) -> dict:
    """JSON for a finished or imported game stored in the database."""
    moves = (row["moves"] or "").split()
    board = Board(row["initial_fen"])
    sans, fens = [], [board.fen()]
    for uci in moves:
        move = board.parse_uci(uci)
        sans.append(board.san(move))
        board.push(move)
        fens.append(board.fen())
    tc = tc_from_row(row)
    winner = {"1-0": "white", "0-1": "black"}.get(row["result"])
    diff = None
    if row["white_diff"] is not None:
        diff = {"white": row["white_diff"], "black": row["black_diff"]}
    data = {
        "id": row["id"],
        "source": row["source"],
        "white": {"id": row["white_id"], "name": row["white_name"], "rating": row["white_rating"],
                  "profile": row_profile(row, "white")},
        "black": {"id": row["black_id"], "name": row["black_name"], "rating": row["black_rating"],
                  "profile": row_profile(row, "black")},
        "tc": tc.to_json() if tc else None,
        "perf": row["perf"],
        "rated": bool(row["rated"]),
        "initialFen": row["initial_fen"],
        "moves": moves,
        "san": sans,
        "fens": fens,
        "fen": board.fen(),
        "turn": color_name(board.turn),
        "check": board.is_check(),
        "clock": ({"white": row["clock_white"], "black": row["clock_black"], "running": False}
                  if tc and not tc.days else None),
        "deadline": None,
        "clockLog": [int(x) for x in (row["clock_log"] or "").split()],
        "status": row["status"],
        "result": row["result"],
        "winner": winner if row["status"] != "aborted" else None,
        "drawOffer": None,
        "legal": [],
        "ratingDiff": diff,
        "createdAt": int(row["created_at"] * 1000),
        "endedAt": int(row["ended_at"] * 1000) if row["ended_at"] else None,
        "assists": bool(row_extra(row).get("assists")),
        "tournament": row_extra(row).get("tournament"),
        "voided": bool(row_extra(row).get("voided")),
    }
    if row["headers"]:
        data["headers"] = json.loads(row["headers"])
    if analysis is not None:
        data["analysis"] = analysis
    return data


def row_to_pgn(row, site: str = "", analysis: dict | None = None, event: str | None = None,
               round_: str | None = None) -> str:
    """PGN text for a stored game, with clock and eval comments when available."""
    moves = (row["moves"] or "").split()
    if row["headers"]:
        headers = json.loads(row["headers"])
    else:
        created = time.gmtime(row["created_at"])
        tc_value = tc_from_row(row)
        tc = tc_value.pgn if tc_value else "-"
        perf = (row["perf"] or "").capitalize()
        headers = {
            "Event": f"{'Rated' if row['rated'] else 'Casual'} {perf} game",
            "Site": f"{site}/game/{row['id']}" if site else row["id"],
            "Date": time.strftime("%Y.%m.%d", created),
            "Round": "-",
            "White": row["white_name"],
            "Black": row["black_name"],
            "Result": row["result"],
            "UTCDate": time.strftime("%Y.%m.%d", created),
            "UTCTime": time.strftime("%H:%M:%S", created),
        }
        if row["white_rating"]:
            headers["WhiteElo"] = str(row["white_rating"])
        if row["black_rating"]:
            headers["BlackElo"] = str(row["black_rating"])
        if row["white_diff"] is not None:
            headers["WhiteRatingDiff"] = f"{row['white_diff']:+d}"
            headers["BlackRatingDiff"] = f"{row['black_diff']:+d}"
        for color, tag in (("white", "White"), ("black", "Black")):
            profile = row_profile(row, color)
            if profile:
                headers[f"{tag}Profile"] = profile["name"]
        headers["TimeControl"] = tc
        headers["Termination"] = TERMINATION.get(row["status"], "Normal")
        if event:
            headers["Event"] = event
        if round_:
            headers["Round"] = round_
    headers["Result"] = row["result"]
    comments = {}
    clocks = (row["clock_log"] or "").split()
    for i, ms in enumerate(clocks, 1):
        comments[i] = f"[%clk {format_clock(int(ms))}]"
    if analysis:
        for i, entry in enumerate(analysis.get("evals", [])[1:], 1):
            if entry is None:
                continue
            ev = f"#{entry['mate']}" if entry.get("mate") is not None else f"{entry.get('cp', 0) / 100:.2f}"
            comments[i] = (f"[%eval {ev}] " + comments.get(i, "")).strip()
    board = Board(row["initial_fen"])
    parsed = []
    for uci in moves:
        mv = board.parse_uci(uci)
        board.push(mv)
        parsed.append(mv)
    if row["initial_fen"] != STARTING_FEN:
        headers["SetUp"] = "1"
        headers["FEN"] = row["initial_fen"]
    return write_pgn(PgnGame(headers=headers, moves=parsed, comments=comments))
