"""Web Push: challenges and moves in slow games reach people whose site is closed.

Standard Web Push (RFC 8030) with VAPID (RFC 8292), and no payload: the server only knocks, and the
service worker asks POST /api/push/pending what happened and shows it. Without a payload nothing has
to be encrypted (RFC 8291 needs ECDH and AES-GCM, which the standard library lacks), and the text is
always fresh and in the device's language. The VAPID key pair lives in the settings table, made on
first use. Pushes go only to the big browsers' push services (PUSH_HOSTS), so a subscription cannot
make the server send requests to an arbitrary or internal address.

Someone is told only when no window of theirs is open and visible (the hub knows the sockets, and each
page says when it is hidden). Events within PUSH_INTERVAL travel in one push; the pending list keeps
them all, one per game (a newer move replaces the older one).
"""

from __future__ import annotations

import asyncio
import http.client
import itertools
import logging
import os
import re
import ssl
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

from ..net.http import HttpError, Request, Response
from . import es256
from .identity import SlidingLimit

log = logging.getLogger("chesslab.push")

# The push services of Chrome/Android/Edge-on-Android (FCM), Firefox, Safari (macOS, iOS 16.4+) and
# Edge on Windows. A leading dot means "any subdomain of".
PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", ".push.apple.com", ".notify.windows.com")
MAX_ENDPOINT = 1024
MAX_SUBSCRIPTIONS_PER_USER = 10     # devices; the oldest is dropped when a new one comes
SUBSCRIBES_PER_HOUR = 30
TESTS_PER_HOUR = 10
PUSH_INTERVAL = 5.0                 # at most one push per person in this many seconds; events in between wait
SEND_TIMEOUT = 8.0
SEND_THREADS = 2
GAME_TTL = 2 * 86400                # how long a push service keeps an undelivered push (and we keep the event)
CHALLENGE_TTL = 600                 # challenges expire after ten minutes anyway
MAX_PENDING = 20                    # events kept per person
JWT_TTL = 12 * 3600                 # RFC 8292 allows at most 24 hours
SLOW_PERFS = ("classical", "correspondence")
LANGS = ("ru", "en", "sr")
SETTINGS_KEY = "push_vapid"
ORIGIN_KEY = "push_origin"
ICON = "/static/icons/icon-192.png"
LOCALES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web", "js", "locales")
PRINTABLE = re.compile(r"[\x21-\x7e]+")
_ENTRY = re.compile(r"^  '((?:\\.|[^'\\])*)': '((?:\\.|[^'\\])*)',$")
_tables: dict[str, dict] = {}


def endpoint_allowed(endpoint) -> bool:
    """An https URL on a known push service: the server will POST to it."""
    if not isinstance(endpoint, str) or len(endpoint) > MAX_ENDPOINT or not PRINTABLE.fullmatch(endpoint) \
            or "\\" in endpoint:
        return False
    try:
        parts = urlsplit(endpoint)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "https" or parts.username is not None or parts.password is not None or port not in (None, 443):
        return False
    host = parts.hostname or ""
    return any(host.endswith(h) if h.startswith(".") else host == h for h in PUSH_HOSTS)


def slow_game(game) -> bool:
    """Classical, correspondence and games without a clock: people step away between moves."""
    return getattr(game, "tc", None) is None or getattr(game, "perf", "") in SLOW_PERFS


def send_push(endpoint: str, headers: dict, timeout: float = SEND_TIMEOUT) -> int:
    """POST an empty push; the HTTP status. Plain http.client: no proxies and no redirects followed."""
    parts = urlsplit(endpoint)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    conn = http.client.HTTPSConnection(parts.hostname, parts.port or 443, timeout=timeout,
                                       context=ssl.create_default_context())
    try:
        conn.request("POST", path, body=b"", headers=headers)
        resp = conn.getresponse()
        resp.read(4096)
        return resp.status
    finally:
        conn.close()


def _table(lang: str) -> dict:
    """The client's translation table (the Russian text is the key), read once."""
    if lang not in _tables:
        entries = {}
        try:
            with open(os.path.join(LOCALES, f"{lang}.js"), encoding="utf-8") as fh:
                for line in fh:
                    m = _ENTRY.match(line.rstrip("\n"))
                    if m:
                        unescape = lambda s: re.sub(r"\\(.)", r"\1", s)  # noqa: E731
                        entries[unescape(m.group(1))] = unescape(m.group(2))
        except OSError:
            pass
        _tables[lang] = entries
    return _tables[lang]


def translate(lang: str, key: str, params: dict | None = None) -> str:
    text = key if lang == "ru" else _table(lang).get(key, key)
    params = params or {}
    return re.sub(r"\{(\w+)\}", lambda m: str(params.get(m.group(1), m.group(0))), text)


