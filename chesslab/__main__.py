"""Command line: python -m chesslab <command> ...

    serve           run the server (web client + API + WebSocket protocol)
    engine          run the built-in engine in UCI mode
    bridge          connect a UCI engine to a server as a bot
    match           engine-vs-engine match (no server needed)
    perft           move generator check / benchmark
    import-puzzles  load puzzles (lichess CSV format) into the server database
    pgn             validate / normalise a PGN file
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import sys
import time


def cmd_serve(args) -> None:
    from .server.app import ServerConfig, run_server
    extra = {}
    for item in args.bot or []:
        name, sep, command = item.partition("=")
        if not sep:
            sys.exit(f"--bot expects NAME=COMMAND, got {item!r}")
        extra[name.strip()] = command.strip()
    stockfish = None if args.stockfish == "none" else args.stockfish
    config = ServerConfig(host=args.host, port=args.port, db_path=args.db, stockfish=stockfish,
                          extra_bots=extra, builtin_bots=not args.no_builtin_bots,
                          analysis_depth=args.analysis_depth, secure_cookies=args.secure_cookies,
                          public_url=args.public_url, allow_registration=not args.closed, trust_proxy=args.trust_proxy, workers=args.workers,
                          proxy_protocol=args.proxy_protocol,
                          bots_file=args.bots, admin_api_tokens=args.admin_api_tokens)
    try:
        asyncio.run(run_server(config))
    except KeyboardInterrupt:
        pass


def cmd_engine(args) -> None:
    from .engine.__main__ import main
    main()


def cmd_bridge(args) -> None:
    from .bridge import EngineBridge, load_profiles
    options = {}
    for item in args.option or []:
        name, _, value = item.partition("=")
        options[name.strip()] = value.strip()
    try:
        profiles = load_profiles(args.profiles) if args.profiles else None
    except (OSError, ValueError) as exc:
        sys.exit(f"cannot read profiles: {exc}")
    bridge = EngineBridge(args.url, args.token, args.engine, options, accept=args.accept,
                          max_games=args.max_games, challenge=args.challenge, challenge_tc=args.tc,
                          challenge_rated=args.rated, movetime=args.movetime, profiles=profiles,
                          seek=args.seek, seek_rated=args.seek_rated, tournaments=args.tournaments)
    try:
        asyncio.run(bridge.run())
    except KeyboardInterrupt:
        pass


def cmd_match(args) -> None:
    from .match import run_match
    stats = asyncio.run(run_match(args.engine1, args.engine2, args.games, args.tc, args.opt1, args.opt2,
                                  args.openings, args.pgn, args.seed, args.verbose))
    print(f"\nResult (engine 1 POV): +{stats['w']} ={stats['d']} -{stats['l']}  score {stats['score']:.3f}  "
          f"Elo {stats['elo']:+.1f} ± {stats['error']:.1f}  LOS {stats['los'] * 100:.1f}%")


def cmd_perft(args) -> None:
    from .core.board import Board, perft
    board = Board(args.fen)
    for depth in range(1, args.depth + 1):
        start = time.monotonic()
        nodes = perft(board, depth)
        elapsed = time.monotonic() - start
        print(f"depth {depth}: {nodes} nodes  {elapsed:.2f}s  {nodes / max(elapsed, 1e-9):,.0f} nps")


def cmd_import_puzzles(args) -> None:
    from .server.db import Database
    from .server.puzzles import import_lichess_csv
    db = Database(args.db)
    if args.file.endswith(".zst"):
        sys.exit("decompress first: zstd -d lichess_db_puzzle.csv.zst")
    with open(args.file, encoding="utf-8") as fh:
        count = import_lichess_csv(db, fh, limit=args.limit, min_rating=args.min_rating, max_rating=args.max_rating)
    print(f"imported {count} puzzles; database now has {db.count_puzzles()}")


def cmd_pgn(args) -> None:
    from .core.pgn import PgnError, read_games
    with open(args.file, encoding="utf-8", errors="replace") as fh:
        text = fh.read()
    good = bad = 0
    out = []
    for item in read_games(text):
        if isinstance(item, PgnError):
            bad += 1
            print(f"error: {item}", file=sys.stderr)
        else:
            good += 1
            out.append(item.to_pgn())
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out))
    print(f"{good} games ok, {bad} with errors", file=sys.stderr)


def join_token_arg(argv: list[str]) -> list[str]:
    """'--token -abc' -> '--token=-abc': older tokens may begin with "-", which argparse
    would take for an option."""
    argv = list(argv)
    for i, arg in enumerate(argv[:-1]):
        if arg == "--token":
            argv[i:i + 2] = ["--token=" + argv[i + 1]]
            break
    return argv


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="chesslab", description="ChessLab: chess platform and engine lab")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("serve", help="run the server")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--db", default="data/chesslab.sqlite3")
    p.add_argument("--stockfish", default="auto", help="path to Stockfish, 'auto' or 'none'")
    p.add_argument("--bot", action="append", metavar="NAME=COMMAND", help="extra bot played by a UCI engine")
    p.add_argument("--no-builtin-bots", action="store_true")
    p.add_argument("--analysis-depth", type=int, default=14)
    p.add_argument("--workers", type=int, help="CPU cores for engine searches (default: all but one)")
    p.add_argument("--bots", metavar="FILE.json", help="server bots file (default: bots.json next to --db)")
    p.add_argument("--secure-cookies", action="store_true", help="set when served over HTTPS")
    p.add_argument("--public-url", default="", help="external URL, used in PGN Site tags")
    p.add_argument("--closed", action="store_true", help="disable registration")
    p.add_argument("--trust-proxy", action="store_true",
                   help="behind a reverse proxy (nginx, Caddy): take client addresses from X-Forwarded-For")
    p.add_argument("--proxy-protocol", action="store_true",
                   help="behind a tunnel that sends the PROXY protocol (opentunnel route ... --proxy-protocol v1): "
                        "take each visitor's address from it; only accepted from this machine")
    p.add_argument("--admin-api-tokens", action="store_true",
                   help="let API tokens use admin endpoints (by default only a sign-in on the site does)")
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("engine", help="built-in UCI engine")
    p.set_defaults(func=cmd_engine)

    p = sub.add_parser("bridge", help="play on a server with a UCI engine")
    p.add_argument("--url", default="ws://127.0.0.1:8080/ws")
    p.add_argument("--token", required=True, help="API token of a bot account")
    p.add_argument("--engine", default="builtin", help="engine command, e.g. stockfish or 'builtin'")
    p.add_argument("--option", action="append", metavar="NAME=VALUE", help="UCI option")
    p.add_argument("--accept", choices=["all", "casual", "rated", "none"], default="all")
    p.add_argument("--max-games", type=int, default=2)
    p.add_argument("--movetime", type=int, help="fixed ms per move instead of clock management")
    p.add_argument("--profiles", metavar="FILE.json", help="levels/versions the bot offers (see bridge.py)")
    p.add_argument("--seek", action="append", metavar="TC", help="arena: look for bot opponents, e.g. 3+2")
    p.add_argument("--seek-rated", action="store_true", help="arena games are rated")
    p.add_argument("--tournaments", action="store_true", help="join engine tournaments automatically")
    p.add_argument("--challenge", metavar="USER", help="challenge this user (and rematch after each game)")
    p.add_argument("--tc", default="3+2", help="time control for --challenge")
    p.add_argument("--rated", action="store_true")
    p.set_defaults(func=cmd_bridge)

    p = sub.add_parser("match", help="engine vs engine")
    p.add_argument("engine1")
    p.add_argument("engine2")
    p.add_argument("--games", type=int, default=10)
    p.add_argument("--tc", default="10+0.1", help="seconds+increment")
    p.add_argument("--opt1", action="append", metavar="NAME=VALUE")
    p.add_argument("--opt2", action="append", metavar="NAME=VALUE")
    p.add_argument("--openings", help="PGN or EPD file with opening positions")
    p.add_argument("--pgn", help="write games to this PGN file")
    p.add_argument("--seed", type=int)
    p.set_defaults(func=cmd_match)

    p = sub.add_parser("perft", help="count move tree leaves")
    p.add_argument("depth", type=int, nargs="?", default=4)
    p.add_argument("--fen", default="rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR w KQkq - 0 1")
    p.set_defaults(func=cmd_perft)

    p = sub.add_parser("import-puzzles", help="import lichess puzzle CSV")
    p.add_argument("file")
    p.add_argument("--db", default="data/chesslab.sqlite3")
    p.add_argument("--limit", type=int)
    p.add_argument("--min-rating", type=int, default=0)
    p.add_argument("--max-rating", type=int, default=4000)
    p.set_defaults(func=cmd_import_puzzles)

    p = sub.add_parser("pgn", help="validate and normalise PGN")
    p.add_argument("file")
    p.add_argument("-o", "--output")
    p.set_defaults(func=cmd_pgn)

    return parser


def main(argv=None) -> None:
    parser = build_parser()
    args = parser.parse_args(join_token_arg(sys.argv[1:] if argv is None else argv))
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args.func(args)


if __name__ == "__main__":
    main()
