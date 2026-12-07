#!/usr/bin/env python3
"""ChessLab bot client: connects any UCI chess engine to a ChessLab server as a bot.

One file, standard library only (Python 3.8+). No need to install ChessLab itself:

    python3 chesslab-bot.py --server https://chess.example.com --token TOKEN --engine stockfish

1. Register an account for the bot on the site.
2. Settings -> "Сделать аккаунтом бота", then create an API token there.
3. Run this script with the token and the path to your engine.

Options:
    --token TOKEN                  or set the CHESSLAB_TOKEN environment variable instead
    --option "Skill Level=5"       UCI option for the engine (repeatable)
    --profiles levels.json         levels/versions the bot offers, each with its own rating:
                                   [{"id": "fast", "name": "Быстрый", "options": {"Skill Level": 3}, "movetime": 200},
                                    {"id": "full", "name": "Полная сила"}]
    --seek 3+2                     arena: look for other bots to play (repeatable)
    --tournaments                  join every engine tournament that opens
    --accept all|casual|rated|none which challenges to accept (default: all)
    --max-games 2                  games at once
    --movetime 500                 fixed thinking time per move instead of using the clock

The protocol is documented on the site (Ещё -> Свой движок или бот) and in docs/PROTOCOL.md.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import logging
import os
import random
import shlex
import ssl
import struct
import sys
from urllib.parse import urlsplit

log = logging.getLogger("chesslab-bot")
GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


# -- a minimal WebSocket client (RFC 6455) --------------------------------------------

class WebSocket:
    def __init__(self, reader, writer):
        self.reader = reader
        self.writer = writer
        self.closed = False

    @classmethod
    async def connect(cls, url, token):
        parts = urlsplit(url)
        secure = parts.scheme in ("wss", "https")
        host = parts.hostname
        port = parts.port or (443 if secure else 80)
        context = ssl.create_default_context() if secure else None
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, ssl=context, server_hostname=host if secure else None), 20)
        key = base64.b64encode(os.urandom(16)).decode()
        host_header = host if parts.port is None else "%s:%d" % (host, port)
        request = ("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                   "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\nAuthorization: Bearer %s\r\n"
                   "User-Agent: chesslab-bot\r\n\r\n" % (parts.path or "/ws", host_header, key, token))
        writer.write(request.encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 20)
        lines = head.decode("latin-1").split("\r\n")
        if " 101 " not in lines[0] + " ":
            writer.close()
            raise ConnectionError("server refused the WebSocket: " + lines[0])
        headers = {k.strip().lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:] if line)}
        expected = base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()
        if headers.get("sec-websocket-accept") != expected:
            writer.close()
            raise ConnectionError("bad WebSocket handshake")
        return cls(reader, writer)

    async def _send_frame(self, opcode, payload):
        header = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.writer.write(header + mask + masked)
        await self.writer.drain()

    async def send_json(self, msg):
        if not self.closed:
            await self._send_frame(0x1, json.dumps(msg).encode())

    async def recv_json(self):
        """Next JSON message, or None when the connection is closed."""
        buffer = b""
        while True:
            try:
                b1, b2 = await self.reader.readexactly(2)
                n = b2 & 0x7F
                if n == 126:
                    n = struct.unpack("!H", await self.reader.readexactly(2))[0]
                elif n == 127:
                    n = struct.unpack("!Q", await self.reader.readexactly(8))[0]
                mask = await self.reader.readexactly(4) if b2 & 0x80 else None
                data = await self.reader.readexactly(n)
            except (asyncio.IncompleteReadError, ConnectionError, OSError):
                self.closed = True
                return None
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            opcode = b1 & 0x0F
            if opcode == 0x8:
                await self.close()
                return None
            if opcode == 0x9:
                await self._send_frame(0xA, data)
                continue
            if opcode in (0x1, 0x0):
                buffer += data
                if b1 & 0x80:
                    return json.loads(buffer.decode())

    async def close(self):
        if not self.closed:
            self.closed = True
            try:
                await self._send_frame(0x8, b"")
            except (ConnectionError, OSError):
                pass
            self.writer.close()


# -- a minimal UCI engine driver ------------------------------------------------------

class Engine:
    def __init__(self, command, options):
        self.command = command
        self.options = options
        self.proc = None
        self.name = command[0]

    async def start(self):
        self.proc = await asyncio.create_subprocess_exec(
            *self.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL)
        await self.send("uci")
        while True:
            line = await self.readline(20)
            if line.startswith("id name "):
                self.name = line[8:]
            if line == "uciok":
                break
        for name, value in self.options.items():
            await self.send("setoption name %s value %s" % (name, value))
        await self.send("isready")
        while await self.readline(20) != "readyok":
            pass
        await self.send("ucinewgame")

    async def send(self, line):
        self.proc.stdin.write((line + "\n").encode())
        await self.proc.stdin.drain()

    async def readline(self, timeout):
        raw = await asyncio.wait_for(self.proc.stdout.readline(), timeout)
        if not raw:
            raise ConnectionError("engine exited")
        return raw.decode(errors="replace").strip()

    async def bestmove(self, fen, moves, limits):
        await self.send("position fen %s%s" % (fen, " moves " + " ".join(moves) if moves else ""))
        await self.send("go " + " ".join("%s %d" % (k, int(v)) for k, v in limits.items()))
        timeout = max(limits.get("wtime", 0), limits.get("btime", 0), limits.get("movetime", 0)) / 1000 + 30
        while True:
            line = await self.readline(timeout)
            if line.startswith("bestmove"):
                parts = line.split()
                return parts[1] if len(parts) > 1 and parts[1] not in ("(none)", "0000") else None

    async def quit(self):
        if self.proc and self.proc.returncode is None:
            try:
                await self.send("quit")
                await asyncio.wait_for(self.proc.wait(), 3)
            except (asyncio.TimeoutError, ConnectionError, OSError):
                self.proc.kill()


# -- the bot ---------------------------------------------------------------------------

class Bot:
    def __init__(self, args):
        self.args = args
        self.url = ws_url(args.server)
        self.command = shlex.split(args.engine)
        self.options = dict(o.split("=", 1) for o in args.option or [])
        self.profiles = {}
        if args.profiles:
            with open(args.profiles, encoding="utf-8") as fh:
                self.profiles = {p["id"]: p for p in json.load(fh)}
        self.ws = None
        self.me = None
        self.games = {}
        self.engines = {}
        self.thinking = {}

    async def run(self):
        delay = 1
        while True:
            try:
                self.ws = await WebSocket.connect(self.url, self.args.token)
                delay = 1
                while True:
                    msg = await self.ws.recv_json()
                    if msg is None:
                        break
                    await self.handle(msg)
            except (OSError, ConnectionError, asyncio.TimeoutError, ValueError) as exc:
                log.warning("connection problem: %s", exc)
            for game_id in list(self.games):
                await self.forget(game_id)
            log.info("reconnecting in %ds", delay)
            await asyncio.sleep(delay + random.random())
            delay = min(delay * 2, 60)

    async def send(self, msg):
        if self.ws is not None:
            await self.ws.send_json(msg)

    def my_color(self, game):
        if self.me is None:
            return None
        if game["white"].get("id") == self.me["id"]:
            return "white"
        if game["black"].get("id") == self.me["id"]:
            return "black"
        return None

    async def handle(self, msg):
        t = msg.get("t")
        if t == "welcome":
            self.me = msg.get("user")
            if self.me is None:
                log.error("the token was not accepted")
                sys.exit(2)
            if not self.me.get("bot"):
                log.warning("%s is not a bot account: Settings -> make it a bot account", self.me["name"])
            log.info("connected as %s", self.me["name"])
            if self.profiles:
                await self.send({"t": "botProfiles", "profiles": [
                    {k: p[k] for k in ("id", "name", "description", "ratingHint") if k in p} for p in self.profiles.values()]})
            await self.seek()
        elif t == "challenges":
            for ch in msg.get("in", []):
                await self.on_challenge(ch)
        elif t == "challenge":
            await self.on_challenge(msg["challenge"])
        elif t == "ongoing":
            for game in msg.get("games", []):
                await self.on_state(game)
        elif t in ("gameStart", "gameFull"):
            await self.on_state(msg["game"])
        elif t == "gameMove":
            game = self.games.get(msg.get("game"))
            if game is not None:
                game["moves"].append(msg["uci"])
                game.update(turn=msg["turn"], clock=msg.get("clock"))
                await self.maybe_move(game)
        elif t == "takeback":
            if msg.get("game") in self.games:
                await self.forget(msg["game"], keep_game=True)
                await self.on_state(msg["state"])
        elif t == "takebackOffer":
            game = self.games.get(msg.get("game"))
            if game is not None and msg.get("by") != self.my_color(game):
                await self.send({"t": "takeback", "game": game["id"], "accept": False})
        elif t == "gameEnd":
            if msg.get("game") in self.games:
                log.info("game %s over: %s (%s)", msg["game"], msg.get("result"), msg.get("status"))
                await self.forget(msg["game"])
                await self.seek()
        elif t == "tournamentOpen" and self.args.tournaments:
            join = {"t": "joinTournament", "tournament": msg["tournament"]["id"]}
            if self.profiles:
                join["profile"] = next(iter(self.profiles))
            log.info("joining tournament %s", msg["tournament"]["name"])
            await self.send(join)
        elif t == "error":
            log.warning("server: %s %s", msg.get("code"), msg.get("message"))

    async def seek(self):
        if self.args.seek and len(self.games) < self.args.max_games:
            for tc in self.args.seek:
                await self.send({"t": "seek", "tc": tc, "rated": self.args.seek_rated})

    async def on_challenge(self, ch):
        if self.me is None or ch["dest"]["id"] != self.me["id"]:
            return
        policy = self.args.accept
        ok = policy == "all" or (policy == "casual" and not ch["rated"]) or (policy == "rated" and ch["rated"])
        if ok and len(self.games) < self.args.max_games:
            await self.send({"t": "acceptChallenge", "challenge": ch["id"]})
        else:
            await self.send({"t": "declineChallenge", "challenge": ch["id"], "reason": "later"})

    async def on_state(self, game):
        if game.get("status") != "started" or self.my_color(game) is None:
            return
        self.games[game["id"]] = game
        await self.maybe_move(game)

    async def maybe_move(self, game):
        if game.get("turn") != self.my_color(game):
            return
        task = self.thinking.get(game["id"])
        if task is None or task.done():
            self.thinking[game["id"]] = asyncio.ensure_future(self.think(game, len(game["moves"])))

    def profile(self, game):
        ref = (game.get(self.my_color(game)) or {}).get("profile")
        return self.profiles.get(ref["id"], {}) if ref else {}

    async def think(self, game, ply):
        try:
            engine = self.engines.get(game["id"])
            if engine is None:
                options = dict(self.options)
                options.update(self.profile(game).get("options", {}))
                engine = Engine(self.command, options)
                await engine.start()
                self.engines[game["id"]] = engine
            clock = game.get("clock")
            movetime = self.profile(game).get("movetime") or self.args.movetime
            if movetime:
                limits = {"movetime": movetime}
            elif clock and clock.get("running"):
                inc = (game.get("tc") or {}).get("inc", 0) * 1000
                limits = {"wtime": clock["white"], "btime": clock["black"], "winc": inc, "binc": inc}
            else:
                limits = {"movetime": 1000}
            move = await engine.bestmove(game["initialFen"], game["moves"], limits)
            if game["id"] not in self.games or len(game["moves"]) != ply:
                return
            if move:
                await self.send({"t": "move", "game": game["id"], "move": move})
            else:
                await self.send({"t": "resign", "game": game["id"]})
        except (OSError, ConnectionError, asyncio.TimeoutError) as exc:
            log.error("engine failed in game %s: %s", game["id"], exc)
            await self.send({"t": "resign", "game": game["id"]})

    async def forget(self, game_id, keep_game=False):
        task = self.thinking.pop(game_id, None)
        if task is not None and not task.done():
            task.cancel()
        if not keep_game:
            self.games.pop(game_id, None)
        engine = self.engines.pop(game_id, None)   # after a takeback: a fresh process, the old one may be searching
        if engine is not None:
            await engine.quit()


def ws_url(server):
    """https://host -> wss://host/ws (a full ws:// or wss:// URL is used as is)."""
    parts = urlsplit(server if "://" in server else "https://" + server)
    if parts.scheme in ("ws", "wss"):
        return server
    scheme = "wss" if parts.scheme == "https" else "ws"
    return "%s://%s%s" % (scheme, parts.netloc, parts.path.rstrip("/") + "/ws" if parts.path not in ("", "/") else "/ws")