def _quiet(method):
    """Hooks called from the game code: a failing notification must never break a move."""
    def wrapper(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except Exception:  # noqa: BLE001
            log.exception("push notification failed")
            return None
    return wrapper


def _end_text(status: str, won: bool | None) -> str:
    if status == "aborted":
        return "Партия прервана"
    if won is None:
        return "Ничья"
    if status == "resign":
        return "Соперник сдался — вы победили" if won else "Вы проиграли"
    if status == "timeout":
        return "У соперника кончилось время — вы победили" if won else "Ваше время вышло — партия проиграна"
    if status == "mate" and not won:
        return "Вам поставили мат"
    return "Вы победили" if won else "Вы проиграли"


class Push:
    def __init__(self, server):
        self.s = server
        self.db = server.db
        self.sender = send_push            # tests put a fake here
        self._key: tuple[int, str] | None = None
        self._jwts: dict[str, tuple[str, float]] = {}
        self._seq = itertools.count(1)
        self._pending: dict[int, OrderedDict] = {}   # user -> tag -> event
        self._cursor: dict[int, int] = {}            # subscription -> last event it was shown
        self._last_push: dict[int, float] = {}
        self._waiting: set[int] = set()
        self._executor = ThreadPoolExecutor(max_workers=SEND_THREADS, thread_name_prefix="push")
        self._subscribes = SlidingLimit(SUBSCRIBES_PER_HOUR, 3600)
        self._tests = SlidingLimit(TESTS_PER_HOUR, 3600)

    def register(self, router) -> None:
        router.add("GET", "/api/push/key", self.http_key)
        router.add("POST", "/api/push/subscription", self.http_subscribe)
        router.add("DELETE", "/api/push/subscription", self.http_unsubscribe)
        router.add("POST", "/api/push/pending", self.http_pending)
        router.add("POST", "/api/push/test", self.http_test)

    # -- VAPID

    def keys(self) -> tuple[int, str]:
        """(private scalar, public key as base64url); made and stored on first use."""
        if self._key is None:
            stored = self.db.get_setting(SETTINGS_KEY)
            try:
                d = int(stored["d"], 16)
                public = es256.b64url(es256.encode_point(es256.public_key(d)))
            except (TypeError, KeyError, ValueError):
                d = es256.generate_key()
                public = es256.b64url(es256.encode_point(es256.public_key(d)))
                self.db.set_setting(SETTINGS_KEY, {"d": format(d, "064x"), "public": public})
            self._key = (d, public)
        return self._key

    def subject(self) -> str:
        """Who runs this server, for the push services: the site's https address if known."""
        url = self.s.config.public_url or self.db.get_setting(ORIGIN_KEY) or ""
        return url.rstrip("/") if url.startswith("https://") else "mailto:chesslab@localhost"

    def _jwt(self, audience: str, subject: str) -> str:
        """Signed again only every JWT_TTL - 1 hour per push service: signing is slow in pure Python."""
        token, expires = self._jwts.get(audience, ("", 0.0))
        now = time.time()
        if expires - now < 3600:
            token = es256.vapid_jwt(self.keys()[0], audience, subject, JWT_TTL, now)
            self._jwts[audience] = (token, now + JWT_TTL)
        return token

    def headers(self, endpoint: str, ttl: int, subject: str) -> dict:
        """RFC 8030 headers (Topic: a newer undelivered push replaces the older one; all of ours mean
        the same, "ask what is new") and the RFC 8292 Authorization header."""
        parts = urlsplit(endpoint)
        token = self._jwt(f"{parts.scheme}://{parts.netloc}", subject)
        return {"TTL": str(int(ttl)), "Urgency": "high", "Topic": "chesslab",
                "Authorization": f"vapid t={token}, k={self.keys()[1]}", "Content-Length": "0"}

    # -- subscriptions

    def _subscriptions(self, user_id: int):
        return self.db._all("SELECT * FROM push_subscriptions WHERE user_id = ? ORDER BY id", (user_id,))

    def _has_subscription(self, user_id: int) -> bool:
        return self.db._one("SELECT 1 FROM push_subscriptions WHERE user_id = ? LIMIT 1", (user_id,)) is not None

    def subscribe(self, user_id: int, endpoint: str, lang: str, device: str | None) -> None:
        row = self.db._one("SELECT * FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
        if row is not None and row["user_id"] == user_id and row["lang"] == lang and row["device"] == device:
            return   # nothing changed: no write
        with self.db.transaction():
            self.db.conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
            if device is not None:   # a browser has one subscription: a new one replaces the old
                self.db.conn.execute("DELETE FROM push_subscriptions WHERE user_id = ? AND device = ?",
                                     (user_id, device))
            self.db.conn.execute("INSERT INTO push_subscriptions (user_id, endpoint, lang, device, created_at) "
                                 "VALUES (?, ?, ?, ?, ?)", (user_id, endpoint, lang, device, time.time()))
            self.db.conn.execute(
                "DELETE FROM push_subscriptions WHERE user_id = ? AND id NOT IN "
                "(SELECT id FROM push_subscriptions WHERE user_id = ? ORDER BY id DESC LIMIT ?)",
                (user_id, user_id, MAX_SUBSCRIPTIONS_PER_USER))

    def _drop(self, sub_id: int) -> None:
        self.db.conn.execute("DELETE FROM push_subscriptions WHERE id = ?", (sub_id,))
        self._cursor.pop(sub_id, None)

    # -- deciding who is told

    def present(self, user_id: int) -> bool:
        """A window of theirs is open and visible."""
        return any(not getattr(c, "hidden", False) for c in self.s.hub.users.get(user_id, ()))

    @_quiet
    def seen(self, user_id: int) -> None:
        """They are looking at the site: what was waiting is no news any more."""
        self._pending.pop(user_id, None)

    def notify(self, user_id: int | None, tag: str, title, body, url: str, ttl: int, force: bool = False) -> bool:
        """Queue an event for someone who is away and has a device subscribed; True if queued.
        title is (text, params); body is a list of (text, params) shown joined by " · "."""
        if user_id is None or (not force and self.present(user_id)) or not self._has_subscription(user_id):
            return False
        items = self._pending.setdefault(user_id, OrderedDict())
        items.pop(tag, None)
        now = time.time()
        items[tag] = {"seq": next(self._seq), "tag": tag, "title": title, "body": body, "url": url,
                      "ts": now, "expires": now + ttl}
        while len(items) > MAX_PENDING:
            items.popitem(last=False)
        self._kick(user_id)
        return True

    @_quiet
    def challenge(self, ch) -> None:
        tc = getattr(ch, "tc", None)
        control = getattr(tc, "name", None) or "Без часов"
        self.notify(ch.dest_id, f"challenge-{ch.id}", ("{name} вызывает вас на партию", {"name": ch.challenger_name}),
                    [(control, None), ("Рейтинговая" if ch.rated else "Товарищеская", None)], "/#/", CHALLENGE_TTL)

    @_quiet
    def game_event(self, game, event: str) -> None:
        """event: "start" (a challenge was accepted), "move" (a move that did not end the game) or "end"."""
        if not slow_game(game):
            return
        for color, player in enumerate(game.players):
            if player.bot or player.id is None:
                continue
            name = game.players[color ^ 1].name
            url = f"/#/game/{game.id}"
            if event == "end":
                won = None if game.winner is None else game.winner == color
                self.notify(player.id, f"game-{game.id}", ("Партия с {name} окончена", {"name": name}),
                            [(_end_text(game.status, won), None)], url, GAME_TTL)
            elif game.turn == color and event == "start":
                self.notify(player.id, f"game-{game.id}", ("Ваш ход в партии с {name}", {"name": name}),
                            [("Вызов принят, партия началась", None)], url, GAME_TTL)
            elif game.turn == color and event == "move" and game.sans:
                self.notify(player.id, f"game-{game.id}", ("Ваш ход в партии с {name}", {"name": name}),
                            [("Соперник сыграл {move}", {"move": game.sans[-1]})], url, GAME_TTL)

    async def ws_visibility(self, conn, msg: dict):
        conn.hidden = bool(msg.get("hidden"))
        if not conn.hidden and conn.user_id is not None:
            self.seen(conn.user_id)
        return None

    # -- sending

    def _live_items(self, user_id: int) -> OrderedDict:
        items = self._pending.get(user_id) or OrderedDict()
        now = time.time()
        for tag in [t for t, item in items.items() if item["expires"] < now]:
            del items[tag]
        return items

    def _kick(self, user_id: int) -> None:
        if user_id in self._waiting:
            return   # a push is already on its way; this event rides with it
        self._waiting.add(user_id)
        delay = max(0.0, self._last_push.get(user_id, 0.0) + PUSH_INTERVAL - time.monotonic())
        self.s._spawn(self._push_later(user_id, delay))

    async def _push_later(self, user_id: int, delay: float) -> None:
        try:
            if delay:
                await asyncio.sleep(delay)
        finally:
            self._waiting.discard(user_id)
        items = self._live_items(user_id)
        if not items:
            return   # they came back in the meantime
        self._last_push[user_id] = time.monotonic()
        ttl = max(1, int(max(item["expires"] for item in items.values()) - time.time()))
        await self.push_now(user_id, ttl)

    async def push_now(self, user_id: int, ttl: int) -> None:
        loop = asyncio.get_running_loop()
        subs = self._subscriptions(user_id)
        self.keys()   # the database is read here, on the loop, never in a worker thread
        subject = self.subject()
        results = await asyncio.gather(*(loop.run_in_executor(self._executor, self._deliver, row["endpoint"], ttl,
                                                              subject) for row in subs), return_exceptions=True)
        for row, status in zip(subs, results):
            if status in (404, 410):
                self._drop(row["id"])     # the browser threw this subscription away
            elif isinstance(status, BaseException) or status is None or not 200 <= status < 300:
                log.warning("push to %s failed: %s", urlsplit(row["endpoint"]).hostname, status)

    def _deliver(self, endpoint: str, ttl: int, subject: str) -> int | None:
        """In a worker thread (signing and the network): never blocks the event loop."""
        if not endpoint_allowed(endpoint):
            return None
        try:
            return self.sender(endpoint, self.headers(endpoint, ttl, subject), SEND_TIMEOUT)
        except (OSError, http.client.HTTPException) as exc:
            log.info("push to %s: %s", urlsplit(endpoint).hostname, exc)
            return None

    # -- HTTP

    def _endpoint(self, body) -> str:
        endpoint = body.get("endpoint") if isinstance(body, dict) else None
        if not endpoint_allowed(endpoint):
            raise HttpError(400, "этот адрес для уведомлений не подходит", "bad_endpoint")
        return endpoint

    async def http_key(self, req: Request) -> Response:
        return Response.json({"publicKey": self.keys()[1]})

    async def http_subscribe(self, req: Request) -> Response:
        user = self.s._require_user(req)
        endpoint = self._endpoint(req.json())
        if not self._subscribes.allow(str(user["id"])):
            raise HttpError(429, "слишком много запросов, попробуйте позже", "rate_limited")
        body = req.json()
        lang, old = body.get("lang"), body.get("replaces")
        if isinstance(old, str) and old != endpoint:   # the service worker renews a subscription
            row = self.db._one("SELECT * FROM push_subscriptions WHERE endpoint = ? AND user_id = ?", (old, user["id"]))
            if row is not None:
                lang = lang if lang in LANGS else row["lang"]
                self._drop(row["id"])
        self.subscribe(user["id"], endpoint, lang if lang in LANGS else "ru", self.s.device_of(req))
        origin = req.header("origin")
        if origin.startswith("https://") and len(origin) < 200 and self.db.get_setting(ORIGIN_KEY) != origin:
            self.db.set_setting(ORIGIN_KEY, origin)
            self._jwts.clear()
        return Response.json({"ok": True})

    async def http_unsubscribe(self, req: Request) -> Response:
        user = self.s._require_user(req)
        body = req.json()
        endpoint = body.get("endpoint") if isinstance(body, dict) else None
        if isinstance(endpoint, str):
            self.db.conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ? AND user_id = ?",
                                 (endpoint, user["id"]))
        return Response.json({"ok": True})

    async def http_pending(self, req: Request) -> Response:
        """What the service worker shows after a push. Each device gets every event once; when there is
        nothing new it gets the latest again, to show quietly (a push must always show something)."""
        user = self.s._require_user(req)
        body = req.json()
        endpoint = body.get("endpoint") if isinstance(body, dict) else None
        row = None
        if isinstance(endpoint, str):
            row = self.db._one("SELECT * FROM push_subscriptions WHERE endpoint = ? AND user_id = ?",
                               (endpoint, user["id"]))
        lang = row["lang"] if row is not None and row["lang"] in LANGS else "ru"
        items = list(self._live_items(user["id"]).values())
        last = self._cursor.get(row["id"], 0) if row is not None else 0
        fresh = [item for item in items if item["seq"] > last]
        if row is not None and items:
            self._cursor[row["id"]] = max(item["seq"] for item in items)
        shown = fresh or items[-1:]
        return Response.json({"fresh": bool(fresh), "items": [self._render(item, lang) for item in shown]})

    def _render(self, item: dict, lang: str) -> dict:
        title = translate(lang, *item["title"])
        body = " · ".join(translate(lang, text, params) for text, params in item["body"])
        return {"tag": item["tag"], "title": title, "body": body, "url": item["url"], "icon": ICON,
                "ts": int(item["ts"] * 1000)}

    async def http_test(self, req: Request) -> Response:
        user = self.s._require_user(req)
        if not self._has_subscription(user["id"]):
            raise HttpError(400, "уведомления на этом устройстве ещё не включены", "not_subscribed")
        if not self._tests.allow(str(user["id"])):
            raise HttpError(429, "слишком много запросов, попробуйте позже", "rate_limited")
        self.notify(user["id"], "test", ("Уведомления работают", None),
                    [("Так придут вызовы и ходы соперника", None)], "/#/settings", 600, force=True)
        return Response.json({"ok": True})
