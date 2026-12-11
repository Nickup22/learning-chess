"""What administrators can see: who is online and from where, a dossier per account (addresses, devices,
sessions, games, messages, notes), a live activity feed, message search and the audit log.

Everything here is read from data the server already holds. Reading private messages and some other
views is itself written to the audit log, so administrators are accountable too. Moderation (manual or
automatic) can be added on top: `record()` is the single place where events are written, `feed()` and
`messages()` return the content to review, and `audit()` is where actions are logged.
"""

from __future__ import annotations

import json
import logging
import re
import time

from ..net.http import HttpError, Request, Response

log = logging.getLogger("chesslab.server")

VIEW_AUDIT_EVERY = 600          # a repeated look at the same thing is logged once per 10 minutes
CONNECT_EVENT_EVERY = 900       # a socket reconnecting from the same address is not news


def _int(value, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(value)))
    except (TypeError, ValueError):
        return default


def _float(value, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _ms(ts) -> int | None:
    return int(ts * 1000) if ts else None


def short_device(device_id: str | None) -> str | None:
    """Enough of a device id to tell devices apart on the admin pages."""
    return device_id[:8] if device_id else None


def _loads(text):
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


_BROWSERS = [
    (re.compile(r"Edg(?:e|A|iOS)?/([\d.]+)"), "Edge"), (re.compile(r"OPR/([\d.]+)"), "Opera"),
    (re.compile(r"YaBrowser/([\d.]+)"), "Yandex"), (re.compile(r"SamsungBrowser/([\d.]+)"), "Samsung Internet"),
    (re.compile(r"(?:Firefox|FxiOS)/([\d.]+)"), "Firefox"), (re.compile(r"(?:Chrome|CriOS)/([\d.]+)"), "Chrome"),
    (re.compile(r"Version/([\d.]+).*Safari/"), "Safari"),
]
_TOOLS = re.compile(r"^(curl|python-requests|python-urllib|aiohttp|httpx|Go-http-client|node-fetch|okhttp|websockets)"
                    r"[/ ]?([\d.]*)", re.I)
_SYSTEMS = [
    (re.compile(r"Windows NT 1[01]"), "Windows"), (re.compile(r"Windows"), "Windows"),
    (re.compile(r"Android ([\d.]+)"), "Android"), (re.compile(r"(?:iPhone|iPad|iPod)"), "iOS"),
    (re.compile(r"Mac OS X"), "macOS"), (re.compile(r"CrOS"), "ChromeOS"), (re.compile(r"Linux"), "Linux"),
]


def describe_ua(ua: str | None) -> dict:
    """A short, human description of a User-Agent: browser, system and kind of device."""
    if not ua:
        return {"browser": None, "os": None, "kind": "unknown", "raw": ""}
    tool = _TOOLS.match(ua)
    if tool:
        return {"browser": tool.group(1) + (" " + tool.group(2) if tool.group(2) else ""), "os": None,
                "kind": "program", "raw": ua[:200]}
    browser = None
    for pattern, name in _BROWSERS:
        m = pattern.search(ua)
        if m:
            browser = f"{name} {m.group(1).split('.')[0]}"
            break
    system = next((name for pattern, name in _SYSTEMS if pattern.search(ua)), None)
    kind = "phone" if re.search(r"Mobile|iPhone|Android", ua) and "iPad" not in ua else \
        "tablet" if re.search(r"iPad|Tablet", ua) else "computer"
    return {"browser": browser, "os": system, "kind": kind, "raw": ua[:200]}


class Watch:
    def __init__(self, server):
        self.s = server
        self.db = server.db
        self._seen_connect: dict[tuple, float] = {}
        self._seen_view: dict[tuple, float] = {}

    # -- writing

    def record(self, kind: str, user=None, ip: str | None = None, ua: str | None = None, username: str | None = None,
               data: dict | None = None, user_id: int | None = None, device: str | None = None) -> None:
        """Append to the event log. `user` is a users row (or None for someone not signed in);
        `device` is the signed device id from the visitor's cookie (server/identity.py)."""
        if user is not None:
            user_id, username = user["id"], user["username"]
        try:
            self.db.add_event(kind, user_id, username, ip, ua, data, device)
        except Exception:  # noqa: BLE001 - the log must never break the request that is being logged
            log.exception("could not record event %s", kind)

    def connected(self, user, ip: str, ua: str | None, device: str | None = None) -> None:
        """A WebSocket of a signed-in user: noted when the address or device is new or it was a while ago."""
        key = (user["id"], ip, device)
        now = time.monotonic()
        if now - self._seen_connect.get(key, -1e9) < CONNECT_EVENT_EVERY:
            return
        self._seen_connect[key] = now
        if len(self._seen_connect) > 5000:
            self._seen_connect = {k: v for k, v in self._seen_connect.items() if now - v < CONNECT_EVENT_EVERY}
        self.record("connect", user, ip, ua, device=device)

    def audit(self, admin, action: str, target: str | None = None, data: dict | None = None) -> None:
        self.db.add_audit(admin["id"], admin["username"], action, target, data)

    def audit_view(self, admin, action: str, target: str, data: dict | None = None) -> None:
        """Looking at sensitive things is logged, but not again and again within a few minutes."""
        key = (admin["id"], action, target)
        now = time.monotonic()
        if now - self._seen_view.get(key, -1e9) < VIEW_AUDIT_EVERY:
            return
        self._seen_view[key] = now
        self.audit(admin, action, target, data)

    # -- routes

    def register(self, router) -> None:
        r = router
        r.add("GET", "/api/admin/overview", self.http_overview)
        r.add("GET", "/api/admin/people", self.http_people)
        r.add("GET", "/api/admin/people/{name}", self.http_dossier)
        r.add("GET", "/api/admin/people/{name}/events", self.http_user_events)
        r.add("GET", "/api/admin/people/{name}/messages", self.http_user_messages)
        r.add("GET", "/api/admin/people/{name}/thread/{other}", self.http_thread)
        r.add("POST", "/api/admin/people/{name}/notes", self.http_add_note)
        r.add("DELETE", "/api/admin/people/{name}/notes/{id}", self.http_delete_note)
        r.add("POST", "/api/admin/people/{name}/kick", self.http_kick)
        r.add("DELETE", "/api/admin/sessions/{id}", self.http_revoke_session)
        r.add("GET", "/api/admin/address/{ip}", self.http_address)
        r.add("GET", "/api/admin/feed", self.http_feed)
        r.add("GET", "/api/admin/messages", self.http_messages)
        r.add("GET", "/api/admin/audit", self.http_audit)

    # -- serialisation

    def _conn_json(self, conn) -> dict:
        return {"id": conn.id, "ip": conn.ip, "device": describe_ua(conn.ua), "deviceId": short_device(conn.device),
                "since": _ms(conn.connected_at),
                "active": _ms(conn.last_active), "rooms": sorted(r for r in conn.rooms if not r.startswith("dm:"))[:12],
                "games": sorted(r[5:] for r in conn.rooms if r.startswith("game:"))}

    def _person_json(self, row, with_conns: bool = False) -> dict:
        s = self.s
        online = s.hub.is_online(row["id"])
        data = {"id": row["id"], "name": row["username"], "bot": bool(row["is_bot"]), "builtin": bool(row["builtin"]),
                "admin": bool(row["is_admin"]), "banned": bool(row["disabled"]), "online": online,
                "createdAt": _ms(row["created_at"]), "lastSeen": _ms(row["last_seen"]),
                "lastIp": row["last_ip"], "device": describe_ua(row["last_ua"]),
                "bannedReason": row["disabled_reason"], "bannedAt": _ms(row["disabled_at"])}
        if with_conns:
            data["connections"] = [self._conn_json(c) for c in s.hub.users.get(row["id"], ())]
        return data

    def _event_json(self, e) -> dict:
        return {"id": e["id"], "ts": _ms(e["ts"]), "kind": e["kind"], "user": e["username"], "ip": e["ip"],
                "device": describe_ua(e["ua"]) if e["ua"] else None, "deviceId": short_device(e["device"]),
                "data": _loads(e["data"])}

    def _game_row_json(self, g) -> dict:
        item = self.s._game_summary(g)
        item["endedAt"] = _ms(g["ended_at"])
        item["live"] = g["id"] in self.s.games
        return item

    def _message_json(self, m, users: dict | None = None) -> dict:
        room = m["room"]
        item = {"id": m["id"], "ts": _ms(m["ts"]), "user": m["username"], "userId": m["user_id"], "text": m["text"],
                "room": room}
        if room.startswith("dm:"):
            _, a, b = room.split(":")
            names = []
            for uid in (int(a), int(b)):
                row = (users or {}).get(uid) or self.db.get_user(uid)
                if users is not None and row is not None:
                    users[uid] = row
                names.append(row["username"] if row else f"#{uid}")
            item["between"] = names
        return item

    # -- overview

    async def http_overview(self, req: Request) -> Response:
        self.s._require_admin(req)
        s, hub = self.s, self.s.hub
        online, guests = [], []
        for uid, conns in hub.users.items():
            row = self.db.get_user(uid)
            if row is not None and not row["builtin"]:
                person = self._person_json(row, with_conns=True)
                person["since"] = min((c.connected_at for c in conns), default=None)
                person["since"] = _ms(person["since"])
                online.append(person)
        online.sort(key=lambda p: p["since"] or 0, reverse=True)
        for conn in hub.conns:
            if conn.user_id is None:
                guests.append(self._conn_json(conn))
        live = []
        for g in sorted(s.games.values(), key=lambda g: -g.created_at):
            watchers = len(hub.rooms.get(f"game:{g.id}", ()))
            item = {"id": g.id, "white": g.white.to_json(), "black": g.black.to_json(), "perf": g.perf, "rated": g.rated,
                    "ply": g.ply, "createdAt": _ms(g.created_at), "watchers": watchers,
                    "tc": g.tc.to_json() if g.tc else None}
            live.append(item)
        counts = self.db.count_users()
        counts.update(online=len([p for p in online if not p["bot"]]), guests=len(guests), games=len(s.games),
                      connections=len(hub.conns))
        events = [self._event_json(e) for e in self.db.events(limit=30)]
        return Response.json({"counts": counts, "online": online, "guests": guests, "live": live, "events": events})

    # -- people

    async def http_people(self, req: Request) -> Response:
        self.s._require_admin(req)
        q = req.query
        flt = q.get("filter", "all")
        total, rows = self.db.admin_user_list(
            q.get("q", "").strip()[:60], flt, q.get("sort", "seen"), q.get("bots") == "1",
            _int(q.get("limit"), 40, 1, 100), _int(q.get("offset"), 0, 0, 1_000_000),
            online_ids=list(self.s.hub.users))
        people = []
        for row in rows:
            p = self._person_json(row)
            p.update(games=row["games"], messages=row["messages"], addresses=row["ips"])
            people.append(p)
        return Response.json({"total": total, "people": people})

    def _target(self, name: str):
        return self.s._get_user_or_404(name)

    async def http_dossier(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        row = self._target(req.params["name"])
        self.audit_view(admin, "view_account", row["username"])
        s = self.s
        person = self._person_json(row, with_conns=True)
        person.update(bio=row["bio"], title=row["title"])
        addresses = []
        addr_rows = self.db.user_addresses(row["id"])
        by_ip: dict[str, list] = {}
        related = self.db.accounts_on_addresses(row["id"], [a["ip"] for a in addr_rows])
        for rel in related:
            for ip in (rel["ips"] or "").split(","):
                by_ip.setdefault(ip, []).append(rel["username"])
        for a in addr_rows:
            addresses.append({"ip": a["ip"], "count": a["n"], "first": _ms(a["first"]), "last": _ms(a["last"]),
                              "others": by_ip.get(a["ip"], [])})
        sessions = [{"id": t["id"], "kind": t["kind"], "name": t["name"], "createdAt": _ms(t["created_at"]),
                     "expiresAt": _ms(t["expires_at"]), "lastUsed": _ms(t["last_used"]), "ip": t["ip"],
                     "lastIp": t["last_ip"], "device": describe_ua(t["last_ua"] or t["ua"]),
                     "deviceId": short_device(t["device"])}
                    for t in self.db.user_sessions(row["id"])]
        threads = []
        for t in self.db.user_threads(row["id"]):
            _, a, b = t["room"].split(":")
            other = self.db.get_user(int(b) if int(a) == row["id"] else int(a))
            threads.append({"with": other["username"] if other else "?", "count": t["n"], "first": _ms(t["first"]),
                            "last": _ms(t["last"])})
        device_rows = self.db.user_devices(row["id"])
        same_device = self.db.accounts_on_devices(row["id"], [d["device"] for d in device_rows])
        by_device: dict[str, list] = {}
        for rel in same_device:
            for dev in (rel["devices"] or "").split(","):
                by_device.setdefault(dev, []).append(rel["username"])
        devices = [{"id": short_device(d["device"]), "count": d["n"], "first": _ms(d["first"]), "last": _ms(d["last"]),
                    "others": by_device.get(d["device"], [])} for d in device_rows]
        users: dict = {}
        data = {
            "user": {**s.user_json(row, ratings=True), **person},
            "devices": devices,
            "sameDevice": [{"name": r["username"], "banned": bool(r["disabled"]), "lastSeen": _ms(r["last_seen"]),
                            "devices": [short_device(d) for d in (r["devices"] or "").split(",")], "count": r["n"]}
                           for r in same_device],
            "stats": self.db.user_stats(row["id"]),
            "addresses": addresses,
            "related": [{"name": r["username"], "banned": bool(r["disabled"]), "lastSeen": _ms(r["last_seen"]),
                         "addresses": (r["ips"] or "").split(","), "count": r["n"]} for r in related],
            "sessions": sessions,
            "events": [self._event_json(e) for e in self.db.events(user_id=row["id"], limit=40)],
            "games": [self._game_row_json(g) for g in self.db.games_of(row["id"], 30)],
            "messages": [self._message_json(m, users) for m in self.db.user_chat(row["id"], private=False, limit=40)],
            "threads": threads,
            "notes": [{"id": n["id"], "admin": n["admin_name"], "text": n["text"], "ts": _ms(n["ts"])}
                      for n in self.db.notes(row["id"])],
            "audit": [self._audit_json(a) for a in self.db.audit(target=row["username"], limit=20)],
            "fairPlay": s.fairplay.dossier(row["id"]),
            "support": s.support.dossier(row),
        }
        return Response.json(data)

    async def http_user_events(self, req: Request) -> Response:
        self.s._require_admin(req)
        row = self._target(req.params["name"])
        events = self.db.events(user_id=row["id"], before=_int(req.query.get("before"), 0, 0, 1 << 62) or None,
                                limit=_int(req.query.get("limit"), 60, 1, 200))
        return Response.json([self._event_json(e) for e in events])

    async def http_user_messages(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        row = self._target(req.params["name"])
        scope = req.query.get("scope", "public")
        if scope == "private":
            self.audit_view(admin, "read_private", row["username"], {"all": True})
        rows = self.db.user_chat(row["id"], private=scope == "private",
                                 before=_int(req.query.get("before"), 0, 0, 1 << 62) or None,
                                 limit=_int(req.query.get("limit"), 60, 1, 200))
        users: dict = {}
        return Response.json([self._message_json(m, users) for m in rows])

    async def http_thread(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        a = self._target(req.params["name"])
        b = self._target(req.params["other"])
        self.audit_view(admin, "read_private", a["username"], {"with": b["username"]})
        lo, hi = sorted((a["id"], b["id"]))
        rows = self.db.chat_history(f"dm:{lo}:{hi}", _int(req.query.get("limit"), 200, 1, 500))
        return Response.json([{"id": m["id"], "ts": _ms(m["ts"]), "user": m["username"], "text": m["text"]}
                              for m in rows])

    async def http_add_note(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        row = self._target(req.params["name"])
        text = str(req.json().get("text", "")).strip()[:1000]
        if not text:
            raise HttpError(400, "пустая заметка", "invalid")
        note_id = self.db.add_note(row["id"], admin["id"], admin["username"], text)
        self.audit(admin, "note", row["username"], {"text": text[:200]})
        return Response.json({"id": note_id, "admin": admin["username"], "text": text, "ts": _ms(time.time())}, 201)

    async def http_delete_note(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        row = self._target(req.params["name"])
        if not self.db.delete_note(row["id"], _int(req.params["id"], -1, -1, 1 << 62)):
            raise HttpError(404, "заметка не найдена", "not_found")
        self.audit(admin, "note_delete", row["username"])
        return Response.json({"ok": True})

    async def http_kick(self, req: Request) -> Response:
        """Sign the person out everywhere (without a ban): their sessions are deleted, sockets closed."""
        admin = self.s._require_admin(req)
        row = self._target(req.params["name"])
        if row["id"] == admin["id"] or row["builtin"]:
            raise HttpError(400, "нельзя выкинуть самого себя или встроенного бота", "invalid")
        self.db.delete_user_tokens(row["id"])
        for conn in list(self.s.hub.users.get(row["id"], ())):
            await conn.ws.close()
        self.audit(admin, "kick", row["username"])
        self.record("kicked", user_id=row["id"], username=row["username"], data={"by": admin["username"]})
        return Response.json({"ok": True})

    async def http_revoke_session(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        token_id = _int(req.params["id"], -1, -1, 1 << 62)
        row = self.db._one("SELECT t.user_id, u.username FROM tokens t JOIN users u ON u.id = t.user_id "
                           "WHERE t.id = ?", (token_id,))
        if row is None:
            raise HttpError(404, "сессия не найдена", "not_found")
        self.db.conn.execute("DELETE FROM tokens WHERE id = ?", (token_id,))
        self.audit(admin, "revoke_session", row["username"], {"session": token_id})
        return Response.json({"ok": True})

    async def http_address(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        ip = req.params["ip"]
        self.audit_view(admin, "view_address", ip)
        accounts = self.db.accounts_on_address(ip)
        return Response.json({
            "ip": ip,
            "accounts": [{"name": a["username"], "banned": bool(a["disabled"]), "count": a["n"],
                          "first": _ms(a["first"]), "last": _ms(a["last"]),
                          "online": self.s.hub.is_online(a["id"])} for a in accounts],
            "events": [self._event_json(e) for e in self.db.events(ip=ip, limit=60)],
            "guests": [self._conn_json(c) for c in self.s.hub.conns if c.ip == ip and c.user_id is None]})

    # -- feed, messages, audit

    async def http_feed(self, req: Request) -> Response:
        """The latest of everything: events, games starting and ending, public messages (private on request)."""
        admin = self.s._require_admin(req)
        q = req.query
        limit = _int(q.get("limit"), 60, 1, 200)
        since, before = _float(q.get("since")), _float(q.get("before"))
        include_private = q.get("private") == "1"
        if include_private:
            self.audit_view(admin, "read_private", "*", {"feed": True})
        kinds = [k for k in q.get("kinds", "").split(",") if k] or None
        items: list[dict] = []
        if kinds is None or any(k not in ("game", "chat") for k in kinds):
            ev_kinds = [k for k in kinds if k not in ("game", "chat")] if kinds else None
            for e in self.db.events(kinds=ev_kinds, before_ts=before, since=since, limit=limit):
                item = self._event_json(e)
                items.append({**item, "type": "event", "ts": item["ts"]})
        if kinds is None or "game" in kinds:
            for g in self.db.games_between(since, before, limit):
                item = self._game_row_json(g)
                items.append({"type": "game", "kind": "game_start" if g["status"] == "started" else "game_end",
                              "ts": _ms(g["ended_at"] if g["status"] != "started" and g["ended_at"] else g["created_at"]),
                              "game": item})
        if kinds is None or "chat" in kinds:
            users: dict = {}
            scope = "all" if include_private else "public"
            for m in self.db.chat_search(scope=scope, before_ts=before, since_ts=since, limit=limit):
                items.append({"type": "chat", "kind": "chat", "ts": _ms(m["ts"]), "message": self._message_json(m, users)})
        items.sort(key=lambda i: i["ts"] or 0, reverse=True)
        return Response.json(items[:limit])

    async def http_messages(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        q = req.query
        scope = q.get("scope", "public")
        if scope not in ("public", "private", "all"):
            scope = "public"
        user_id = None
        if q.get("user"):
            user_id = self._target(q["user"])["id"]
        if scope != "public":
            self.audit_view(admin, "read_private", q.get("user") or "*", {"search": q.get("q", "")[:80]})
        rows = self.db.chat_search(q.get("q", "").strip()[:80], scope, user_id, q.get("room") or None,
                                   _int(q.get("before"), 0, 0, 1 << 62) or None, _int(q.get("limit"), 80, 1, 200))
        users: dict = {}
        return Response.json([self._message_json(m, users) for m in rows])

    def _audit_json(self, a) -> dict:
        return {"id": a["id"], "ts": _ms(a["ts"]), "admin": a["admin_name"], "action": a["action"],
                "target": a["target"], "data": _loads(a["data"])}

    async def http_audit(self, req: Request) -> Response:
        self.s._require_admin(req)
        rows = self.db.audit(req.query.get("target") or None, _int(req.query.get("before"), 0, 0, 1 << 62) or None,
                             _int(req.query.get("limit"), 80, 1, 200))
        return Response.json([self._audit_json(a) for a in rows])
