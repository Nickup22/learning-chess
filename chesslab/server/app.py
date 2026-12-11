"""The ChessLab server: HTTP API + WebSocket protocol wired to games, lobby, bots, chat and analysis."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from .. import PROTOCOL_VERSION, __version__
from ..core.board import BLACK, STARTING_FEN, WHITE, Board, IllegalMoveError, InvalidFenError
from ..core.pgn import read_games
from ..net.http import HttpError, HttpServer, Request, Response, Router, StaticFiles
from ..net.websocket import WebSocket
from ..rating import PERFS, PROVISIONAL_RD, Glicko, glicko2_update, rate_game
from ..engine.search import MAX_LEVEL
from ..uci import EngineError, UciEngine, find_stockfish
from . import auth
from ..openings import is_book
from .analysis import (BOOK_MAX_PLY, AnalysisService, ReviewSettings, classify, eval_json, evaluate_position,
                       expected, mistake_positions)
from . import botconfig
from .bots import BotManager, builtin_specs, validate_profiles
from .db import Database
from .identity import DEVICE_COOKIE, DEVICE_TTL, DeviceIds, SlidingLimit, client_key, is_local
from .engines import ASSIST, EVAL, EngineService, EngineSpec
from .game import (CORRESPONDENCE_RESTART_GRACE, GameError, LiveGame, Player, TimeControl, color_name, row_extra,
                   row_profile, row_to_json, row_to_pgn, tc_from_row)
from .hub import Conn, Hub
from .lobby import Challenge, Seek, SeekPool, assign_colors
from .puzzles import check_solution, next_expected, pick, puzzle_json, solution_moves
from .tournaments import DEFAULT_ARENA_GAMES, TournamentDirector
from .announcements import Announcements
from .support import Support
from .backups import BackupMonitor
from .watch import Watch
from .fairplay import BAN_MAX, FairPlay
from .invites import Invites
from . import avatars
from .push import Push

log = logging.getLogger("chesslab.server")

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")
_web_stamp: tuple[float, str] = (0.0, "")


def web_version() -> str:
    """Fingerprint of the site's files. It changes when the site is updated (say, git pull), so an
    app left open on a phone learns that it should reload. Recomputed at most every 10 seconds."""
    global _web_stamp
    now = time.monotonic()
    if _web_stamp[1] and now - _web_stamp[0] < 10:
        return _web_stamp[1]
    digest = hashlib.sha1()
    for root, dirs, files in os.walk(WEB_DIR):
        dirs.sort()
        for name in sorted(files):
            try:
                st = os.stat(os.path.join(root, name))
            except OSError:
                continue
            digest.update(f"{os.path.relpath(os.path.join(root, name), WEB_DIR)}:{st.st_mtime_ns}:{st.st_size};".encode())
    _web_stamp = (now, digest.hexdigest()[:12])
    return _web_stamp[1]


SESSION_COOKIE = "chesslab_session"
SESSION_TTL = 30 * 24 * 3600
OUTCOME_STATUS = {"checkmate": "mate", "stalemate": "stalemate", "insufficient": "insufficient",
                  "fifty": "fifty", "repetition": "repetition"}
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
LOGIN_FAILURES_PER_ACCOUNT = 20      # failed logins per account name ...
LOGIN_FAILURE_WINDOW = 15 * 60       # ... within this many seconds; stops password guessing from many addresses
MAX_CHALLENGES_PER_USER = 10         # open outgoing challenges
MAX_ANALYSES_PER_USER = 3            # game reviews one (non-admin) account may have queued or running
AVATAR_UPLOADS_PER_HOUR = 10
MAX_SOCKETS_PER_IP = 40              # WebSocket connections from one public address or one device
LOGINS_PER_CLIENT = 10               # sign-in and registration attempts per minute from one device or address
LOGINS_ANONYMOUS = 30                # ... and from everyone the server cannot tell apart, together
REGISTRATIONS_PER_DEVICE = 5         # new accounts from one device in a day
TIMER_RECHECK = 3600.0               # longest sleep of a game timer (correspondence deadlines are days away)


@dataclass
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 8080
    db_path: str = "data/chesslab.sqlite3"
    stockfish: str | None = "auto"            # path, "auto" (search PATH) or None
    extra_bots: dict = field(default_factory=dict)  # name -> UCI command
    builtin_bots: bool = True
    analysis_depth: int = 14
    secure_cookies: bool = False
    public_url: str = ""
    allow_registration: bool = True
    workers: int | None = None                # CPU slots for engine searches (default: cores - 1)
    bots_file: str | None = None              # server bots (default: bots.json next to the database)
    trust_proxy: bool = False                 # behind a reverse proxy: take the client address from X-Forwarded-For
    proxy_protocol: bool = False              # behind a tunnel that sends the PROXY protocol (opentunnel --proxy-protocol)
    admin_api_tokens: bool = False            # let API tokens (not only a sign-in on the site) use admin powers


def _clean_text(text, limit: int) -> str:
    if not isinstance(text, str):
        return ""
    return CONTROL_CHARS.sub("", text).strip()[:limit]


def _int(value, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _read_first(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read()
    except OSError:
        return None


def system_info(db_path: str) -> dict:
    """Load, memory and temperature of the host (Linux /proc and /sys; missing values are None)."""
    info = {"cpus": os.cpu_count(), "load": None, "memTotal": None, "memAvailable": None, "rss": None,
            "temperature": None, "dbSize": None}
    try:
        info["load"] = [round(x, 2) for x in os.getloadavg()]
    except OSError:
        pass
    meminfo = _read_first("/proc/meminfo") or ""
    for line in meminfo.splitlines():
        key, _, rest = line.partition(":")
        if key in ("MemTotal", "MemAvailable"):
            info["memTotal" if key == "MemTotal" else "memAvailable"] = int(rest.split()[0]) * 1024
    status = _read_first("/proc/self/status") or ""
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            info["rss"] = int(line.split()[1]) * 1024
    temp = _read_first("/sys/class/thermal/thermal_zone0/temp")
    if temp and temp.strip().lstrip("-").isdigit():
        info["temperature"] = round(int(temp) / 1000, 1)
    try:
        info["dbSize"] = os.path.getsize(db_path)
    except OSError:
        pass
    return info


def position_info(fen: str | None, moves) -> dict:
    """Validate a line of moves and describe the resulting position (for analysis boards)."""
    if moves is None:
        moves = []
    if not isinstance(moves, list) or len(moves) > 1000 or not all(isinstance(m, str) for m in moves):
        raise GameError("bad_request", "moves must be a list of strings")
    try:
        board = Board(fen or STARTING_FEN)
    except InvalidFenError as exc:
        raise GameError("bad_fen", str(exc)) from None
    initial = board.fen()
    sans, ucis, fens = [], [], [initial]
    for text in moves:
        try:
            move = board.parse_move(text)
        except IllegalMoveError as exc:
            raise GameError("illegal_move", str(exc)) from None
        sans.append(board.san(move))
        ucis.append(move.uci())
        board.push(move)
        fens.append(board.fen())
    outcome = board.outcome(claim_draw=True)
    return {"initialFen": initial, "fen": board.fen(), "moves": ucis, "san": sans, "fens": fens,
            "legal": [m.uci() for m in board.legal_moves()], "turn": color_name(board.turn),
            "check": board.is_check(),
            "outcome": {"result": outcome.result, "termination": outcome.termination} if outcome else None}


class ChessServer:
    def __init__(self, config: ServerConfig):
        self.config = config
        self.db = Database(config.db_path)
        self.devices = DeviceIds(self.db)
        self.hub = Hub()
        self.games: dict[str, LiveGame] = {}
        self.timers: dict[str, asyncio.TimerHandle] = {}
        self.seeks = SeekPool()
        self.bot_seeks = SeekPool()   # the arena: bots looking for bot opponents
        self.challenges: dict[str, Challenge] = {}
        self._background: set[asyncio.Task] = set()
        self._lobby_dirty = True
        self._login_attempts = SlidingLimit(LOGINS_PER_CLIENT, 60)
        self._registrations = SlidingLimit(REGISTRATIONS_PER_DEVICE, 86400)
        self._avatar_uploads = SlidingLimit(AVATAR_UPLOADS_PER_HOUR, 3600)
        self._login_failures: dict[str, deque] = defaultdict(deque)
        self._analysis_requests: dict[str, int] = {}   # game id -> user who asked for the review
        self._chat_times: dict[int, deque] = defaultdict(deque)
        self.started_at = time.time()

        stockfish = config.stockfish
        if stockfish == "auto":
            stockfish = find_stockfish()
        self.stockfish = stockfish
        self.engines = EngineService(config.workers)
        self.bots_file = config.bots_file or os.path.join(os.path.dirname(os.path.abspath(config.db_path)), "bots.json")
        self.bots_error: str | None = None
        self._bots_mtime: float | None = None
        self.all_bots = self._build_bot_specs()
        self.bots = BotManager([b for b in self.all_bots if b.enabled], self.engines)
        if stockfish:
            spec = EngineSpec.of("Stockfish", [stockfish], {"Threads": 1, "Hash": 32})
            self.review = ReviewSettings(spec, depth=config.analysis_depth, movetime=3000, multipv=2)
        else:
            spec = EngineSpec.of("ChessLab", "builtin", {"Level": MAX_LEVEL})
            self.review = ReviewSettings(spec, depth=5, movetime=400, multipv=1)
        self.analysis = AnalysisService(self.engines, self.review)
        self.tournaments = TournamentDirector(self)
        self.watch = Watch(self)
        self.announcements = Announcements(self)
        self.support = Support(self)
        self.fairplay = FairPlay(self)
        self.push = Push(self)
        self.invites = Invites(self)
        self.backups = BackupMonitor(self)

        self.router = Router()
        self._register_routes()
        self.static = StaticFiles(WEB_DIR)
        self.http = HttpServer(self.router, self.ws_handler, ws_path="/ws", proxy_protocol=config.proxy_protocol)
        self._handlers = {
            "hello": self.ws_hello, "ping": self.ws_ping,
            "subscribe": self.ws_subscribe, "unsubscribe": self.ws_unsubscribe,
            "seek": self.ws_seek, "cancelSeek": self.ws_cancel_seek, "acceptSeek": self.ws_accept_seek,
            "challenge": self.ws_challenge, "acceptChallenge": self.ws_accept_challenge,
            "declineChallenge": self.ws_decline_challenge, "cancelChallenge": self.ws_cancel_challenge,
            "move": self.ws_move, "resign": self.ws_resign, "abort": self.ws_abort, "draw": self.ws_draw,
            "rematch": self.ws_rematch, "watch": self.ws_watch, "unwatch": self.ws_unwatch,
            "chat": self.ws_chat, "chatHistory": self.ws_chat_history,
            "position": self.ws_position, "analyse": self.ws_analyse, "analyseStop": self.ws_analyse_stop,
            "takeback": self.ws_takeback, "assist": self.ws_assist, "botProfiles": self.ws_bot_profiles,
            "joinTournament": self.ws_join_tournament, "visibility": self.push.ws_visibility,
        }

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        if self.config.workers is None:
            stored = self.db.get_setting("workers")
            if isinstance(stored, int) and stored > 0:
                self.engines.scheduler.slots = stored
        self._ensure_bot_accounts()
        await self.http.start(self.config.host, self.config.port)
        self._restore_games()
        self.tournaments.load()
        self._spawn(self._matchmaking_loop())
        self._spawn(self._housekeeping_loop())
        log.info("ChessLab %s listening on http://%s:%s (analysis engine: %s, %d engine workers)", __version__,
                 self.config.host, self.http.port, self.review.name, self.engines.workers)

    @property
    def port(self) -> int:
        return self.http.port

    async def stop(self) -> None:
        for task in list(self._background):
            task.cancel()
        await asyncio.gather(*self._background, return_exceptions=True)
        for handle in self.timers.values():
            handle.cancel()
        for conn in list(self.hub.conns):
            await self._stop_conn_analysis(conn)
        await self.http.close()
        await self.bots.close()
        await self.analysis.close()
        await self.engines.close()
        self.db.close()

    def _spawn(self, coro) -> asyncio.Task:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._task_done)
        return task

    def _task_done(self, task: asyncio.Task) -> None:
        self._background.discard(task)
        if not task.cancelled() and task.exception() is not None:
            log.error("background task failed", exc_info=task.exception())

    def _bots_file_mtime(self) -> float | None:
        try:
            return os.path.getmtime(self.bots_file)
        except OSError:
            return None

    def _build_bot_specs(self) -> list:
        """Built-in bots, --bot engines and bots.json, with the admin's edits applied."""
        specs = builtin_specs(self.stockfish, self.config.extra_bots, include_builtin=self.config.builtin_bots)
        self.bots_error = None
        self._bots_mtime = self._bots_file_mtime()
        try:
            from_file = botconfig.load_file(self.bots_file)
        except botconfig.BotConfigError as exc:
            self.bots_error = str(exc)
            log.warning("bots file: %s", exc)
            from_file = []
        names = {s.username.lower() for s in specs}
        for spec in from_file:
            if spec.username.lower() in names:
                self.bots_error = f"бот {spec.username} уже есть среди встроенных, второй пропущен"
                continue
            names.add(spec.username.lower())
            specs.append(spec)
        overrides = self.db.get_setting("server_bots", {}) or {}
        for spec in specs:
            override = overrides.get(spec.username.lower())
            if override:
                try:
                    botconfig.apply_override(spec, override)
                except botconfig.BotConfigError as exc:
                    self.bots_error = f"{spec.username}: {exc}"
        return specs

    def reload_bots(self) -> None:
        """Re-read bots.json and the admin's edits; games in progress keep their engines."""
        self.all_bots = self._build_bot_specs()
        self.bots.specs = {s.username.lower(): s for s in self.all_bots if s.enabled}
        self._ensure_bot_accounts()

    def _ensure_bot_accounts(self) -> None:
        active = set()
        for key, spec in list(self.bots.specs.items()):
            row = self.db.get_user_by_name(spec.username)
            if row is None:
                user_id = self.db.create_user(spec.username, None, is_bot=True, builtin=True, bio=spec.description,
                                              title="BOT")
            elif not row["builtin"]:
                log.warning("cannot create bot %s: a regular account has that name", spec.username)
                del self.bots.specs[key]
                continue
            else:
                user_id = row["id"]
                self.db.update_user(user_id, bio=spec.description, disabled=0)
            self.db.set_bot_profiles(user_id, [p.to_json() for p in spec.profiles])
            active.add(spec.username.lower())
        for row in self.db.list_bots():
            if row["builtin"] and row["username"].lower() not in active:
                self.db.update_user(row["id"], disabled=1)

    def _restore_games(self) -> None:
        for row in self.db.started_games():
            try:
                players = []
                for color in ("white", "black"):
                    urow = self.db.get_user(row[f"{color}_id"]) if row[f"{color}_id"] else None
                    players.append(Player(row[f"{color}_id"], row[f"{color}_name"], row[f"{color}_rating"],
                                          bot=bool(urow and urow["is_bot"]), title=urow["title"] if urow else None,
                                          profile=row_profile(row, color)))
                game = LiveGame.from_row(row, players[0], players[1])
            except (ValueError, GameError, TypeError) as exc:
                log.warning("cannot restore game %s: %s", row["id"], exc)
                self.db.update_game(row["id"], status="aborted", ended_at=time.time())
                continue
            self.games[game.id] = game
            if game.ensure_time_left(CORRESPONDENCE_RESTART_GRACE):
                self._persist(game)   # the deadline passed (or nearly) while the server was down
            for color in (WHITE, BLACK):
                self.bots.attach(game, color)
            self._schedule(game)
            self._kick_bot(game)
        if self.games:
            log.info("restored %d live games", len(self.games))

    # ------------------------------------------------------------------ users

    @staticmethod
    def _rating_json(r) -> dict:
        return {"rating": round(r["rating"]), "rd": round(r["rd"]), "provisional": r["rd"] > PROVISIONAL_RD,
                "games": r["games"], "wins": r["wins"], "losses": r["losses"], "draws": r["draws"]}

    def user_json(self, row, ratings: bool = False, me: bool = False) -> dict:
        data = {"id": row["id"], "name": row["username"], "bot": bool(row["is_bot"]),
                "builtin": bool(row["builtin"]), "title": row["title"], "bio": row["bio"],
                "online": self.hub.is_online(row["id"]) or bool(row["builtin"]),
                "avatar": int(row["avatar_at"]) if "avatar_at" in row.keys() and row["avatar_at"] else None,
                "createdAt": int(row["created_at"] * 1000)}
        if me:
            data["admin"] = bool(row["is_admin"])
            if not row["is_bot"]:
                data["matchmakingBan"] = self.fairplay.ban_json(self.fairplay.active_ban(row["id"]))
        if ratings:
            data["ratings"] = {perf: self._rating_json(r) for perf, r in self.db.get_ratings(row["id"]).items()}
        if row["is_bot"]:
            by_profile = self.db.get_profile_ratings(row["id"]) if ratings else {}
            data["profiles"] = []
            for p in self.db.bot_profiles(row["id"]):
                item = {"id": p["pid"], "name": p["name"], "description": p["description"],
                        "ratingHint": p["rating_hint"]}
                if ratings:
                    item["ratings"] = {perf: self._rating_json(r) for perf, r in by_profile.get(p["pid"], {}).items()}
                data["profiles"].append(item)
        return data

    def _rating(self, user_id: int, perf: str, profile: dict | None = None):
        """Rating row; a bot profile without games starts near its rating hint."""
        pid = profile["id"] if profile else ""
        hint = profile.get("ratingHint") if profile else None
        return self.db.get_rating(user_id, perf, pid, default=hint, default_rd=200.0 if hint else None)

    def _profile_for(self, row, pid) -> dict | None:
        """Resolve a bot profile id (None = the bot's default); None for accounts without profiles."""
        if not row["is_bot"]:
            return None
        profiles = self.db.bot_profiles(row["id"])
        if not profiles:
            return None
        if pid in (None, ""):
            spec = self.bots.spec_for(row["username"])
            default = spec.default_profile.id if spec and spec.default_profile else profiles[0]["pid"]
            chosen = next((p for p in profiles if p["pid"] == default), profiles[0])
        else:
            chosen = next((p for p in profiles if p["pid"] == str(pid)), None)
            if chosen is None:
                raise GameError("bad_profile", f"у бота {row['username']} нет профиля {pid!r}")
        return {"id": chosen["pid"], "name": chosen["name"], "ratingHint": chosen["rating_hint"]}

    def _player(self, row, perf: str, profile: dict | None = None) -> Player:
        r = self._rating(row["id"], perf, profile)
        ref = {"id": profile["id"], "name": profile["name"]} if profile else None
        return Player(row["id"], row["username"], round(r["rating"]), r["rd"] > PROVISIONAL_RD,
                      bool(row["is_bot"]), row["title"], ref)

    def client_ip(self, req: Request) -> str:
        """The address of the person: the peer (or the visitor's address from a PROXY protocol header,
        see net/proxy.py), or, behind our own reverse proxy, what the proxy saw."""
        if self.config.trust_proxy:
            forwarded = req.header("x-forwarded-for")
            if forwarded:
                return forwarded.split(",")[-1].strip()[:64] or req.remote
            real = req.header("x-real-ip")
            if real:
                return real.strip()[:64]
        return req.remote

    def device_of(self, req: Request) -> str | None:
        """The signed device id from the visitor's cookie (server/identity.py), or None."""
        return self.devices.verify(req.cookies.get(DEVICE_COOKIE))

    def _visitor(self, req: Request) -> tuple[str, str, str | None]:
        """(address, User-Agent, device id) of a request, for the event log."""
        return self.client_ip(req), req.header("user-agent"), self.device_of(req)

    def _give_device(self, req: Request, resp: Response) -> Response:
        """A browser without a (valid) device cookie gets one."""
        if self.device_of(req) is None:
            _, value = self.devices.new()
            resp.set_cookie(DEVICE_COOKIE, value, max_age=DEVICE_TTL, secure=self.config.secure_cookies)
        return resp

    def _user_from_token(self, token: str | None, ip: str | None = None, ua: str | None = None):
        if not token:
            return None
        row = self.db.user_for_token(auth.token_hash(token))
        if row is not None:
            # Writing on every request would be a lot for a small server: refresh at most every 20 seconds,
            # or at once when the same session shows up from another address.
            now = time.time()
            moved = ip is not None and row["token_last_ip"] not in (None, ip)
            if moved:
                self.watch.record("ip_change", row, ip, ua, data={"from": row["token_last_ip"]})
            if moved or not row["token_last_used"] or now - row["token_last_used"] > 20:
                self.db.touch_token(row["token_id"], row["id"], ip, (ua or "")[:300] or None)
        return row

    def request_user(self, req: Request):
        ip, ua = self.client_ip(req), req.header("user-agent")
        authz = req.header("authorization")
        if authz.lower().startswith("bearer "):
            return self._user_from_token(authz[7:].strip(), ip, ua), "token"
        token = req.cookies.get(SESSION_COOKIE)
        if token:
            return self._user_from_token(token, ip, ua), "cookie"
        return None, None

    def _same_origin(self, req: Request) -> bool:
        origin = req.header("origin")
        if not origin:
            return True
        return urlsplit(origin).netloc == req.header("host")

    def _require_user(self, req: Request, allow_cookie_unsafe: bool = False):
        user, via = self.request_user(req)
        if user is None:
            raise HttpError(401, "требуется вход", "unauthorized")
        if via == "cookie" and req.method not in ("GET", "HEAD") and not self._same_origin(req):
            raise HttpError(403, "cross-origin request", "forbidden")
        return user

    # ------------------------------------------------------------------ HTTP routes

    def _register_routes(self) -> None:
        r = self.router
        r.add("GET", "/", self.http_index)
        r.add("GET", "/static/{path:path}", self.http_static)
        r.add("GET", "/sw.js", lambda req: self._static_file("sw.js", req))
        r.add("GET", "/manifest.webmanifest", lambda req: self._static_file("manifest.webmanifest", req))
        r.add("GET", "/game/{id}", lambda req: self._redirect(f"/#/game/{req.params['id']}"))
        r.add("GET", "/@/{name}", lambda req: self._redirect(f"/#/@/{req.params['name']}"))
        r.add("GET", "/api/health", self.http_health)
        r.add("GET", "/api/stats", self.http_stats)
        r.add("POST", "/api/register", self.http_register)
        r.add("POST", "/api/login", self.http_login)
        r.add("POST", "/api/logout", self.http_logout)
        r.add("GET", "/api/me", self.http_me)
        r.add("GET", "/api/users", self.http_user_search)
        r.add("GET", "/api/users/{name}", self.http_user)
        r.add("GET", "/api/users/{name}/games", self.http_user_games)
        r.add("GET", "/api/users/{name}/games.pgn", self.http_user_games_pgn)
        r.add("GET", "/api/games/{id}", self.http_game)
        r.add("GET", "/api/games/{id}/pgn", self.http_game_pgn)
        r.add("GET", "/api/games/{id}/analysis", self.http_get_analysis)
        r.add("POST", "/api/games/{id}/analysis", self.http_start_analysis)
        r.add("POST", "/api/import", self.http_import)
        r.add("POST", "/api/pgn/parse", self.http_parse_pgn)
        r.add("GET", "/api/messages", self.http_messages)
        r.add("POST", "/api/position", self.http_position)
        r.add("GET", "/api/bots", self.http_bots)
        r.add("GET", "/api/leaderboard/{perf}", self.http_leaderboard)
        r.add("GET", "/api/live", self.http_live)
        r.add("GET", "/api/lobby", self.http_lobby)
        r.add("GET", "/api/tokens", self.http_tokens)
        r.add("POST", "/api/tokens", self.http_create_token)
        r.add("DELETE", "/api/tokens/{id}", self.http_delete_token)
        r.add("POST", "/api/account/bot", self.http_upgrade_bot)
        r.add("POST", "/api/account/profile", self.http_update_profile)
        r.add("POST", "/api/account/avatar", self.http_set_avatar)
        r.add("DELETE", "/api/account/avatar", self.http_delete_avatar)
        r.add("GET", "/api/users/{name}/avatar", self.http_avatar)
        r.add("DELETE", "/api/admin/users/{name}/avatar", self.http_admin_delete_avatar)
        r.add("GET", "/api/puzzles/next", self.http_next_puzzle)
        r.add("GET", "/api/puzzles/{id}", self.http_puzzle)
        r.add("POST", "/api/puzzles/{id}/check", self.http_check_puzzle)
        r.add("POST", "/api/puzzles/{id}/hint", self.http_puzzle_hint)
        r.add("POST", "/api/puzzles/{id}/solution", self.http_puzzle_solution)
        r.add("GET", "/api/training/mistakes", self.http_mistakes)
        r.add("GET", "/api/tournaments", self.http_tournaments)
        r.add("POST", "/api/tournaments", self.http_create_tournament)
        r.add("GET", "/api/tournaments/{id}", self.http_tournament)
        r.add("GET", "/api/tournaments/{id}/pgn", self.http_tournament_pgn)
        r.add("POST", "/api/tournaments/{id}/{action}", self.http_tournament_action)
        r.add("GET", "/api/admin/status", self.http_admin_status)
        r.add("GET", "/api/admin/bots", self.http_admin_bots)
        r.add("POST", "/api/admin/bots/reload", self.http_admin_bots_reload)
        r.add("POST", "/api/admin/bots/{name}", self.http_admin_bot_edit)
        r.add("POST", "/api/admin/bots/{name}/check", self.http_admin_bot_check)
        r.add("POST", "/api/admin/settings", self.http_admin_settings)
        r.add("POST", "/api/admin/users/{name}", self.http_admin_user)
        r.add("GET", "/api/admin/fairplay", self.http_admin_fairplay)
        r.add("POST", "/api/admin/users/{name}/matchmaking-ban", self.http_admin_mm_ban)
        r.add("DELETE", "/api/admin/users/{name}/matchmaking-ban", self.http_admin_mm_lift)
        r.add("POST", "/api/admin/games/{id}/void", self.http_admin_void_game)
        self.watch.register(r)
        self.announcements.register(r)
        self.push.register(r)
        self.invites.register(r)
        self.support.register(r)

    @staticmethod
    async def _redirect(location: str) -> Response:
        return Response.redirect(location)

    async def http_index(self, req: Request) -> Response:
        return self._give_device(req, self.static.response("index.html", req))

    async def _static_file(self, name: str, req: Request) -> Response:
        return self.static.response(name, req)

    async def http_static(self, req: Request) -> Response:
        return self.static.response(req.params["path"], req)

    async def http_health(self, req: Request) -> Response:
        return Response.json({"ok": True, "version": __version__, "protocol": PROTOCOL_VERSION})

    async def http_stats(self, req: Request) -> Response:
        return Response.json({"online": self.hub.online_count(), "games": len(self.games),
                              "seeks": len(self.seeks.seeks), "engine": self.review.name,
                              "puzzles": self.db.count_puzzles(), "version": __version__,
                              "registration": self._registration_open()})

    def _rate_limit_login(self, req: Request) -> None:
        """Sign-in and registration attempts per device (or real address); visitors the server cannot
        tell apart share one larger allowance. Password guessing is also stopped per account."""
        key = client_key(self.client_ip(req), self.device_of(req))
        if not self._login_attempts.allow(key, LOGINS_ANONYMOUS if key == "anonymous" else None):
            raise HttpError(429, "слишком много попыток, подождите минуту", "rate_limited")

    def _recent_failures(self, username: str) -> deque:
        failures = self._login_failures[username.lower()]
        now = time.time()
        while failures and now - failures[0] > LOGIN_FAILURE_WINDOW:
            failures.popleft()
        return failures

    def _session_response(self, user, req: Request, status: int = 200) -> Response:
        token = auth.new_token()
        ip, ua, device = self._visitor(req)
        ua = ua[:300]
        self.db.add_token(auth.token_hash(token), user["id"], "session", expires_at=time.time() + SESSION_TTL,
                          ip=ip, ua=ua, device=device)
        self.db.update_user(user["id"], last_seen=time.time(), last_ip=ip, last_ua=ua or None)
        resp = Response.json({"user": self.user_json(user, ratings=True, me=True), "token": token}, status)
        resp.set_cookie(SESSION_COOKIE, token, max_age=SESSION_TTL, secure=self.config.secure_cookies)
        return self._give_device(req, resp)

    def _registration_open(self) -> bool:
        return self.config.allow_registration and bool(self.db.get_setting("registration", True))

    async def http_register(self, req: Request) -> Response:
        if not self._registration_open():
            raise HttpError(403, "регистрация закрыта", "registration_closed")
        if not self._same_origin(req):
            raise HttpError(403, "cross-origin request", "forbidden")
        self._rate_limit_login(req)
        device = self.device_of(req)
        if device is not None and self._registrations.count(device) >= REGISTRATIONS_PER_DEVICE:
            raise HttpError(429, "с этого устройства уже зарегистрировано много аккаунтов, попробуйте завтра",
                            "rate_limited")
        body = req.json()
        username, password = body.get("username"), body.get("password")
        error = auth.validate_username(username) or auth.validate_password(password)
        if error:
            raise HttpError(400, error, "invalid")
        if self.db.get_user_by_name(username) is not None or self.bots.spec_for(username):
            raise HttpError(409, "это имя уже занято", "name_taken")
        password_hash = await asyncio.to_thread(auth.hash_password, password)
        try:
            # The first person to register on a fresh server becomes its administrator.
            user_id = self.db.create_user(username, password_hash, is_admin=self.db.count_admins() == 0)
        except Exception:  # noqa: BLE001 - unique race
            raise HttpError(409, "это имя уже занято", "name_taken") from None
        if device is not None:
            self._registrations.allow(device)
        created = self.db.get_user(user_id)
        self.watch.record("register", created, self.client_ip(req), req.header("user-agent"), device=device)
        return self._session_response(created, req, 201)

    async def http_login(self, req: Request) -> Response:
        if not self._same_origin(req):
            raise HttpError(403, "cross-origin request", "forbidden")
        ip, ua, device = self._visitor(req)
        self._rate_limit_login(req)
        body = req.json()
        typed = str(body.get("username", ""))[:60]
        failures = self._recent_failures(typed)
        if len(failures) >= LOGIN_FAILURES_PER_ACCOUNT:
            self.watch.record("login_failed", None, ip, ua, username=typed, data={"reason": "locked"}, device=device)
            raise HttpError(429, "слишком много неудачных попыток входа в этот аккаунт, попробуйте позже",
                            "rate_limited")
        user = self.db.get_user_by_name(typed)
        ok = user is not None and not user["disabled"] and await asyncio.to_thread(
            auth.verify_password, str(body.get("password", "")), user["password_hash"])
        if not ok:
            reason = "no_user" if user is None else "banned" if user["disabled"] else "password"
            self.watch.record("login_failed", user, ip, ua, username=typed[:60], data={"reason": reason},
                              device=device)
            failures.append(time.time())
            raise HttpError(401, "неверное имя или пароль", "bad_credentials")
        self.watch.record("login", user, ip, ua, device=device)
        return self._session_response(user, req)

    async def http_logout(self, req: Request) -> Response:
        if not self._same_origin(req):
            raise HttpError(403, "cross-origin request", "forbidden")
        token = req.cookies.get(SESSION_COOKIE)
        if token:
            user = self.db.user_for_token(auth.token_hash(token))
            if user is not None:
                self.watch.record("logout", user, *self._visitor(req)[:2], device=self.device_of(req))
            self.db.delete_token_hash(auth.token_hash(token))
        resp = Response.json({"ok": True})
        resp.set_cookie(SESSION_COOKIE, "", max_age=0, secure=self.config.secure_cookies)
        return resp

    async def http_me(self, req: Request) -> Response:
        user, _ = self.request_user(req)
        return self._give_device(req, Response.json({"user": self.user_json(user, ratings=True, me=True) if user else None}))

    def _get_user_or_404(self, name: str):
        row = self.db.get_user_by_name(name)
        if row is None:
            raise HttpError(404, "пользователь не найден", "not_found")
        return row

    async def http_user_search(self, req: Request) -> Response:
        q = req.query.get("q", "")
        rows = self.db.search_users(q, 10) if q else []
        return Response.json([self.user_json(r) for r in rows])

    async def http_user(self, req: Request) -> Response:
        row = self._get_user_or_404(req.params["name"])
        data = self.user_json(row, ratings=True)
        data["playing"] = [g.id for g in self.games.values() if g.color_of(row["id"]) is not None]
        data["gameCount"] = self.db.count_user_games(row["id"])
        return Response.json(data)

    def _game_summary(self, row) -> dict:
        return {"id": row["id"], "source": row["source"], "white": row["white_name"], "black": row["black_name"],
                "whiteRating": row["white_rating"], "blackRating": row["black_rating"],
                "whiteDiff": row["white_diff"], "blackDiff": row["black_diff"], "rated": bool(row["rated"]),
                "perf": row["perf"],
                "tc": tc.name if (tc := tc_from_row(row)) else None,
                "status": row["status"], "result": row["result"],
                "plies": len((row["moves"] or "").split()), "createdAt": int(row["created_at"] * 1000),
                "voided": bool(row_extra(row).get("voided"))}

    async def http_user_games(self, req: Request) -> Response:
        row = self._get_user_or_404(req.params["name"])
        limit = _int(req.query.get("limit"), 20, 1, 100)
        offset = _int(req.query.get("offset"), 0, 0, 1_000_000)
        rows = self.db.user_games(row["id"], limit, offset)
        analysed = self.db.analysed_ids([g["id"] for g in rows])
        result = []
        for g in rows:
            item = self._game_summary(g)
            item["analysed"] = g["id"] in analysed or self.analysis.is_running(g["id"])
            result.append(item)
        return Response.json(result)

    def _site(self, req: Request) -> str:
        if self.config.public_url:
            return self.config.public_url.rstrip("/")
        return f"http://{req.header('host') or 'localhost'}"

    async def http_user_games_pgn(self, req: Request) -> Response:
        row = self._get_user_or_404(req.params["name"])
        rows = self.db.user_games(row["id"], _int(req.query.get("max"), 1000, 1, 10000), 0)
        site = self._site(req)
        text = "\n".join(row_to_pgn(g, site, self.db.get_analysis(g["id"])) for g in rows
                         if g["status"] != "aborted")
        return Response(text, 200, "application/x-chess-pgn; charset=utf-8",
                        [("Content-Disposition", f'attachment; filename="{row["username"]}.pgn"')])

    def _game_json(self, game_id: str) -> dict:
        live = self.games.get(game_id)
        if live is not None:
            return live.to_json()
        row = self.db.get_game(game_id)
        if row is None:
            raise HttpError(404, "партия не найдена", "not_found")
        return row_to_json(row, self.db.get_analysis(game_id))

    async def http_game(self, req: Request) -> Response:
        return Response.json(self._game_json(req.params["id"]))

    async def http_game_pgn(self, req: Request) -> Response:
        game_id = req.params["id"]
        if game_id in self.games:
            self._persist(self.games[game_id])
        row = self.db.get_game(game_id)
        if row is None:
            raise HttpError(404, "партия не найдена", "not_found")
        text = row_to_pgn(row, self._site(req), self.db.get_analysis(game_id))
        return Response(text, 200, "application/x-chess-pgn; charset=utf-8",
                        [("Content-Disposition", f'attachment; filename="chesslab_{game_id}.pgn"')])

    async def http_get_analysis(self, req: Request) -> Response:
        game_id = req.params["id"]
        data = self.db.get_analysis(game_id)
        if data is not None:
            return Response.json({"status": "done", "analysis": data})
        if self.analysis.is_running(game_id):
            done, total = self.analysis.progress.get(game_id, (0, 0))
            return Response.json({"status": "running", "done": done, "total": total,
                                  "queue": self.analysis.queue_position(game_id)})
        return Response.json({"status": "none"})

    async def http_start_analysis(self, req: Request) -> Response:
        user = self._require_user(req)
        game_id = req.params["id"]
        if game_id in self.games:
            raise HttpError(409, "партия ещё идёт", "game_in_progress")
        row = self.db.get_game(game_id)
        if row is None:
            raise HttpError(404, "партия не найдена", "not_found")
        if self.db.get_analysis(game_id) is not None:
            return Response.json({"status": "done"})
        moves = (row["moves"] or "").split()
        if not moves:
            raise HttpError(400, "в партии нет ходов", "empty_game")
        if self.analysis.is_running(game_id):
            return Response.json({"status": "running", "queue": self.analysis.queue_position(game_id)})
        for gid in [g for g in self._analysis_requests if not self.analysis.is_running(g)]:
            del self._analysis_requests[gid]
        mine = sum(1 for uid in self._analysis_requests.values() if uid == user["id"])
        if not self.is_admin(user) and mine >= MAX_ANALYSES_PER_USER:
            raise HttpError(429, "дождитесь окончания разбора ваших прошлых партий", "rate_limited")
        self._analysis_requests[game_id] = user["id"]
        position = self.analysis.start(game_id, row["initial_fen"], moves, self._analysis_progress,
                                       self._analysis_done)
        return Response.json({"status": "running", "queue": position})

    async def _analysis_progress(self, game_id: str, done: int, total: int) -> None:
        await self.hub.to_room(f"game:{game_id}", {"t": "analysisProgress", "game": game_id,
                                                   "done": done, "total": total})

    async def _analysis_done(self, game_id: str, data: dict | None, error: str | None) -> None:
        if data is None:
            await self.hub.to_room(f"game:{game_id}", {"t": "analysisError", "game": game_id, "error": error})
            return
        self.db.save_analysis(game_id, self.review.name, self.review.depth, data)
        row = self.db.get_game(game_id)
        if row is not None and row["source"] == "live":
            moves = (row["moves"] or "").split()
            for spot in mistake_positions(row["initial_fen"], moves, data):
                owner = row["white_id"] if spot["color"] == WHITE else row["black_id"]
                owner_row = self.db.get_user(owner) if owner else None
                if owner_row is None or owner_row["is_bot"]:
                    continue
                self.db.add_puzzle(spot["fen"], spot["best"], 1500.0, "mistake", themes=spot["judgment"],
                                   setup=False, ext_id=f"mistake:{game_id}:{spot['ply']}", game_id=game_id,
                                   owner_id=owner)
        await self.hub.to_room(f"game:{game_id}", {"t": "analysis", "game": game_id,
                                                   "analysis": self.db.get_analysis(game_id)})
        await self.fairplay.on_analysis(game_id, data)

    async def http_import(self, req: Request) -> Response:
        user = self._require_user(req)
        body = req.json()
        text = body.get("pgn")
        if not isinstance(text, str) or not text.strip():
            raise HttpError(400, "пустой PGN", "invalid")
        ids, errors = [], []
        for item in read_games(text):
            if len(ids) >= 200:
                errors.append("импортировано максимум 200 партий за раз")
                break
            if not hasattr(item, "moves"):
                errors.append(str(item))
                continue
            headers = item.headers
            game_id = self._new_game_id()
            result = headers.get("Result", "*")
            if result not in ("1-0", "0-1", "1/2-1/2", "*"):
                result = "*"
            created = time.time()
            self.db.insert_game({
                "id": game_id, "source": "import", "white_id": None, "black_id": None,
                "white_name": headers.get("White", "?")[:60], "black_name": headers.get("Black", "?")[:60],
                "white_rating": _int(headers.get("WhiteElo"), 0, 0, 4000) or None,
                "black_rating": _int(headers.get("BlackElo"), 0, 0, 4000) or None,
                "rated": 0, "perf": None, "tc_base": None, "tc_inc": None,
                "initial_fen": item.initial_fen if item.initial_fen == STARTING_FEN else Board(item.initial_fen).fen(),
                "moves": " ".join(m.uci() for m in item.moves), "clock_log": "",
                "status": "imported", "result": result,
                "headers": json.dumps({k: v for k, v in headers.items()}, ensure_ascii=False),
                "owner_id": user["id"], "created_at": created, "ended_at": created,
            })
            ids.append(game_id)
        return Response.json({"games": ids, "errors": errors[:20]})

    async def http_parse_pgn(self, req: Request) -> Response:
        """Parse the first game of a PGN without storing it (for the analysis board)."""
        text = req.json().get("pgn")
        if not isinstance(text, str) or not text.strip():
            raise HttpError(400, "пустой PGN", "invalid")
        for item in read_games(text):
            if not hasattr(item, "moves"):
                raise HttpError(400, str(item), "invalid_pgn")
            info = position_info(item.initial_fen, [m.uci() for m in item.moves])
            info["headers"] = item.headers
            return Response.json(info)
        raise HttpError(400, "партия не найдена", "invalid_pgn")

    async def http_messages(self, req: Request) -> Response:
        user = self._require_user(req)
        partners = []
        for row in self.db.dm_partners(user["id"]):
            _, a, b = row["room"].split(":")
            other_id = int(b) if int(a) == user["id"] else int(a)
            other = self.db.get_user(other_id)
            if other is not None:
                partners.append({"name": other["username"], "online": self.hub.is_online(other_id),
                                 "ts": int(row["ts"] * 1000)})
        return Response.json(partners)

    async def http_position(self, req: Request) -> Response:
        body = req.json()
        try:
            return Response.json(position_info(body.get("fen"), body.get("moves")))
        except GameError as exc:
            raise HttpError(400, exc.message, exc.code) from None

    async def http_bots(self, req: Request) -> Response:
        result = []
        for row in self.db.list_bots():
            data = self.user_json(row, ratings=True)
            spec = self.bots.spec_for(row["username"])
            data["hosted"] = spec is not None   # runs on this server (always available)
            if spec is not None and spec.default_profile is not None:
                data["defaultProfile"] = spec.default_profile.id
            result.append(data)
        return Response.json(result)

    async def http_leaderboard(self, req: Request) -> Response:
        perf = req.params["perf"]
        if perf not in PERFS:
            raise HttpError(404, "нет такой категории", "not_found")
        who = req.query.get("who")
        bots = True if who == "bots" else False if who == "people" else None
        rows = self.db.leaderboard(perf, _int(req.query.get("limit"), 50, 1, 200), bots=bots)
        return Response.json([{"name": r["username"], "bot": bool(r["is_bot"]), "title": r["title"],
                               "profile": {"id": r["profile"], "name": r["profile_name"] or r["profile"]}
                               if r["profile"] else None,
                               "rating": round(r["rating"]), "rd": round(r["rd"]),
                               "provisional": r["rd"] > PROVISIONAL_RD, "games": r["games"]} for r in rows])

    def _live_list(self) -> list[dict]:
        now = time.monotonic()
        return [{"id": g.id, "white": g.white.to_json(), "black": g.black.to_json(), "rated": g.rated,
                 "tc": g.tc.to_json() if g.tc else None, "perf": g.perf, "ply": g.ply, "fen": g.board.fen(),
                 "lastMove": g.moves[-1] if g.moves else None, "clock": g.clock_json(now)}
                for g in sorted(self.games.values(), key=lambda g: -g.created_at)
                if not g.correspondence][:60]   # correspondence games sit for days: not for TV

    async def http_live(self, req: Request) -> Response:
        return Response.json(self._live_list())

    async def http_lobby(self, req: Request) -> Response:
        return Response.json(self._lobby_snapshot())

    async def http_tokens(self, req: Request) -> Response:
        user = self._require_user(req)
        return Response.json([{"id": t["id"], "name": t["name"], "createdAt": int(t["created_at"] * 1000),
                               "lastUsed": int(t["last_used"] * 1000) if t["last_used"] else None}
                              for t in self.db.list_tokens(user["id"])])

    async def http_create_token(self, req: Request) -> Response:
        user = self._require_user(req)
        name = _clean_text(req.json().get("name", ""), 60) or "token"
        token = auth.new_token()
        ip, ua, device = self._visitor(req)
        ua = ua[:300]
        token_id = self.db.add_token(auth.token_hash(token), user["id"], "api", name, ip=ip, ua=ua, device=device)
        self.watch.record("token_create", user, ip, ua, data={"name": name}, device=device)
        return Response.json({"id": token_id, "name": name, "token": token}, 201)

    async def http_delete_token(self, req: Request) -> Response:
        user = self._require_user(req)
        if not self.db.delete_token(user["id"], _int(req.params["id"], -1, -1, 1 << 62)):
            raise HttpError(404, "токен не найден", "not_found")
        self.watch.record("token_delete", user, *self._visitor(req)[:2], device=self.device_of(req))
        return Response.json({"ok": True})

    async def http_upgrade_bot(self, req: Request) -> Response:
        user = self._require_user(req)
        if user["is_bot"]:
            return Response.json({"ok": True})
        if self.db.count_user_games(user["id"]) > 0:
            raise HttpError(400, "в бота можно превратить только аккаунт без сыгранных партий", "has_games")
        self.db.update_user(user["id"], is_bot=1, title="BOT")
        self.watch.record("bot_upgrade", user, *self._visitor(req)[:2], device=self.device_of(req))
        return Response.json({"ok": True})

    async def http_set_avatar(self, req: Request) -> Response:
        user = self._require_user(req)
        if user["builtin"]:
            raise HttpError(400, "встроенных ботов настраивают при запуске сервера", "invalid")
        if req.header("content-type").split(";")[0].strip().lower() != "image/png":
            raise HttpError(415, "аватар загружается картинкой PNG", "bad_image")
        if len(req.body) > avatars.MAX_UPLOAD:
            raise HttpError(413, "картинка слишком большая", "too_big")
        if not self._avatar_uploads.allow(user["id"]):
            raise HttpError(429, "аватар меняли слишком часто, попробуйте через час", "rate_limited")
        try:
            png = avatars.clean(req.body)
        except avatars.AvatarError:
            raise HttpError(400, "не получилось прочитать картинку: нужен PNG от 16 до 256 точек по стороне",
                            "bad_image") from None
        self.db.set_avatar(user["id"], png)
        self.watch.record("avatar", user, *self._visitor(req)[:2], device=self.device_of(req))
        return Response.json(self.user_json(self.db.get_user(user["id"]), me=True))

    async def http_delete_avatar(self, req: Request) -> Response:
        user = self._require_user(req)
        self.db.set_avatar(user["id"], None)
        return Response.json(self.user_json(self.db.get_user(user["id"]), me=True))

    async def http_admin_delete_avatar(self, req: Request) -> Response:
        admin = self._require_admin(req)
        row = self._get_user_or_404(req.params["name"])
        self.db.set_avatar(row["id"], None)
        self.watch.audit(admin, "avatar_delete", row["username"])
        return Response.json({"ok": True})

    async def http_avatar(self, req: Request) -> Response:
        """Always a PNG the server drew itself; a transparent dot for accounts without a picture."""
        row = self.db.get_user_by_name(req.params["name"])
        found = self.db.get_avatar(row["id"]) if row is not None and not row["disabled"] else None
        body = found["png"] if found else avatars.EMPTY
        return Response(body, 200, "image/png", [
            ("Cache-Control", "public, max-age=300"),
            ("X-Content-Type-Options", "nosniff"),
            ("Content-Security-Policy", "default-src 'none'; sandbox"),
            ("Content-Disposition", 'inline; filename="avatar.png"'),
            ("Cross-Origin-Resource-Policy", "same-origin"),
        ])

    async def http_update_profile(self, req: Request) -> Response:
        user = self._require_user(req)
        body = req.json()
        bio = _clean_text(body.get("bio", ""), 400)
        if bio != user["bio"]:
            self.watch.record("profile", user, *self._visitor(req)[:2], data={"bio": bio, "was": user["bio"]},
                              device=self.device_of(req))
        self.db.update_user(user["id"], bio=bio)
        return Response.json({"user": self.user_json(self.db.get_user(user["id"]), ratings=True)})

    # -- puzzles

    async def http_next_puzzle(self, req: Request) -> Response:
        user, _ = self.request_user(req)
        if req.query.get("mode") == "mistakes":
            if user is None:
                raise HttpError(401, "требуется вход", "unauthorized")
            rows = self.db.mistake_puzzles(user["id"])
            return Response.json({"puzzle": puzzle_json(rows[0]) if rows else None, "left": len(rows)})
        rating = self.db.get_rating(user["id"], "puzzle")["rating"] if user else 1500.0
        row = None
        for width in (150, 300, 600, 1200, 4000):
            row = pick(self.db.puzzle_candidates(user["id"] if user else None, rating - width, rating + width))
            if row is not None:
                break
        return Response.json({"puzzle": puzzle_json(row) if row else None,
                              "rating": round(rating), "total": self.db.count_puzzles()})

    async def http_puzzle(self, req: Request) -> Response:
        row = self.db.get_puzzle(_int(req.params["id"], -1, -1, 1 << 62))
        if row is None:
            raise HttpError(404, "задача не найдена", "not_found")
        return Response.json({"puzzle": puzzle_json(row)})

    async def http_check_puzzle(self, req: Request) -> Response:
        user, via = self.request_user(req)
        row = self.db.get_puzzle(_int(req.params["id"], -1, -1, 1 << 62))
        if row is None:
            raise HttpError(404, "задача не найдена", "not_found")
        played = req.json().get("moves")
        if not isinstance(played, list) or not all(isinstance(m, str) for m in played) or len(played) > 50:
            raise HttpError(400, "moves must be a list", "invalid")
        result = check_solution(row, played)
        if result["status"] in ("win", "fail"):
            result["solution"] = row["moves"].split()[1 if row["setup"] else 0:]
            if user is not None and (via != "cookie" or self._same_origin(req)):
                first = self.db.get_attempt(user["id"], row["id"]) is None
                win = result["status"] == "win"
                self.db.record_attempt(user["id"], row["id"], win)
                if first and row["source"] != "mistake":
                    r = self.db.get_rating(user["id"], "puzzle")
                    me = Glicko(r["rating"], r["rd"], r["vol"])
                    pz = Glicko(row["rating"], row["rd"], row["vol"])
                    new_me = glicko2_update(me, [(pz, 1.0 if win else 0.0)])
                    new_pz = glicko2_update(pz, [(me, 0.0 if win else 1.0)])
                    self.db.save_rating(user["id"], "puzzle", new_me, 1.0 if win else 0.0)
                    self.db.update_puzzle_rating(row["id"], new_pz)
                    result["rating"] = round(new_me.rating)
                    result["ratingDiff"] = round(new_me.rating) - round(me.rating)
        return Response.json(result)

    def _puzzle_or_404(self, req: Request):
        row = self.db.get_puzzle(_int(req.params["id"], -1, -1, 1 << 62))
        if row is None:
            raise HttpError(404, "задача не найдена", "not_found")
        return row

    def _forfeit_puzzle(self, req: Request, row, rated_loss: bool) -> dict:
        """A hint makes the puzzle unrated for this user; giving up also counts as a loss."""
        user, via = self.request_user(req)
        result = {}
        if user is None or (via == "cookie" and not self._same_origin(req)):
            return result
        first = self.db.get_attempt(user["id"], row["id"]) is None
        self.db.record_attempt(user["id"], row["id"], False)
        if first and rated_loss and row["source"] != "mistake":
            r = self.db.get_rating(user["id"], "puzzle")
            me = Glicko(r["rating"], r["rd"], r["vol"])
            pz = Glicko(row["rating"], row["rd"], row["vol"])
            new_me = glicko2_update(me, [(pz, 0.0)])
            self.db.save_rating(user["id"], "puzzle", new_me, 0.0)
            self.db.update_puzzle_rating(row["id"], glicko2_update(pz, [(me, 1.0)]))
            result.update(rating=round(new_me.rating), ratingDiff=round(new_me.rating) - round(me.rating))
        return result

    async def http_puzzle_hint(self, req: Request) -> Response:
        row = self._puzzle_or_404(req)
        played = req.json().get("moves") or []
        if not isinstance(played, list) or not all(isinstance(m, str) for m in played):
            raise HttpError(400, "moves must be a list", "invalid")
        expected = next_expected(row, played)
        if expected is None:
            raise HttpError(400, "подсказки для этой позиции нет", "invalid")
        self._forfeit_puzzle(req, row, rated_loss=False)
        return Response.json({"square": expected[:2]})

    async def http_puzzle_solution(self, req: Request) -> Response:
        row = self._puzzle_or_404(req)
        result = {"solution": solution_moves(row)}
        result.update(self._forfeit_puzzle(req, row, rated_loss=True))
        return Response.json(result)

    async def http_mistakes(self, req: Request) -> Response:
        user = self._require_user(req)
        rows = self.db.mistake_puzzles(user["id"], unsolved_only=False, limit=200)
        return Response.json([puzzle_json(r) for r in rows])

    # -- tournaments

    async def http_tournaments(self, req: Request) -> Response:
        active = [t.to_json() for t in sorted(self.tournaments.tournaments.values(), key=lambda t: -t.created_at)]
        ids = {t["id"] for t in active}
        recent = [self.tournaments.get(row["id"]).to_json() for row in self.db.list_tournaments(limit=30)
                  if row["id"] not in ids]
        return Response.json({"active": active, "recent": recent})

    async def http_tournament(self, req: Request) -> Response:
        try:
            return Response.json(self.tournaments.get(req.params["id"]).to_json(detail=True))
        except GameError as exc:
            raise HttpError(404, exc.message, exc.code) from None

    async def http_tournament_pgn(self, req: Request) -> Response:
        try:
            t = self.tournaments.get(req.params["id"])
        except GameError as exc:
            raise HttpError(404, exc.message, exc.code) from None
        return Response(self.tournaments.pgn(t, self._site(req)), 200, "application/x-chess-pgn; charset=utf-8",
                        [("Content-Disposition", f'attachment; filename="tournament_{t.id}.pgn"')])

    async def http_create_tournament(self, req: Request) -> Response:
        user = self._require_user(req)
        body = req.json()
        try:
            t = await self.tournaments.create(
                user, _clean_text(body.get("name", ""), 60), body.get("kind", "roundrobin"), body.get("tc"),
                bool(body.get("rated")), _int(body.get("rounds"), 1, 1, 50), _int(body.get("concurrency"), 1, 1, 8),
                bool(body.get("openings")))
        except GameError as exc:
            raise HttpError(400, exc.message, exc.code) from None
        return Response.json(t.to_json(detail=True), 201)

    async def http_tournament_action(self, req: Request) -> Response:
        user = self._require_user(req)
        body = req.json() if req.body else {}
        try:
            t = self.tournaments.get(req.params["id"])
            action = req.params["action"]
            if action == "join":
                bot = self.db.get_user_by_name(str(body.get("bot") or user["username"]))
                if bot is None:
                    raise GameError("not_found", "такого бота нет")
                await self.tournaments.join(t, user, bot, body.get("profile"))
            elif action == "leave":
                bot = self.db.get_user_by_name(str(body.get("bot") or user["username"]))
                if bot is None:
                    raise GameError("not_found", "такого бота нет")
                await self.tournaments.leave(t, user, bot["id"], str(body.get("profile") or ""))
            elif action == "start":
                await self.tournaments.start(t, user)
            elif action == "cancel":
                await self.tournaments.cancel(t, user)
            else:
                raise HttpError(404, "нет такого действия", "not_found")
        except GameError as exc:
            raise HttpError(404 if exc.code == "not_found" else 400, exc.message, exc.code) from None
        return Response.json(t.to_json(detail=True))

    async def ws_join_tournament(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        t = self.tournaments.get(str(msg.get("tournament")))
        if msg.get("leave"):
            await self.tournaments.leave(t, user, user["id"], str(msg.get("profile") or ""))
        else:
            self.fairplay.check(user)
            await self.tournaments.join(t, user, user, msg.get("profile"))
        return {"t": "tournament", "tournament": t.to_json(detail=True)}

    # -- administration

    def is_admin(self, user) -> bool:
        """Admin powers need a sign-in on the site (a session token, from the cookie or as Bearer).
        An API token made for a bot or a script does not carry them, so a leaked one cannot open the
        admin pages, unless the server runs with --admin-api-tokens."""
        if user is None or not user["is_admin"]:
            return False
        if self.config.admin_api_tokens:
            return True
        return "token_kind" in user.keys() and user["token_kind"] == "session"

    def _require_admin(self, req: Request):
        user = self._require_user(req)
        if not user["is_admin"]:
            raise HttpError(403, "только для администратора", "forbidden")
        if not self.is_admin(user):
            raise HttpError(403, "страницы администратора открываются только после входа на сайте, "
                                 "API-токены туда не пускают", "admin_session_required")
        return user

    async def http_admin_status(self, req: Request) -> Response:
        self._require_admin(req)
        bot_games = sum(1 for g in self.games.values() if any(self.bots.get(g.id, c) for c in (WHITE, BLACK)))
        return Response.json({
            "version": __version__, "uptime": round(time.time() - self.started_at),
            "engine": self.review.name, "analysisDepth": self.review.depth,
            "engines": self.engines.stats(), "reviewQueue": len(self.analysis.waiting),
            "reviewsRunning": len(self.analysis.running) - len(self.analysis.waiting),
            "games": len(self.games), "botGames": bot_games, "connections": len(self.hub.conns),
            "online": self.hub.online_count(), "puzzles": self.db.count_puzzles(),
            "registration": self._registration_open(), "registrationLocked": not self.config.allow_registration,
            "arenaGames": self.db.get_setting("arena_games", DEFAULT_ARENA_GAMES),
            "arenaRunning": self.tournaments.running_games(), "botSeeks": len(self.bot_seeks.seeks),
            "system": system_info(self.config.db_path), "backup": self.backups.to_json(),
        })

    def _admin_bots_json(self) -> dict:
        return {"file": self.bots_file, "fileExists": os.path.exists(self.bots_file), "error": self.bots_error,
                "bots": [botconfig.spec_json(s, self.bots.active_games(s.username)) for s in self.all_bots]}

    async def http_admin_bots(self, req: Request) -> Response:
        self._require_admin(req)
        return Response.json(self._admin_bots_json())

    async def http_admin_bots_reload(self, req: Request) -> Response:
        self._require_admin(req)
        self.reload_bots()
        return Response.json(self._admin_bots_json())

    def _admin_bot(self, name: str):
        spec = next((s for s in self.all_bots if s.username.lower() == name.lower()), None)
        if spec is None:
            raise HttpError(404, "такого бота сервера нет", "not_found")
        return spec

    async def http_admin_bot_edit(self, req: Request) -> Response:
        self._require_admin(req)
        spec = self._admin_bot(req.params["name"])
        body = req.json()
        reset = bool(body.get("reset"))
        try:
            change = {} if reset else botconfig.validate_override({k: v for k, v in body.items() if k != "reset"})
        except botconfig.BotConfigError as exc:
            raise HttpError(400, str(exc), "invalid") from None
        overrides = self.db.get_setting("server_bots", {}) or {}
        current = {} if reset else overrides.get(spec.username.lower(), {})
        current.update(change)
        if current:
            overrides[spec.username.lower()] = current
        else:
            overrides.pop(spec.username.lower(), None)
        self.db.set_setting("server_bots", overrides)
        self.reload_bots()
        return Response.json(self._admin_bots_json())

    async def http_admin_bot_check(self, req: Request) -> Response:
        """Start the engine, read what it says about itself, stop it."""
        self._require_admin(req)
        spec = self._admin_bot(req.params["name"])
        try:
            engine = await UciEngine.start(spec.engine.command, spec.engine.options, timeout=10)
        except (EngineError, OSError) as exc:
            return Response.json({"ok": False, "error": str(exc)})
        try:
            return Response.json({"ok": True, "name": engine.name, "author": engine.author, "options": engine.options})
        finally:
            await engine.quit()

    async def http_admin_settings(self, req: Request) -> Response:
        self._require_admin(req)
        body = req.json()
        if "registration" in body:
            self.db.set_setting("registration", bool(body["registration"]))
        if "arenaGames" in body:
            self.db.set_setting("arena_games", _int(body["arenaGames"], DEFAULT_ARENA_GAMES, 0, 64))
        if "workers" in body:
            workers = _int(body["workers"], self.engines.workers, 1, os.cpu_count() or 64)
            self.engines.scheduler.slots = workers
            self.db.set_setting("workers", workers)
        return await self.http_admin_status(req)

    async def http_admin_user(self, req: Request) -> Response:
        admin = self._require_admin(req)
        row = self._get_user_or_404(req.params["name"])
        body = req.json()
        if row["id"] == admin["id"] and (body.get("admin") is False or body.get("disabled")):
            raise HttpError(400, "нельзя снять права или заблокировать самого себя", "invalid")
        if row["builtin"]:
            raise HttpError(400, "встроенных ботов настраивают при запуске сервера", "invalid")
        fields = {}
        if "admin" in body:
            fields["is_admin"] = int(bool(body["admin"]))
        if "disabled" in body:
            fields["disabled"] = int(bool(body["disabled"]))
            fields["disabled_reason"] = _clean_text(body.get("reason", ""), 300) or None if body["disabled"] else None
            fields["disabled_at"] = time.time() if body["disabled"] else None
        self.db.update_user(row["id"], **fields)
        for field_name, action in (("is_admin", "admin"), ("disabled", "ban")):
            if field_name in fields and fields[field_name] != row[field_name]:
                on = bool(fields[field_name])
                action = {"admin": "make_admin" if on else "remove_admin", "ban": "ban" if on else "unban"}[action]
                detail = {"reason": fields.get("disabled_reason")} if action == "ban" else None
                self.watch.audit(admin, action, row["username"], detail)
                self.watch.record(action, user_id=row["id"], username=row["username"],
                                  data={"by": admin["username"], **(detail or {})})
        if fields.get("disabled"):
            self.db.delete_user_tokens(row["id"])
            for conn in list(self.hub.users.get(row["id"], ())):
                await conn.ws.close()
        updated = self.db.get_user(row["id"])
        data = self.user_json(updated)
        data.update(admin=bool(updated["is_admin"]), disabled=bool(updated["disabled"]))
        return Response.json(data)

    async def http_admin_fairplay(self, req: Request) -> Response:
        self._require_admin(req)
        fp = self.fairplay
        return Response.json({"bans": [fp.ban_json(b) | {"user": b["username"]}
                                       for b in self.db.matchmaking_bans(active=True)],
                              "flags": [fp.flag_json(f) for f in self.db.flags(limit=100)]})

    async def http_admin_mm_ban(self, req: Request) -> Response:
        admin = self._require_admin(req)
        row = self._get_user_or_404(req.params["name"])
        if row["is_bot"]:
            raise HttpError(400, "ботов не ограничивают в поиске соперника", "invalid")
        body = req.json()
        hours = _int(body.get("hours"), 24, 1, int(BAN_MAX // 3600))
        reason = _clean_text(body.get("reason", ""), 300) or "admin"
        ban = await self.fairplay.ban(row["id"], reason, hours * 3600, by_admin=admin["username"])
        self.watch.audit(admin, "matchmaking_ban", row["username"], {"hours": hours, "reason": reason})
        return Response.json({"ban": self.fairplay.ban_json(ban)})

    async def http_admin_mm_lift(self, req: Request) -> Response:
        admin = self._require_admin(req)
        row = self._get_user_or_404(req.params["name"])
        n = await self.fairplay.lift(row["id"], admin["username"])
        if n:
            self.watch.audit(admin, "matchmaking_unban", row["username"])
            self.watch.record("matchmaking_unban", user_id=row["id"], username=row["username"],
                              data={"by": admin["username"]})
        return Response.json({"lifted": n})

    async def http_admin_void_game(self, req: Request) -> Response:
        admin = self._require_admin(req)
        game_id = req.params["id"]
        if game_id in self.games:
            raise HttpError(409, "партия ещё идёт", "game_in_progress")
        if self.db.get_game(game_id) is None:
            raise HttpError(404, "партия не найдена", "not_found")
        done = await self.fairplay.void_game(game_id, "admin")
        if done:
            self.watch.audit(admin, "void_game", game_id)
        return Response.json({"voided": done})

    # ------------------------------------------------------------------ WebSocket

    async def ws_handler(self, req: Request, ws: WebSocket) -> None:
        user, via = self.request_user(req)
        if via == "cookie" and not self._same_origin(req):
            user = None  # cross-site WebSocket hijacking protection
        ip, device = self.client_ip(req), self.device_of(req)
        if self._too_many_sockets(ip, device):
            await ws.close(1008, "too many connections")
            return
        conn = Conn(ws, ip, user, req.header("user-agent")[:300], device)
        self.hub.add(conn)
        if user is not None:
            self.watch.connected(user, conn.ip, conn.ua, conn.device)
        await self._welcome(conn)
        pinger = asyncio.create_task(self._pinger(ws))
        try:
            while True:
                raw = await ws.recv()
                if raw is None:
                    break
                await self._dispatch(conn, raw)
        finally:
            pinger.cancel()
            await self._stop_conn_analysis(conn)
            uid = conn.user_id
            self.hub.remove(conn)
            if uid is not None:
                self.db.update_user(uid, last_seen=time.time())
            if uid is not None and not self.hub.is_online(uid):
                if self.seeks.remove_user(uid):
                    self._lobby_dirty = True
                self.bot_seeks.remove_user(uid)
                self._lobby_dirty = True

    def _too_many_sockets(self, ip: str, device: str | None = None) -> bool:
        """A cap per device and per real address. Loopback is exempt: behind a tunnel or proxy that does
        not pass the visitor's address every visitor looks like 127.0.0.1, and a cap there would lock
        everybody out."""
        if device is not None and sum(1 for c in self.hub.conns if getattr(c, "device", None) == device) \
                >= MAX_SOCKETS_PER_IP:
            return True
        if is_local(ip):
            return False
        return sum(1 for c in self.hub.conns if c.ip == ip) >= MAX_SOCKETS_PER_IP

    async def _pinger(self, ws: WebSocket) -> None:
        try:
            while not ws.closed:
                await asyncio.sleep(25)
                await ws.ping()
        except (OSError, ConnectionError, asyncio.CancelledError):
            pass
        except Exception:  # noqa: BLE001
            pass

    async def _welcome(self, conn: Conn) -> None:
        user = conn.user
        await conn.send({"t": "welcome", "protocol": PROTOCOL_VERSION, "server": f"chesslab/{__version__}",
                         "user": self.user_json(user, ratings=True, me=True) if user else None,
                         "engine": self.review.name, "client": web_version(),
                         "announcements": self.announcements.pending(user)})
        if user is None:
            return
        self._lobby_dirty = True
        uid = user["id"]
        self.push.seen(uid)
        incoming = [c.to_json() for c in self.challenges.values() if c.dest_id == uid]
        outgoing = [c.to_json() for c in self.challenges.values() if c.challenger_id == uid]
        await conn.send({"t": "challenges", "in": incoming, "out": outgoing})
        ongoing = []
        for game in self.games.values():
            if game.color_of(uid) is not None:
                self.hub.join(conn, f"game:{game.id}")
                ongoing.append(game.to_json())
        await conn.send({"t": "ongoing", "games": ongoing})

    async def _dispatch(self, conn: Conn, raw) -> None:
        ref = None
        try:
            # Flood guard first, then a stricter budget for everything except moves: moves are
            # naturally paced by turn order and fast bots playing several games need many of them.
            if not conn.allow_message("all", limit=1000):
                raise GameError("rate_limited", "слишком много сообщений")
            try:
                msg = json.loads(raw)
            except ValueError:
                raise GameError("bad_json", "invalid JSON") from None
            if not isinstance(msg, dict):
                raise GameError("bad_request", "message must be a JSON object")
            ref = msg.get("id")
            if msg.get("t") != "move" and not conn.allow_message("msg", limit=60):
                raise GameError("rate_limited", "слишком много сообщений")
            handler = self._handlers.get(msg.get("t"))
            if handler is None:
                raise GameError("unknown_type", f"unknown message type {msg.get('t')!r}")
            conn.last_active = time.time()
            reply = await handler(conn, msg)
            if reply is None and ref is not None:
                reply = {"t": "ack"}   # every request that carries an id gets an answer
            if reply is not None:
                if ref is not None:
                    reply["re"] = ref
                await conn.send(reply)
        except GameError as exc:
            error = {"t": "error", "code": exc.code, "message": exc.message}
            if ref is not None:
                error["re"] = ref
            await conn.send(error)
        except Exception:  # noqa: BLE001
            log.exception("error handling ws message")
            await conn.send({"t": "error", "code": "internal", "message": "internal error", "re": ref})

    @staticmethod
    def _need_user(conn: Conn):
        if conn.user is None:
            raise GameError("unauthorized", "требуется вход")
        return conn.user

    async def ws_hello(self, conn: Conn, msg: dict):
        token = msg.get("token")
        if token:
            user = self._user_from_token(str(token), conn.ip, conn.ua)
            if user is None:
                raise GameError("bad_token", "неверный токен")
            self.hub.set_user(conn, user)
            self.watch.connected(user, conn.ip, conn.ua, conn.device)
        await self._welcome(conn)
        return None

    async def ws_ping(self, conn: Conn, msg: dict):
        return {"t": "pong"}

    def _lobby_snapshot(self) -> dict:
        return {"t": "lobby", "seeks": self.seeks.to_json(), "online": self.hub.online_count(),
                "people": self.hub.people_online(),
                "games": len(self.games), "live": self._live_list()[:12]}

    async def ws_subscribe(self, conn: Conn, msg: dict):
        room = str(msg.get("room"))
        if room == "lobby":
            self.hub.join(conn, "lobby")
            return self._lobby_snapshot()
        if room == "arena":
            self.hub.join(conn, "arena")
            return {"t": "arena", "seeks": self.bot_seeks.to_json(),
                    "tournaments": [t.to_json() for t in self.tournaments.tournaments.values()]}
        if room.startswith("tournament:"):
            t = self.tournaments.get(room[11:])
            self.hub.join(conn, room)
            return {"t": "tournament", "tournament": t.to_json(detail=True)}
        raise GameError("bad_room", "комнаты: lobby, arena, tournament:ID")

    async def ws_unsubscribe(self, conn: Conn, msg: dict):
        self.hub.leave(conn, str(msg.get("room")))
        return None

    # -- seeks

    async def ws_seek(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        if user["is_bot"]:
            return await self._bot_seek(user, msg)
        self.fairplay.check(user)
        tc = TimeControl.parse(msg.get("tc"))
        rated = bool(msg.get("rated")) and tc is not None
        color = msg.get("color", "random")
        if color not in ("random", "white", "black") or (rated and color != "random"):
            color = "random"
        perf = tc.perf if tc else "correspondence"
        r = self.db.get_rating(user["id"], perf)
        rating_range = None
        rr = msg.get("ratingRange")
        if isinstance(rr, list) and len(rr) == 2:
            rating_range = (_int(rr[0], 0, 0, 4000), _int(rr[1], 4000, 0, 4000))
        seek = self.seeks.add(Seek(user["id"], user["username"], round(r["rating"]), r["rd"] > PROVISIONAL_RD,
                                   tc, rated, color, rating_range))
        self._lobby_dirty = True
        await self._pair_seeks()
        return {"t": "seekAdded", "seek": seek.to_json()}

    async def _bot_seek(self, user, msg: dict):
        """The arena: a bot asks for a game against another bot. Bots opt in themselves."""
        if user["builtin"]:
            raise GameError("bot_forbidden", "боты сервера играют в арене только в турнирах")
        tc = TimeControl.parse(msg.get("tc"))
        rated = bool(msg.get("rated")) and tc is not None
        profile = self._profile_for(user, msg.get("profile"))
        perf = tc.perf if tc else "correspondence"
        r = self._rating(user["id"], perf, profile)
        seek = self.bot_seeks.add(Seek(user["id"], user["username"], round(r["rating"]), r["rd"] > PROVISIONAL_RD,
                                       tc, rated, "random", None, profile))
        await self._pair_bot_seeks()
        await self.hub.to_room("arena", {"t": "arena", "seeks": self.bot_seeks.to_json()})
        return {"t": "seekAdded", "seek": seek.to_json(), "pool": "bots"}

    async def _pair_bot_seeks(self) -> None:
        for a, b in self.bot_seeks.find_pairs():
            ua, ub = self.db.get_user(a.user_id), self.db.get_user(b.user_id)
            a_white = assign_colors(a.color, b.color)
            white, black = (ua, ub) if a_white else (ub, ua)
            profiles = (a.profile, b.profile) if a_white else (b.profile, a.profile)
            try:
                await self.create_game(white, black, a.tc, a.rated, profiles=profiles, extra={"arena": True})
            except GameError as exc:
                log.warning("arena pairing failed: %s", exc.message)

    async def ws_cancel_seek(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        seek_id = msg.get("seek")
        pool = self.bot_seeks if user["is_bot"] else self.seeks
        if seek_id:
            seek = pool.get(seek_id)
            if seek is not None and seek.user_id == user["id"]:
                pool.remove(seek_id)
        else:
            pool.remove_user(user["id"])
        self._lobby_dirty = True
        return {"t": "seekCanceled"}

    async def ws_accept_seek(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        if user["is_bot"]:
            raise GameError("bot_forbidden", "боты не могут принимать заявки из лобби")
        seek = self.seeks.get(str(msg.get("seek")))
        if seek is None:
            raise GameError("not_found", "заявка уже снята")
        if seek.user_id == user["id"]:
            raise GameError("bad_request", "нельзя принять свою заявку")
        self.fairplay.check(user)
        if self.fairplay.active_ban(seek.user_id) is not None:
            self.seeks.remove(seek.id)
            self._lobby_dirty = True
            raise GameError("not_found", "заявка уже снята")
        if seek.rating_range is not None:
            perf_rating = self.db.get_rating(user["id"], seek.perf)["rating"]
            if not seek.rating_range[0] <= perf_rating <= seek.rating_range[1]:
                raise GameError("rating_range", "ваш рейтинг вне диапазона заявки")
        self.seeks.remove(seek.id)
        owner = self.db.get_user(seek.user_id)
        owner_white = assign_colors(seek.color, "random")
        white, black = (owner, user) if owner_white else (user, owner)
        await self.create_game(white, black, seek.tc, seek.rated)
        return None

    async def _pair_seeks(self) -> None:
        for a, b in self.seeks.find_pairs():
            self._lobby_dirty = True
            ua, ub = self.db.get_user(a.user_id), self.db.get_user(b.user_id)
            white, black = (ua, ub) if assign_colors(a.color, b.color) else (ub, ua)
            try:
                await self.create_game(white, black, a.tc, a.rated)
            except GameError as exc:
                log.warning("pairing failed: %s", exc.message)

    async def _matchmaking_loop(self) -> None:
        tick = 0
        while True:
            await asyncio.sleep(1.0)
            tick += 1
            await self._pair_seeks()
            await self._pair_bot_seeks()
            if tick % 2 == 0:
                try:
                    await self.tournaments.tick()
                except Exception:  # noqa: BLE001 - keep matchmaking alive
                    log.exception("tournament tick failed")
            if self._lobby_dirty:
                self._lobby_dirty = False
                await self.hub.to_room("lobby", self._lobby_snapshot())

    async def _housekeeping_loop(self) -> None:
        while True:
            await asyncio.sleep(30)
            for ch in [c for c in self.challenges.values() if c.expired]:
                self.challenges.pop(ch.id, None)
                await self.hub.to_user(ch.challenger_id, {"t": "challengeCanceled", "id": ch.id, "reason": "expired"})
                await self.hub.to_user(ch.dest_id, {"t": "challengeCanceled", "id": ch.id, "reason": "expired"})
            now = time.time()
            self._login_attempts.prune()
            self._registrations.prune()
            self._avatar_uploads.prune()
            for name in [n for n, q in self._login_failures.items() if not q or now - q[-1] > LOGIN_FAILURE_WINDOW]:
                del self._login_failures[name]
            for user_id in [u for u, q in self._chat_times.items() if not q or now - q[-1] > 60]:
                del self._chat_times[user_id]
            await self.engines.reap()
            self.fairplay.pump_reviews()
            self.backups.tick()
            if self._bots_file_mtime() != self._bots_mtime:
                log.info("bots file changed, reloading")
                self.reload_bots()

    # -- challenges

    async def ws_challenge(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        ch = await self.create_challenge(user, str(msg.get("to", "")), msg.get("tc"), bool(msg.get("rated")),
                                         msg.get("color", "random"), msg.get("fen"), profile=msg.get("profile"),
                                         as_profile=msg.get("asProfile"), assists=msg.get("assists", True))
        return {"t": "challengeSent", "challenge": ch.to_json()}

    async def create_challenge(self, user, dest_name: str, tc_value, rated: bool, color: str,
                               fen: str | None = None, rematch_of: str | None = None, profile=None,
                               as_profile=None, assists=True) -> Challenge:
        dest = self.db.get_user_by_name(dest_name)
        if dest is None or dest["disabled"]:
            raise GameError("not_found", "такого пользователя нет")
        if dest["id"] == user["id"]:
            raise GameError("bad_request", "нельзя вызвать самого себя")
        if sum(1 for c in self.challenges.values() if c.challenger_id == user["id"]) >= MAX_CHALLENGES_PER_USER:
            raise GameError("too_many_challenges", "слишком много открытых вызовов, дождитесь ответа или отмените их")
        dest_profile = self._profile_for(dest, profile)
        my_profile = self._profile_for(user, as_profile)
        tc = TimeControl.parse(tc_value)
        if color not in ("random", "white", "black"):
            color = "random"
        if fen:
            try:
                fen = Board(fen).fen()
            except InvalidFenError as exc:
                raise GameError("bad_fen", str(exc)) from None
            if fen == STARTING_FEN:
                fen = None
        rated = rated and tc is not None and fen is None
        if rated and not dest["is_bot"]:
            self.fairplay.check(user)
            if self.fairplay.active_ban(dest["id"]) is not None:
                raise GameError("opponent_matchmaking_banned", "этот игрок сейчас не может играть на рейтинг")
        if dest["builtin"] and tc is not None and tc.correspondence:
            # A server bot would hold one of its few game slots for days.
            raise GameError("bot_no_correspondence", "боты сервера не играют заочно")
        if dest["builtin"] and not self.bots.can_accept(dest["username"]):
            raise GameError("bot_busy", "бот сейчас занят, попробуйте позже")
        perf = tc.perf if tc else "correspondence"
        # Hints and takebacks: only casual games between a person and a bot.
        assists = bool(assists) and not rated and bool(dest["is_bot"]) != bool(user["is_bot"])
        ch = Challenge(user["id"], user["username"], round(self._rating(user["id"], perf, my_profile)["rating"]),
                       dest["id"], dest["username"], tc, rated, color, fen, rematch_of,
                       dest_profile=dest_profile, challenger_profile=my_profile, assists=assists)
        self.challenges[ch.id] = ch
        await self.hub.to_user(dest["id"], {"t": "challenge", "challenge": ch.to_json()})
        self.push.challenge(ch)
        if dest["builtin"]:
            self._spawn(self._bot_accept(ch.id))
        return ch

    async def _bot_accept(self, challenge_id: str) -> None:
        await asyncio.sleep(0.2)
        ch = self.challenges.get(challenge_id)
        if ch is not None:
            await self.accept_challenge(ch.dest_id, challenge_id)

    async def accept_challenge(self, user_id: int, challenge_id: str) -> LiveGame:
        ch = self.challenges.get(challenge_id)
        if ch is None or ch.dest_id != user_id:
            raise GameError("not_found", "вызов не найден")
        challenger, dest = self.db.get_user(ch.challenger_id), self.db.get_user(ch.dest_id)
        if ch.rated and not challenger["is_bot"] and not dest["is_bot"]:
            self.fairplay.check(dest)
            if self.fairplay.active_ban(challenger["id"]) is not None:
                del self.challenges[challenge_id]
                raise GameError("opponent_matchmaking_banned", "этот игрок сейчас не может играть на рейтинг")
        del self.challenges[challenge_id]
        challenger_white = assign_colors(ch.color, "random")
        if challenger_white:
            white, black, profiles = challenger, dest, (ch.challenger_profile, ch.dest_profile)
        else:
            white, black, profiles = dest, challenger, (ch.dest_profile, ch.challenger_profile)
        extra = {"assists": True} if ch.assists else None
        return await self.create_game(white, black, ch.tc, ch.rated, ch.fen, challenge=ch, profiles=profiles,
                                      extra=extra)

    async def ws_accept_challenge(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        await self.accept_challenge(user["id"], str(msg.get("challenge")))
        return None

    async def ws_decline_challenge(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        ch = self.challenges.get(str(msg.get("challenge")))
        if ch is None or ch.dest_id != user["id"]:
            raise GameError("not_found", "вызов не найден")
        del self.challenges[ch.id]
        reason = _clean_text(msg.get("reason", ""), 100) or "declined"
        await self.hub.to_user(ch.challenger_id, {"t": "challengeDeclined", "id": ch.id, "by": user["username"],
                                                  "reason": reason})
        return {"t": "challengeDeclined", "id": ch.id, "by": user["username"], "reason": reason}

    async def ws_cancel_challenge(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        ch = self.challenges.get(str(msg.get("challenge")))
        if ch is None or ch.challenger_id != user["id"]:
            raise GameError("not_found", "вызов не найден")
        del self.challenges[ch.id]
        await self.hub.to_user(ch.dest_id, {"t": "challengeCanceled", "id": ch.id, "reason": "canceled"})
        return {"t": "challengeCanceled", "id": ch.id, "reason": "canceled"}

    # -- games

    def _new_game_id(self) -> str:
        while True:
            game_id = auth.new_id(8)
            if game_id not in self.games and not self.db.game_exists(game_id):
                return game_id

    async def create_game(self, white_row, black_row, tc: TimeControl | None, rated: bool,
                          fen: str | None = None, challenge: Challenge | None = None, profiles=(None, None),
                          extra: dict | None = None) -> LiveGame:
        perf = tc.perf if tc else "correspondence"
        rated = rated and tc is not None and fen is None
        game = LiveGame(self._new_game_id(), self._player(white_row, perf, profiles[0]),
                        self._player(black_row, perf, profiles[1]), tc, rated, fen or STARTING_FEN, extra=extra)
        self.db.insert_game(game.db_row())
        self.games[game.id] = game
        room = f"game:{game.id}"
        for player in game.players:
            if self.seeks.remove_user(player.id):
                self._lobby_dirty = True
            self.hub.join_user(player.id, room)
        for color in (WHITE, BLACK):
            self.bots.attach(game, color)
        data = game.to_json()
        event = {"t": "gameStart", "game": data}
        if challenge is not None:
            event["challenge"] = challenge.id
        await self.hub.to_room(room, event)
        self.push.game_event(game, "start")
        self._lobby_dirty = True
        self._schedule(game)
        self._kick_bot(game)
        return game

    def _game_and_color(self, conn: Conn, msg: dict) -> tuple[LiveGame, int]:
        user = self._need_user(conn)
        game = self.games.get(str(msg.get("game")))
        if game is None:
            raise GameError("not_found", "партия не найдена или уже закончилась")
        color = game.color_of(user["id"])
        if color is None:
            raise GameError("not_player", "вы не участник этой партии")
        return game, color

    async def ws_move(self, conn: Conn, msg: dict):
        game, color = self._game_and_color(conn, msg)
        await self.play_move(game, color, str(msg.get("move", "")))
        return None

    async def play_move(self, game: LiveGame, color: int, text: str) -> None:
        status, outcome = game.make_move(color, text)
        if status == "flag":
            await self._time_up(game)
            return
        self._persist(game)
        await self.hub.to_room(f"game:{game.id}", {
            "t": "gameMove", "game": game.id, "ply": game.ply, "uci": game.moves[-1], "san": game.sans[-1],
            "fen": game.board.fen(), "turn": color_name(game.turn), "check": game.board.is_check(),
            "clock": game.clock_json(), "deadline": game.deadline_ms(),
            "legal": game.legal_moves() if outcome is None else [],
            "drawOffer": color_name(game.draw_offer)})
        if outcome is not None:
            await self.end_game(game, OUTCOME_STATUS[outcome.termination], outcome.winner)
        else:
            self.push.game_event(game, "move")
            self._schedule(game)
            self._kick_bot(game)

    def _persist(self, game: LiveGame) -> None:
        self.db.update_game(game.id, moves=" ".join(game.moves), clock_log=" ".join(map(str, game.clock_log)),
                            clock_white=game.clock[WHITE] if game.clock else None,
                            clock_black=game.clock[BLACK] if game.clock else None, deadline=game.move_deadline)

    async def ws_resign(self, conn: Conn, msg: dict):
        game, color = self._game_and_color(conn, msg)
        await self.resign(game, color)
        return None

    async def resign(self, game: LiveGame, color: int) -> None:
        if game.ply < 2:
            await self.end_game(game, "aborted", None)
        else:
            await self.end_game(game, "resign", color ^ 1)

    async def ws_abort(self, conn: Conn, msg: dict):
        game, color = self._game_and_color(conn, msg)
        if game.ply >= 2:
            raise GameError("too_late", "прервать можно только до второго хода, теперь можно сдаться")
        await self.end_game(game, "aborted", None)
        return None

    async def ws_draw(self, conn: Conn, msg: dict):
        game, color = self._game_and_color(conn, msg)
        offer = msg.get("offer", True)
        room = f"game:{game.id}"
        if offer:
            if game.ply < 2:
                raise GameError("too_early", "ничью можно предложить после первых ходов")
            if game.draw_offer == color ^ 1:
                await self.end_game(game, "draw", None)
            elif game.draw_offer is None:
                game.draw_offer = color
                await self.hub.to_room(room, {"t": "drawOffer", "game": game.id, "by": color_name(color)})
                if self.bots.get(game.id, color ^ 1) is not None:
                    self._spawn(self._bot_answer_draw(game, color ^ 1))
        elif game.draw_offer == color ^ 1:
            game.draw_offer = None
            await self.hub.to_room(room, {"t": "drawDeclined", "game": game.id, "by": color_name(color)})
        return None

    async def _bot_answer_draw(self, game: LiveGame, bot_color: int) -> None:
        """Built-in bots accept a draw when their engine thinks the position is dead equal."""
        await asyncio.sleep(0.5)
        if game.finished or game.draw_offer != bot_color ^ 1:
            return
        accept = False
        if game.ply >= 40:
            try:
                entry = await evaluate_position(self.engines, self.review, game.board.copy(), ASSIST,
                                                f"ничья? {game.id}", depth=10, movetime=300)
                accept = entry.get("mate") is None and abs(entry.get("cp", 0)) <= 30
            except EngineError:
                pass
        if game.finished or game.draw_offer != bot_color ^ 1:
            return
        if accept:
            await self.end_game(game, "draw", None)
        else:
            game.draw_offer = None
            await self.hub.to_room(f"game:{game.id}", {"t": "drawDeclined", "game": game.id,
                                                       "by": color_name(bot_color)})

    # -- takebacks and assists

    async def ws_takeback(self, conn: Conn, msg: dict):
        """Ask for a takeback (or answer the opponent's request with accept: true/false).

        Against a server-side bot in an assisted game it happens at once; otherwise the
        opponent has to agree, like a draw offer. Never in rated games.
        """
        game, color = self._game_and_color(conn, msg)
        if game.rated:
            raise GameError("takeback_rated", "в рейтинговых партиях ходы не отменяются")
        room = f"game:{game.id}"
        opponent = color ^ 1
        if msg.get("accept") is False:
            if game.takeback_offer == opponent:
                game.takeback_offer = None
                await self.hub.to_room(room, {"t": "takebackDeclined", "game": game.id, "by": color_name(color)})
            return None
        if game.takeback_offer == opponent:
            # Accept: go back to the position where the requester was to move.
            await self._do_takeback(game, opponent)
            return None
        if game.assists and self.bots.get(game.id, opponent) is not None:
            await self._do_takeback(game, color)
            return None
        if msg.get("accept") is True:
            raise GameError("no_offer", "соперник не просил отменить ход")
        mine = [i for i in range(game.ply) if self._mover_at(game, i) == color]
        if not mine:
            raise GameError("bad_request", "вы ещё не сделали ни одного хода")
        if game.takeback_offer is None:
            game.takeback_offer = color
            await self.hub.to_room(room, {"t": "takebackOffer", "game": game.id, "by": color_name(color)})
        return None

    @staticmethod
    def _mover_at(game: LiveGame, ply: int) -> int:
        """Color that made move number `ply` (0-based)."""
        first = WHITE if game.initial_fen.split()[1] == "w" else BLACK
        return first ^ (ply & 1)

    async def _do_takeback(self, game: LiveGame, color: int) -> None:
        """Undo moves until it is `color`'s turn again, before their last move."""
        mine = [i for i in range(game.ply) if self._mover_at(game, i) == color]
        if not mine:
            raise GameError("bad_request", "отменять нечего")
        plies = game.ply - mine[-1]
        self.bots.cancel_thinking(game.id)
        game.undo(plies)
        self._persist(game)
        await self.hub.to_room(f"game:{game.id}", {"t": "takeback", "game": game.id, "plies": plies,
                                                   "state": game.to_json()})
        self._schedule(game)
        self._kick_bot(game)

    async def _cached_eval(self, game: LiveGame, board: Board, label: str) -> dict:
        fen = board.fen()
        entry = game.eval_cache.get(fen)
        if entry is None:
            entry = await evaluate_position(self.engines, self.review, board, ASSIST, label, depth=12, movetime=800)
            if len(game.eval_cache) > 200:
                game.eval_cache.clear()
            game.eval_cache[fen] = entry
        return entry

    async def ws_assist(self, conn: Conn, msg: dict):
        """Assists in casual games against bots: hint, threat, eval, review (of your last move)."""
        game, color = self._game_and_color(conn, msg)
        user = conn.user
        if not game.assists or user["is_bot"]:
            raise GameError("no_assists", "подсказки доступны только в товарищеских партиях с ботами")
        kind = msg.get("kind")
        label = f"подсказка {game.id}"
        reply = {"t": "assist", "game": game.id, "kind": kind, "ply": game.ply}
        try:
            if kind == "hint":
                if game.turn != color:
                    raise GameError("not_your_turn", "подсказка доступна в ваш ход")
                entry = await self._cached_eval(game, game.board.copy(), label)
                reply.update(move=entry.get("best"), san=entry.get("bestSan"), score=self._score_only(entry))
            elif kind == "threat":
                board = game.board.copy()
                if board.is_check():
                    raise GameError("in_check", "сейчас шах: угроза уже на доске")
                if board.turn != color:
                    raise GameError("not_your_turn", "угрозу соперника можно посмотреть в ваш ход")
                board.push_null()
                threat_board = Board(board.fen())
                entry = await self._cached_eval(game, threat_board, label)
                now = await self._cached_eval(game, game.board.copy(), label)
                gain = expected(now, color) - expected(entry, color)   # how much worse if we pass
                reply.update(move=entry.get("best"), san=entry.get("bestSan"), score=self._score_only(entry),
                             serious=gain >= 0.08)
            elif kind == "eval":
                entry = await self._cached_eval(game, game.board.copy(), label)
                reply.update(score=self._score_only(entry), best=entry.get("best"), bestSan=entry.get("bestSan"))
            elif kind == "review":
                plies = [i for i in range(game.ply) if self._mover_at(game, i) == color]
                if not plies:
                    raise GameError("bad_request", "вы ещё не сделали ни одного хода")
                ply = plies[-1]
                before_board = Board(game.fens[ply])
                after_board = Board(game.fens[ply + 1])
                before = await self._cached_eval(game, before_board, label)
                after = await self._cached_eval(game, after_board, label)
                in_book = ply < BOOK_MAX_PLY and all(is_book(fen) for fen in game.fens[1:ply + 2])
                info = classify(before_board, game.moves[ply], before, after, in_book=in_book)
                reply.update(ply=ply, move=game.moves[ply], san=game.sans[ply], best=before.get("best"),
                             bestSan=before.get("bestSan"), score=self._score_only(after), **info)
            else:
                raise GameError("bad_request", "kind: hint, threat, eval или review")
        except EngineError as exc:
            raise GameError("engine_error", f"движок недоступен: {exc}") from None
        return reply

    @staticmethod
    def _score_only(entry: dict) -> dict:
        return {k: entry[k] for k in ("cp", "mate", "winner") if k in entry}

    async def ws_bot_profiles(self, conn: Conn, msg: dict):
        """A bot hosted elsewhere declares the levels/versions it can play."""
        user = self._need_user(conn)
        if not user["is_bot"] or user["builtin"]:
            raise GameError("bot_only", "профили бывают только у бот-аккаунтов")
        try:
            profiles = validate_profiles(msg.get("profiles"))
        except ValueError as exc:
            raise GameError("bad_profiles", str(exc)) from None
        self.db.set_bot_profiles(user["id"], profiles)
        return {"t": "botProfiles", "profiles": profiles}

    async def ws_rematch(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        game_id = str(msg.get("game"))
        if game_id in self.games:
            raise GameError("game_in_progress", "партия ещё идёт")
        row = self.db.get_game(game_id)
        if row is None or row["source"] != "live" or user["id"] not in (row["white_id"], row["black_id"]):
            raise GameError("not_found", "партия не найдена")
        my_color = "white" if row["white_id"] == user["id"] else "black"
        opponent_id = row["black_id"] if my_color == "white" else row["white_id"]
        for ch in list(self.challenges.values()):
            if ch.rematch_of == game_id and ch.dest_id == user["id"]:
                await self.accept_challenge(user["id"], ch.id)
                return None
        opponent = self.db.get_user(opponent_id)
        tc = tc.to_json() if (tc := tc_from_row(row)) else None
        fen = row["initial_fen"] if row["initial_fen"] != STARTING_FEN else None
        their = row_profile(row, "black" if my_color == "white" else "white")
        mine = row_profile(row, my_color)
        ch = await self.create_challenge(user, opponent["username"], tc, bool(row["rated"]),
                                         "black" if my_color == "white" else "white", fen, rematch_of=game_id,
                                         profile=their["id"] if their else None,
                                         as_profile=mine["id"] if mine else None,
                                         assists=bool(row_extra(row).get("assists")))
        return {"t": "challengeSent", "challenge": ch.to_json()}

    async def ws_watch(self, conn: Conn, msg: dict):
        game_id = str(msg.get("game"))
        data = self._game_json_or_error(game_id)
        self.hub.join(conn, f"game:{game_id}")
        return {"t": "gameFull", "game": data}

    def _game_json_or_error(self, game_id: str) -> dict:
        try:
            return self._game_json(game_id)
        except HttpError:
            raise GameError("not_found", "партия не найдена") from None

    async def ws_unwatch(self, conn: Conn, msg: dict):
        game_id = str(msg.get("game"))
        game = self.games.get(game_id)
        if game is not None and game.color_of(conn.user_id) is not None:
            return None  # players keep receiving their game's events
        self.hub.leave(conn, f"game:{game_id}")
        return None

    def _schedule(self, game: LiveGame) -> None:
        old = self.timers.pop(game.id, None)
        if old is not None:
            old.cancel()
        deadline = game.deadline()
        if deadline is None:
            return
        loop = asyncio.get_running_loop()
        # Correspondence deadlines are days away: wake up now and then anyway, so a change of the
        # wall clock (the Pi has no clock battery and sets its time over the network) is noticed.
        delay = min(max(0.0, deadline - time.monotonic()) + 0.02, TIMER_RECHECK)
        self.timers[game.id] = loop.call_later(delay, lambda: self._spawn(self._on_timer(game.id)))

    async def _on_timer(self, game_id: str) -> None:
        game = self.games.get(game_id)
        if game is None or game.finished:
            return
        deadline = game.deadline()
        if deadline is None:
            return
        if time.monotonic() < deadline:
            self._schedule(game)
            return
        await self._time_up(game)

    async def _time_up(self, game: LiveGame) -> None:
        """The side to move ran out of time: abort before both first moves, otherwise a loss on time."""
        if game.ply < 2:
            await self.end_game(game, "aborted", None)
        else:
            await self._flag(game)

    async def _flag(self, game: LiveGame) -> None:
        loser = game.turn
        winner = loser ^ 1
        if not game.board.has_mating_material(winner):
            winner = None
        if game.clock is not None:
            game.clock[loser] = 0
        await self.end_game(game, "timeout", winner)

    def _kick_bot(self, game: LiveGame) -> None:
        if game.finished:
            return
        color = game.turn
        bot_game = self.bots.get(game.id, color)
        if bot_game is None or (bot_game.task is not None and not bot_game.task.done()):
            return

        async def submit(move: str | None) -> None:
            if game.finished:
                return
            if move is None:
                await self.resign(game, color)
                return
            try:
                await self.play_move(game, color, move)
            except GameError as exc:
                log.warning("bot %s played a bad move %s: %s", game.players[color].name, move, exc.message)
                await self.resign(game, color)

        bot_game.task = self._spawn(self.bots.play_turn(game, color, submit))

    async def end_game(self, game: LiveGame, status: str, winner: int | None) -> None:
        if game.finished:
            return
        timer = self.timers.pop(game.id, None)
        if timer is not None:
            timer.cancel()
        game.finish(status, winner)
        ratings = None
        if game.rated and status != "aborted" and game.ply >= 2:
            ratings = self._rate(game)
        self._persist(game)
        self.db.update_game(game.id, status=game.status, result=game.result, ended_at=game.ended_at,
                            white_diff=game.rating_diff[0] if game.rating_diff else None,
                            black_diff=game.rating_diff[1] if game.rating_diff else None)
        self.games.pop(game.id, None)
        voided = False
        if ratings is not None:
            try:
                await self.fairplay.on_game_end(game.id)
                voided = bool(row_extra(self.db.get_game(game.id)).get("voided"))
            except Exception:
                log.exception("fair play check failed for game %s", game.id)
        await self.hub.to_room(f"game:{game.id}", {
            "t": "gameEnd", "game": game.id, "status": game.status, "result": game.result,
            "winner": color_name(game.winner), "clock": game.clock_json(),
            "ratingDiff": {"white": game.rating_diff[0], "black": game.rating_diff[1]}
            if game.rating_diff and not voided else None,
            "ratings": None if voided else ratings, "voided": voided})
        self.push.game_event(game, "end")
        self._lobby_dirty = True
        await self.bots.detach_game(game.id)
        if game.extra.get("tournament"):
            await self.tournaments.on_game_end(game)

    def _stored_profile(self, player: Player) -> dict | None:
        if not player.profile or player.id is None:
            return None
        row = self.db.get_bot_profile(player.id, player.profile["id"])
        return {"id": player.profile["id"], "name": player.profile["name"],
                "ratingHint": row["rating_hint"] if row else None}

    def _rate(self, game: LiveGame) -> dict:
        now = time.time()
        current = []
        for player in game.players:
            r = self._rating(player.id, game.perf, self._stored_profile(player))
            idle_days = (now - r["updated_at"]) / 86400 if r["updated_at"] else 0
            current.append((r, Glicko(r["rating"], r["rd"], r["vol"]).decayed(idle_days)))
        score_white = 1.0 if game.winner == WHITE else 0.0 if game.winner == BLACK else 0.5
        new_white, new_black = rate_game(current[0][1], current[1][1], score_white)
        with self.db.transaction():
            self.db.save_rating(game.white.id, game.perf, new_white, score_white, game.white.profile_id)
            self.db.save_rating(game.black.id, game.perf, new_black, 1.0 - score_white, game.black.profile_id)
        game.rating_diff = (round(new_white.rating) - round(current[0][0]["rating"]),
                            round(new_black.rating) - round(current[1][0]["rating"]))
        game.new_ratings = (round(new_white.rating), round(new_black.rating))
        return {"white": game.new_ratings[0], "black": game.new_ratings[1]}

    # -- chat

    def _chat_room(self, conn: Conn, room: str):
        """Resolve a client room name to (storage key, recipients-callback)."""
        if room == "lobby":
            return "lobby", None
        if room.startswith("game:"):
            game_id = room[5:]
            if game_id not in self.games and not self.db.game_exists(game_id):
                raise GameError("not_found", "партия не найдена")
            return room, None
        if room.startswith("dm:"):
            user = self._need_user(conn)
            other = self.db.get_user_by_name(room[3:])
            if other is None or other["id"] == user["id"]:
                raise GameError("not_found", "собеседник не найден")
            a, b = sorted((user["id"], other["id"]))
            return f"dm:{a}:{b}", other
        raise GameError("bad_room", "неизвестная комната")

    async def ws_chat(self, conn: Conn, msg: dict):
        user = self._need_user(conn)
        text = _clean_text(msg.get("text"), 400)
        if not text:
            raise GameError("empty", "пустое сообщение")
        times = self._chat_times[user["id"]]
        now = time.time()
        while times and now - times[0] > 10:
            times.popleft()
        if len(times) >= 6:
            raise GameError("rate_limited", "не так быстро")
        times.append(now)
        room = str(msg.get("room", ""))
        key, other = self._chat_room(conn, room)
        self.db.add_chat(key, user["id"], user["username"], text, now)
        line = {"user": user["username"], "bot": bool(user["is_bot"]), "text": text, "ts": int(now * 1000)}
        if other is None:
            await self.hub.to_room(room, {"t": "chat", "room": room, **line})
        else:
            await self.hub.to_user(other["id"], {"t": "chat", "room": f"dm:{user['username']}", **line})
            await self.hub.to_user(user["id"], {"t": "chat", "room": f"dm:{other['username']}", **line})
        return None

    async def ws_chat_history(self, conn: Conn, msg: dict):
        room = str(msg.get("room", ""))
        key, _ = self._chat_room(conn, room)
        rows = self.db.chat_history(key, 60)
        return {"t": "chatHistory", "room": room,
                "messages": [{"user": r["username"], "text": r["text"], "ts": int(r["ts"] * 1000)} for r in rows]}

    # -- analysis board

    async def ws_position(self, conn: Conn, msg: dict):
        info = position_info(msg.get("fen"), msg.get("moves"))
        return {"t": "position", **info}

    async def _stop_conn_analysis(self, conn: Conn) -> None:
        task = conn.analysis_task
        conn.analysis_task = None
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def ws_analyse_stop(self, conn: Conn, msg: dict):
        await self._stop_conn_analysis(conn)
        return None

    async def ws_analyse(self, conn: Conn, msg: dict):
        info = position_info(msg.get("fen"), msg.get("moves"))
        await self._stop_conn_analysis(conn)
        if info["outcome"] is not None:
            return {"t": "evalDone", "fen": info["fen"], "outcome": info["outcome"]}
        movetime = _int(msg.get("movetime"), 4000, 100, 10000)
        multipv = _int(msg.get("multipv"), 1, 1, 3)
        ref = msg.get("id")
        board = Board(info["fen"])
        turn = board.turn
        fen = info["fen"]

        async def run():
            last_sent = 0.0
            options = {"MultiPV": multipv} if multipv > 1 else {}

            async def on_info(item):
                nonlocal last_sent
                now = time.monotonic()
                if now - last_sent < 0.15 and item.multipv == 1:
                    return
                last_sent = now
                await conn.send(self._eval_message(fen, board, turn, item, ref))

            try:
                async with self.engines.engine(self.review.spec, EVAL, "доска анализа", options,
                                               interruptible=True) as engine:
                    result = await engine.go(fen, (), movetime=movetime, on_info=on_info)
            except EngineError as exc:
                await conn.send({"t": "evalDone", "fen": fen, "error": str(exc), "re": ref})
                return
            final = self._eval_message(fen, board, turn, result.info, ref)
            final["t"] = "evalDone"
            final["best"] = result.bestmove
            await conn.send(final)

        conn.analysis_task = asyncio.create_task(run())
        return None

    def _eval_message(self, fen: str, board: Board, turn: int, item, ref) -> dict:
        pv_san = []
        b = board.copy()
        try:
            for text in item.pv[:12]:
                mv = b.parse_uci(text)
                pv_san.append(b.san(mv))
                b.push(mv)
        except (IllegalMoveError, ValueError):
            pass
        msg = {"t": "eval", "fen": fen, "depth": item.depth, "multipv": item.multipv, "nodes": item.nodes,
               "score": eval_json(item.score, turn), "pv": item.pv[:12], "pvSan": pv_san,
               "engine": self.review.name}
        if ref is not None:
            msg["re"] = ref
        return msg


async def run_server(config: ServerConfig) -> None:
    server = ChessServer(config)
    await server.start()
    try:
        await asyncio.Event().wait()
    finally:
        await server.stop()
