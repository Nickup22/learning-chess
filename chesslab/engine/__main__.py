"""UCI front-end for the built-in engine: `python -m chesslab.engine`.

Works with any UCI GUI (Arena, Cute Chess, En Croissant, ...) and with the
ChessLab server, which runs its built-in bots through this very interface.
"""

from __future__ import annotations

import random
import sys
import threading
import time

from .. import __version__
from ..core.board import STARTING_FEN, Board, IllegalMoveError, InvalidFenError, perft
from .search import LEVELS, Searcher, choose_move, score_to_uci


class UciLoop:
    def __init__(self, out=sys.stdout):
        self._out = out
        self._lock = threading.Lock()
        self.board = Board()
        self.searcher = Searcher()
        self.level = 5
        self.rng = random.Random()
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()

    def send(self, line: str) -> None:
        with self._lock:
            self._out.write(line + "\n")
            self._out.flush()

    def run(self, stream=sys.stdin) -> None:
        for raw in stream:
            if not self.handle(raw.strip()):
                break
        self.stop()

    def handle(self, line: str) -> bool:
        if not line:
            return True
        cmd, _, rest = line.partition(" ")
        if cmd == "uci":
            self.send(f"id name ChessLab {__version__}")
            self.send("id author ChessLab contributors")
            self.send(f"option name Level type spin default 5 min 0 max {max(LEVELS)}")
            self.send("option name Seed type spin default 0 min 0 max 2147483647")
            self.send("uciok")
        elif cmd == "isready":
            self.send("readyok")
        elif cmd == "setoption":
            self.set_option(rest)
        elif cmd == "ucinewgame":
            self.stop()
            self.searcher.clear()
        elif cmd == "position":
            self.stop()
            self.set_position(rest)
        elif cmd == "go":
            self.stop()
            self.go(rest.split())
        elif cmd == "stop":
            self.stop()
        elif cmd == "quit":
            return False
        elif cmd == "d":
            self.send(str(self.board))
            self.send(f"Fen: {self.board.fen()}")
        elif cmd == "perft":
            depth = int(rest or 1)
            start = time.monotonic()
            total = 0
            for m in self.board.legal_moves():
                self.board.push(m)
                n = perft(self.board, depth - 1)
                self.board.pop()
                total += n
                self.send(f"{m.uci()}: {n}")
            self.send(f"\nNodes searched: {total} ({time.monotonic() - start:.2f}s)")
        else:
            self.send(f"info string unknown command: {line}")
        return True

    def set_option(self, rest: str) -> None:
        tokens = rest.split()
        if "name" not in tokens:
            return
        i = tokens.index("name")
        j = tokens.index("value") if "value" in tokens else len(tokens)
        name = " ".join(tokens[i + 1:j]).lower()
        value = " ".join(tokens[j + 1:])
        try:
            if name == "level":
                self.level = max(0, min(max(LEVELS), int(value)))
            elif name == "seed":
                self.rng = random.Random(int(value) or None)
        except ValueError:
            self.send(f"info string bad value for {name}: {value}")

    def set_position(self, rest: str) -> None:
        tokens = rest.split()
        try:
            if tokens and tokens[0] == "startpos":
                board, idx = Board(STARTING_FEN), 1
            elif tokens and tokens[0] == "fen":
                end = tokens.index("moves") if "moves" in tokens else len(tokens)
                board, idx = Board(" ".join(tokens[1:end])), end
            else:
                self.send("info string bad position command")
                return
            if idx < len(tokens) and tokens[idx] == "moves":
                for text in tokens[idx + 1:]:
                    board.push(board.parse_uci(text))
            self.board = board
        except (InvalidFenError, IllegalMoveError, ValueError) as exc:
            self.send(f"info string {exc}")

    def go(self, args: list[str]) -> None:
        params, infinite = {}, False
        i = 0
        while i < len(args):
            if args[i] == "infinite":
                infinite = True
                i += 1
            elif args[i] == "ponder":
                i += 1
            elif args[i] == "searchmoves":
                break
            elif i + 1 < len(args):
                try:
                    params[args[i]] = int(args[i + 1])
                except ValueError:
                    pass
                i += 2
            else:
                i += 1
        board = self.board.copy()
        movetime = params.get("movetime")
        if movetime is None and not infinite:
            mine = params.get("wtime" if board.turn == 0 else "btime")
            inc = params.get("winc" if board.turn == 0 else "binc", 0)
            if mine is not None:
                togo = params.get("movestogo", 30)
                movetime = max(10, min(mine / max(togo, 1) + inc * 0.75, mine / 4) - 30)
        depth = params.get("depth", 64)
        nodes = params.get("nodes")
        level = self.level

        def on_info(d, score, nodes_, elapsed, pv):
            nps = int(nodes_ / elapsed) if elapsed > 0 else 0
            self.send(f"info depth {d} score {score_to_uci(score)} nodes {nodes_} nps {nps} "
                      f"time {int(elapsed * 1000)} pv {' '.join(m.uci() for m in pv)}")

        stop_event = self.stop_event = threading.Event()

        def work():
            if level < 5:
                move, _, _ = choose_move(board, level, movetime=movetime, rng=self.rng,
                                         searcher=self.searcher, on_info=on_info, stop_event=stop_event)
            else:
                move, _, _ = self.searcher.search(board, depth=depth, movetime=movetime, nodes=nodes,
                                                  on_info=on_info, rng=self.rng, stop_event=stop_event)
            if infinite:
                stop_event.wait()
            self.send(f"bestmove {move.uci() if move else '0000'}")

        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def stop(self) -> None:
        if self.thread is not None:
            self.stop_event.set()
            self.thread.join()
            self.thread = None


def main() -> None:
    try:
        UciLoop().run()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