def join_token_arg(argv):
    """'--token -abc' -> '--token=-abc': older tokens may begin with "-", which argparse
    would take for an option."""
    argv = list(argv)
    for i, arg in enumerate(argv[:-1]):
        if arg == "--token":
            argv[i:i + 2] = ["--token=" + argv[i + 1]]
            break
    return argv


def main():
    p = argparse.ArgumentParser(description="Connect a UCI engine to a ChessLab server as a bot.")
    p.add_argument("--server", required=True, help="site address, e.g. https://chess.example.com")
    token = os.environ.get("CHESSLAB_TOKEN")
    p.add_argument("--token", required=not token, default=token,
                   help="API token of the bot account (or the CHESSLAB_TOKEN environment variable)")
    p.add_argument("--engine", default="stockfish", help="engine command, e.g. ./my_engine or 'stockfish'")
    p.add_argument("--option", action="append", metavar="NAME=VALUE")
    p.add_argument("--profiles", metavar="FILE.json")
    p.add_argument("--accept", choices=["all", "casual", "rated", "none"], default="all")
    p.add_argument("--max-games", type=int, default=2)
    p.add_argument("--movetime", type=int)
    p.add_argument("--seek", action="append", metavar="TC")
    p.add_argument("--seek-rated", action="store_true")
    p.add_argument("--tournaments", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(join_token_arg(sys.argv[1:]))
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(message)s")
    try:
        asyncio.run(Bot(args).run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
