"""Talking to the administrators: reports about players, messages (tickets) and password resets.

* **Reports.** A player can report someone from a game or a profile: a reason and a short comment. Admins see
  open reports next to fair-play flags and bans, and mark them resolved. The reporter only gets a thank-you.
* **Tickets.** A signed-in person writes to the administrators; the thread goes on with replies from both
  sides. An admin reply reaches the person at once over the WebSocket when they are online.
* **Password reset.** There is no e-mail, so a person who forgot their password leaves their user name and a
  way to reach them. That becomes a ticket for the admins (the answer never says whether the name exists).
  An admin makes a one-time link, valid for a day, and passes it on by any channel. Only a hash of the link
  is stored, like session tokens. Using it sets the new password and signs the account out everywhere.
"""

from __future__ import annotations

import asyncio
import re
import time

from ..net.http import HttpError, Request, Response
from . import auth
from .identity import SlidingLimit, client_key

DAY = 86400

REPORT_REASONS = ("engine", "abuse", "unfair", "other")
REPORT_TEXT_MAX = 500
REPORTS_PER_DAY = 10                 # reports one account can send in 24 hours

TICKET_TEXT_MAX = 2000
OPEN_TICKETS_MAX = 3                 # open tickets one account can have at once
TICKET_MESSAGES_PER_DAY = 20         # new tickets and replies one account can send in 24 hours

RESET_NAME_MAX = 60
RESET_CONTACT_MAX = 300
RESET_REQUESTS_PER_HOUR = 3          # "forgot my password" forms from one device or address
RESET_REQUESTS_ANONYMOUS = 20        # ... and from everyone the server cannot tell apart, together
OPEN_RESET_TICKETS_MAX = 200         # a flood guard for the whole site
RESET_LINK_TTL = DAY

CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _ms(ts) -> int | None:
    return int(ts * 1000) if ts else None


def _text(value, limit: int) -> str:
    """Untrusted text: control characters (but not line breaks) removed, trimmed, cut to the limit."""
    if not isinstance(value, str):
        return ""
    return CONTROL_CHARS.sub("", value.replace("\r\n", "\n")).strip()[:limit]


def _body(req: Request) -> dict:
    data = req.json()
    return data if isinstance(data, dict) else {}


def _id(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


class Support:
    def __init__(self, server):
        self.s = server
        self.db = server.db
        self._reset_requests = SlidingLimit(RESET_REQUESTS_PER_HOUR, 3600)

    def register(self, router) -> None:
        r = router
        r.add("POST", "/api/reports", self.http_report)
        r.add("GET", "/api/support/tickets", self.http_my_tickets)
        r.add("POST", "/api/support/tickets", self.http_new_ticket)
        r.add("GET", "/api/support/tickets/{id}", self.http_my_ticket)
        r.add("POST", "/api/support/tickets/{id}/messages", self.http_my_reply)
        r.add("POST", "/api/support/tickets/{id}/close", self.http_my_close)
        r.add("POST", "/api/support/password-reset", self.http_reset_request)
        r.add("POST", "/api/password-reset/check", self.http_reset_check)
        r.add("POST", "/api/password-reset", self.http_reset_use)
        r.add("GET", "/api/admin/reports", self.http_admin_reports)
        r.add("POST", "/api/admin/reports/{id}/resolve", self.http_admin_resolve)
        r.add("GET", "/api/admin/support", self.http_admin_tickets)
        r.add("GET", "/api/admin/support/{id}", self.http_admin_ticket)
        r.add("POST", "/api/admin/support/{id}/messages", self.http_admin_reply)
        r.add("POST", "/api/admin/support/{id}/status", self.http_admin_status)
        r.add("POST", "/api/admin/users/{name}/password-reset", self.http_admin_reset_link)

    # ------------------------------------------------------------------ reports

    async def http_report(self, req: Request) -> Response:
        reporter = self.s._require_user(req)
        body = _body(req)
        reason = body.get("reason")
        if reason not in REPORT_REASONS:
            raise HttpError(400, "выберите причину жалобы", "invalid")
        text = _text(body.get("text"), REPORT_TEXT_MAX)
        target = self.db.get_user_by_name(str(body.get("user", ""))[:60])
        if target is None:
            raise HttpError(404, "пользователь не найден", "not_found")
        if target["id"] == reporter["id"] or target["builtin"]:
            raise HttpError(400, "на этот аккаунт пожаловаться нельзя", "invalid")
        game_id = body.get("game") or None
        if game_id is not None:
            game = self.db.get_game(str(game_id)[:40])
            if game is None:
                raise HttpError(404, "партия не найдена", "not_found")
            if target["id"] not in (game["white_id"], game["black_id"]):
                raise HttpError(400, "этот игрок не играл в этой партии", "invalid")
            game_id = game["id"]
        now = time.time()
        sent = self.db._one("SELECT COUNT(*) FROM reports WHERE reporter_id = ? AND ts > ?",
                            (reporter["id"], now - DAY))[0]
        if sent >= REPORTS_PER_DAY:
            raise HttpError(429, "слишком много жалоб за сутки, попробуйте завтра", "rate_limited")
        if game_id is not None:
            dup = self.db._one("SELECT 1 FROM reports WHERE reporter_id = ? AND game_id = ? AND status = 'new'",
                               (reporter["id"], game_id))
        else:
            dup = self.db._one("SELECT 1 FROM reports WHERE reporter_id = ? AND user_id = ? AND game_id IS NULL "
                               "AND status = 'new'", (reporter["id"], target["id"]))
        if dup:
            raise HttpError(409, "вы уже отправили жалобу, администратор её посмотрит", "duplicate")
        report_id = self.db.conn.execute(
            "INSERT INTO reports (ts, reporter_id, user_id, game_id, reason, text) VALUES (?,?,?,?,?,?)",
            (now, reporter["id"], target["id"], game_id, reason, text)).lastrowid
        self.s.watch.record("report", reporter, *self.s._visitor(req)[:2], device=self.s.device_of(req),
                            data={"user": target["username"], "game": game_id, "reason": reason, "id": report_id})
        return Response.json({"ok": True}, 201)

    _REPORT_SQL = """SELECT r.*, a.username AS reporter, b.username AS username FROM reports r
                     LEFT JOIN users a ON a.id = r.reporter_id LEFT JOIN users b ON b.id = r.user_id"""

    @staticmethod
    def report_json(r) -> dict:
        return {"id": r["id"], "ts": _ms(r["ts"]), "reporter": r["reporter"], "user": r["username"],
                "game": r["game_id"], "reason": r["reason"], "text": r["text"], "status": r["status"],
                "resolvedAt": _ms(r["resolved_at"]), "resolvedBy": r["resolved_by"], "resolution": r["resolution"]}

    def reports(self, status: str | None = None, user_id: int | None = None, limit: int = 100) -> list[dict]:
        sql, args = self._REPORT_SQL + " WHERE 1=1", []
        if status:
            sql += " AND r.status = ?"
            args.append(status)
        if user_id is not None:
            sql += " AND r.user_id = ?"
            args.append(user_id)
        return [self.report_json(r) for r in self.db._all(sql + " ORDER BY r.id DESC LIMIT ?", args + [limit])]

    async def http_admin_reports(self, req: Request) -> Response:
        self.s._require_admin(req)
        status = req.query.get("status", "new")
        limit = max(1, min(200, _id(req.query.get("limit")) if req.query.get("limit") else 100))
        rows = self.reports(status if status in ("new", "resolved") else None, limit=limit)
        open_count = self.db._one("SELECT COUNT(*) FROM reports WHERE status = 'new'")[0]
        return Response.json({"reports": rows, "open": open_count})

    async def http_admin_resolve(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        report_id = _id(req.params["id"])
        row = self.db._one(self._REPORT_SQL + " WHERE r.id = ?", (report_id,))
        if row is None:
            raise HttpError(404, "жалоба не найдена", "not_found")
        if row["status"] != "new":
            return Response.json(self.report_json(row))
        note = _text(_body(req).get("note"), 300) or None
        self.db.conn.execute("UPDATE reports SET status = 'resolved', resolved_at = ?, resolved_by = ?, resolution = ? "
                             "WHERE id = ?", (time.time(), admin["username"], note, report_id))
        self.s.watch.audit(admin, "report_resolve", row["username"],
                           {"id": report_id, "reason": row["reason"], "game": row["game_id"],
                            **({"note": note} if note else {})})
        return Response.json(self.report_json(self.db._one(self._REPORT_SQL + " WHERE r.id = ?", (report_id,))))

    # ------------------------------------------------------------------ tickets

    def _add_message(self, ticket_id: int, author, text: str, from_admin: bool = False,
                     author_name: str | None = None) -> None:
        now = time.time()
        self.db.conn.execute(
            "INSERT INTO ticket_messages (ticket_id, ts, author_id, author, from_admin, text) VALUES (?,?,?,?,?,?)",
            (ticket_id, now, author["id"] if author is not None else None,
             author_name or (author["username"] if author is not None else "?"), int(from_admin), text))
        self.db.conn.execute("UPDATE tickets SET updated_at = ? WHERE id = ?", (now, ticket_id))

    def _messages_today(self, user_id: int) -> int:
        return self.db._one("SELECT COUNT(*) FROM ticket_messages WHERE author_id = ? AND from_admin = 0 AND ts > ?",
                            (user_id, time.time() - DAY))[0]

    def _ticket_json(self, t, for_admin: bool) -> dict:
        last = self.db._one("SELECT text, from_admin FROM ticket_messages WHERE ticket_id = ? ORDER BY id DESC LIMIT 1",
                            (t["id"],))
        first = self.db._one("SELECT text FROM ticket_messages WHERE ticket_id = ? ORDER BY id LIMIT 1", (t["id"],))
        data = {"id": t["id"], "kind": t["kind"], "status": t["status"], "createdAt": _ms(t["created_at"]),
                "updatedAt": _ms(t["updated_at"]), "closedAt": _ms(t["closed_at"]),
                "subject": (first["text"] if first else "")[:100],
                "last": (last["text"] if last else "")[:140], "lastFromAdmin": bool(last and last["from_admin"])}
        if for_admin:
            user = self.db.get_user(t["user_id"]) if t["user_id"] is not None else None
            data.update(user=user["username"] if user else None, closedBy=t["closed_by"], username=t["username"],
                        contact=t["contact"], waiting=bool(last and not last["from_admin"] and t["status"] == "open"))
            if t["kind"] == "password_reset":
                data["account"] = self._account_state(t["username"])
        else:
            data["unread"] = bool(t["user_unread"])
        return data

    def _account_state(self, name: str | None) -> str:
        """For the admin looking at a reset request: is there an account a link could be made for."""
        row = self.db.get_user_by_name(name or "")
        if row is None:
            return "missing"
        if row["disabled"]:
            return "disabled"
        if not row["password_hash"] or row["builtin"]:
            return "no_password"
        return "ok"

    def _thread(self, ticket_id: int, for_admin: bool) -> list[dict]:
        rows = self.db._all("SELECT * FROM ticket_messages WHERE ticket_id = ? ORDER BY id", (ticket_id,))
        # People see that the administration answered, not which administrator.
        return [{"id": m["id"], "ts": _ms(m["ts"]), "admin": bool(m["from_admin"]), "text": m["text"],
                 "author": m["author"] if for_admin or not m["from_admin"] else None} for m in rows]

    def _my_ticket(self, req: Request):
        user = self.s._require_user(req)
        row = self.db._one("SELECT * FROM tickets WHERE id = ? AND user_id = ?", (_id(req.params["id"]), user["id"]))
        if row is None:
            raise HttpError(404, "обращение не найдено", "not_found")
        return user, row

    async def http_my_tickets(self, req: Request) -> Response:
        user = self.s._require_user(req)
        rows = self.db._all("SELECT * FROM tickets WHERE user_id = ? ORDER BY updated_at DESC LIMIT 50", (user["id"],))
        return Response.json([self._ticket_json(t, False) for t in rows])

    def _check_message(self, user, body: dict) -> str:
        text = _text(body.get("text"), TICKET_TEXT_MAX + 1)
        if not text:
            raise HttpError(400, "напишите сообщение", "invalid")
        if len(text) > TICKET_TEXT_MAX:
            raise HttpError(400, "сообщение слишком длинное: до 2000 символов", "invalid")
        if self._messages_today(user["id"]) >= TICKET_MESSAGES_PER_DAY:
            raise HttpError(429, "слишком много сообщений администрации за сутки, попробуйте завтра", "rate_limited")
        return text

    async def http_new_ticket(self, req: Request) -> Response:
        user = self.s._require_user(req)
        text = self._check_message(user, _body(req))
        open_count = self.db._one("SELECT COUNT(*) FROM tickets WHERE user_id = ? AND status = 'open'",
                                  (user["id"],))[0]
        if open_count >= OPEN_TICKETS_MAX:
            raise HttpError(429, "у вас уже 3 открытых обращения: допишите в одно из них", "too_many")
        ip, _, device = self.s._visitor(req)
        now = time.time()
        ticket_id = self.db.conn.execute(
            "INSERT INTO tickets (kind, user_id, username, created_at, updated_at, ip, device) VALUES (?,?,?,?,?,?,?)",
            ("question", user["id"], user["username"], now, now, ip, device)).lastrowid
        self._add_message(ticket_id, user, text)
        row = self.db._one("SELECT * FROM tickets WHERE id = ?", (ticket_id,))
        return Response.json({**self._ticket_json(row, False), "messages": self._thread(ticket_id, False)}, 201)

    async def http_my_ticket(self, req: Request) -> Response:
        _, row = self._my_ticket(req)
        if row["user_unread"]:
            self.db.conn.execute("UPDATE tickets SET user_unread = 0 WHERE id = ?", (row["id"],))
        return Response.json({**self._ticket_json(row, False), "unread": False, "messages": self._thread(row["id"], False)})

    async def http_my_reply(self, req: Request) -> Response:
        user, row = self._my_ticket(req)
        text = self._check_message(user, _body(req))
        self._add_message(row["id"], user, text)
        # Writing again reopens a closed ticket: the conversation goes on.
        self.db.conn.execute("UPDATE tickets SET status = 'open', closed_at = NULL, closed_by = NULL, user_unread = 0 "
                             "WHERE id = ?", (row["id"],))
        row = self.db._one("SELECT * FROM tickets WHERE id = ?", (row["id"],))
        return Response.json({**self._ticket_json(row, False), "messages": self._thread(row["id"], False)})

    async def http_my_close(self, req: Request) -> Response:
        user, row = self._my_ticket(req)
        if row["status"] == "open":
            self.db.conn.execute("UPDATE tickets SET status = 'closed', closed_at = ?, closed_by = ? WHERE id = ?",
                                 (time.time(), user["username"], row["id"]))
        return Response.json({"ok": True})

    # -- the administrators' side

    def _admin_ticket(self, req: Request):
        admin = self.s._require_admin(req)
        row = self.db._one("SELECT * FROM tickets WHERE id = ?", (_id(req.params["id"]),))
        if row is None:
            raise HttpError(404, "обращение не найдено", "not_found")
        return admin, row

    async def http_admin_tickets(self, req: Request) -> Response:
        self.s._require_admin(req)
        status = req.query.get("status", "open")
        if status not in ("open", "closed"):
            status = "open"
        limit = max(1, min(100, _id(req.query.get("limit")) if req.query.get("limit") else 50))
        before = _id(req.query.get("before")) if req.query.get("before") else None
        sql, args = "SELECT * FROM tickets WHERE status = ?", [status]
        if before:
            sql += " AND updated_at < ?"
            args.append(before / 1000)
        rows = self.db._all(sql + " ORDER BY updated_at DESC LIMIT ?", args + [limit])
        counts = {r["status"]: r["n"] for r in self.db._all("SELECT status, COUNT(*) AS n FROM tickets GROUP BY status")}
        return Response.json({"tickets": [self._ticket_json(t, True) for t in rows],
                              "open": counts.get("open", 0), "closed": counts.get("closed", 0)})

    def _admin_ticket_json(self, row) -> dict:
        data = {**self._ticket_json(row, True), "messages": self._thread(row["id"], True)}
        if row["kind"] == "password_reset":
            data["links"] = self._links(ticket_id=row["id"])
        return data

    async def http_admin_ticket(self, req: Request) -> Response:
        _, row = self._admin_ticket(req)
        return Response.json(self._admin_ticket_json(row))

    async def http_admin_reply(self, req: Request) -> Response:
        admin, row = self._admin_ticket(req)
        text = _text(_body(req).get("text"), TICKET_TEXT_MAX)
        if not text:
            raise HttpError(400, "напишите сообщение", "invalid")
        self._add_message(row["id"], admin, text, from_admin=True)
        if row["user_id"] is not None:
            self.db.conn.execute("UPDATE tickets SET user_unread = 1 WHERE id = ?", (row["id"],))
            await self.s.hub.to_user(row["user_id"], {"t": "supportReply", "ticket": row["id"], "text": text[:140]})
            # Web Push "the administrator answered" goes here, for when the person is not on the site.
        self.s.watch.audit(admin, "support_reply", row["username"], {"ticket": row["id"], "text": text[:120]})
        return Response.json(self._admin_ticket_json(self.db._one("SELECT * FROM tickets WHERE id = ?", (row["id"],))))

    async def http_admin_status(self, req: Request) -> Response:
        admin, row = self._admin_ticket(req)
        status = _body(req).get("status")
        if status not in ("open", "closed"):
            raise HttpError(400, "неизвестное состояние", "invalid")
        if status != row["status"]:
            closed = status == "closed"
            self.db.conn.execute("UPDATE tickets SET status = ?, closed_at = ?, closed_by = ? WHERE id = ?",
                                 (status, time.time() if closed else None, admin["username"] if closed else None,
                                  row["id"]))
            self.s.watch.audit(admin, "support_close" if closed else "support_reopen", row["username"],
                               {"ticket": row["id"]})
        return Response.json(self._admin_ticket_json(self.db._one("SELECT * FROM tickets WHERE id = ?", (row["id"],))))

    # ------------------------------------------------------------------ password reset

    async def http_reset_request(self, req: Request) -> Response:
        """"Forgot my password": a ticket for the administrators. The answer is the same whether or not the
        name exists, and nothing is looked up here, so neither the answer nor its timing tells."""
        if not self.s._same_origin(req):
            raise HttpError(403, "cross-origin request", "forbidden")
        body = _body(req)
        name = _text(body.get("username"), RESET_NAME_MAX)
        contact = _text(body.get("contact"), RESET_CONTACT_MAX)
        if not name or not contact:
            raise HttpError(400, "укажите имя и как с вами связаться", "invalid")
        ip, _, device = self.s._visitor(req)
        key = client_key(ip, device)
        if len(self._reset_requests.events) > 5000:
            self._reset_requests.prune()
        if not self._reset_requests.allow(key, RESET_REQUESTS_ANONYMOUS if key == "anonymous" else None):
            raise HttpError(429, "слишком много запросов, попробуйте позже", "rate_limited")
        existing = self.db._one("SELECT * FROM tickets WHERE kind = 'password_reset' AND status = 'open' "
                                "AND username = ? COLLATE NOCASE ORDER BY id DESC LIMIT 1", (name,))
        if existing is not None:
            ticket_id = existing["id"]
            self.db.conn.execute("UPDATE tickets SET contact = ?, ip = ?, device = ? WHERE id = ?",
                                 (contact, ip, device, ticket_id))
        else:
            open_resets = self.db._one("SELECT COUNT(*) FROM tickets WHERE kind = 'password_reset' AND status = 'open'")[0]
            if open_resets >= OPEN_RESET_TICKETS_MAX:
                raise HttpError(429, "слишком много запросов, попробуйте позже", "rate_limited")
            now = time.time()
            ticket_id = self.db.conn.execute(
                "INSERT INTO tickets (kind, username, contact, created_at, updated_at, ip, device) VALUES (?,?,?,?,?,?,?)",
                ("password_reset", name, contact, now, now, ip, device)).lastrowid
        self._add_message(ticket_id, None, contact, author_name=name)
        self.s.watch.record("password_reset_request", None, ip, req.header("user-agent"), username=name,
                            device=device, data={"ticket": ticket_id})
        return Response.json({"ok": True}, 201)

    def _links(self, user_id: int | None = None, ticket_id: int | None = None) -> list[dict]:
        col, value = ("user_id", user_id) if user_id is not None else ("ticket_id", ticket_id)
        rows = self.db._all(f"SELECT p.*, u.username FROM password_resets p LEFT JOIN users u ON u.id = p.user_id "
                            f"WHERE p.{col} = ? ORDER BY p.id DESC LIMIT 10", (value,))
        now = time.time()
        return [{"id": p["id"], "user": p["username"], "createdAt": _ms(p["created_at"]),
                 "expiresAt": _ms(p["expires_at"]), "usedAt": _ms(p["used_at"]), "admin": p["admin_name"],
                 "active": p["used_at"] is None and p["expires_at"] > now} for p in rows]

    @staticmethod
    def _can_reset(row) -> bool:
        return bool(row is not None and not row["disabled"] and row["password_hash"] and not row["builtin"])

    async def http_admin_reset_link(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        row = self.s._get_user_or_404(req.params["name"])
        if not self._can_reset(row):
            raise HttpError(400, "для заблокированного аккаунта или бота без пароля ссылку сделать нельзя", "invalid")
        ticket_id = _body(req).get("ticket")
        ticket = None
        if ticket_id is not None:
            ticket = self.db._one("SELECT * FROM tickets WHERE id = ?", (_id(ticket_id),))
            if ticket is None:
                raise HttpError(404, "обращение не найдено", "not_found")
        token = auth.new_token()
        now = time.time()
        with self.db.transaction():
            # Only the newest link works: an older one that was passed on and not used is no longer valid.
            self.db.conn.execute("DELETE FROM password_resets WHERE user_id = ? AND used_at IS NULL", (row["id"],))
            link_id = self.db.conn.execute(
                "INSERT INTO password_resets (token_hash, user_id, ticket_id, created_at, expires_at, admin_id, admin_name) "
                "VALUES (?,?,?,?,?,?,?)", (auth.token_hash(token), row["id"], ticket["id"] if ticket else None, now,
                                           now + RESET_LINK_TTL, admin["id"], admin["username"])).lastrowid
        self.s.watch.audit(admin, "password_reset_link", row["username"],
                           {"link": link_id, **({"ticket": ticket["id"]} if ticket else {})})
        path = f"/#/reset/{token}"
        public = (self.s.config.public_url or "").rstrip("/")
        return Response.json({"path": path, "url": public + path if public else None, "user": row["username"],
                              "expiresAt": _ms(now + RESET_LINK_TTL)}, 201)

    def _valid_link(self, token) -> tuple:
        if not isinstance(token, str) or not 20 <= len(token) <= 100:
            raise HttpError(404, "ссылка недействительна или устарела", "invalid_link")
        link = self.db._one("SELECT * FROM password_resets WHERE token_hash = ?", (auth.token_hash(token),))
        user = self.db.get_user(link["user_id"]) if link is not None else None
        if link is None or link["used_at"] is not None or link["expires_at"] < time.time() or not self._can_reset(user):
            raise HttpError(404, "ссылка недействительна или устарела", "invalid_link")
        return link, user

    async def http_reset_check(self, req: Request) -> Response:
        if not self.s._same_origin(req):
            raise HttpError(403, "cross-origin request", "forbidden")
        self.s._rate_limit_login(req)
        _, user = self._valid_link(_body(req).get("token"))
        return Response.json({"user": user["username"]})

    async def http_reset_use(self, req: Request) -> Response:
        if not self.s._same_origin(req):
            raise HttpError(403, "cross-origin request", "forbidden")
        self.s._rate_limit_login(req)
        body = _body(req)
        link, user = self._valid_link(body.get("token"))
        password = body.get("password")
        error = auth.validate_password(password)
        if error:
            raise HttpError(400, error, "invalid")
        password_hash = await asyncio.to_thread(auth.hash_password, password)
        now = time.time()
        with self.db.transaction():
            # Marked used in the same step that checks it, so two requests with one link cannot both pass.
            used = self.db.conn.execute("UPDATE password_resets SET used_at = ? WHERE id = ? AND used_at IS NULL "
                                        "AND expires_at > ?", (now, link["id"], now)).rowcount
            if used:
                self.db.conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user["id"]))
                self.db.conn.execute("DELETE FROM tokens WHERE user_id = ?", (user["id"],))
                self.db.conn.execute("DELETE FROM password_resets WHERE user_id = ? AND used_at IS NULL", (user["id"],))
        if not used:
            raise HttpError(404, "ссылка недействительна или устарела", "invalid_link")
        for conn in list(self.s.hub.users.get(user["id"], ())):
            await conn.ws.close()
        self.s._login_failures.pop(user["username"].lower(), None)
        if link["ticket_id"] is not None:
            self.db.conn.execute("UPDATE tickets SET status = 'closed', closed_at = ?, closed_by = ? "
                                 "WHERE id = ? AND status = 'open'", (now, link["admin_name"], link["ticket_id"]))
        ip, ua, device = self.s._visitor(req)
        self.db.add_audit(link["admin_id"], link["admin_name"], "password_reset_used", user["username"],
                          {"link": link["id"]})
        self.s.watch.record("password_reset", user, ip, ua, device=device, data={"by": link["admin_name"]})
        return self.s._session_response(self.db.get_user(user["id"]), req)

    # ------------------------------------------------------------------ dossier

    def dossier(self, row) -> dict:
        """What the person's dossier shows from here: reports about them, their tickets, reset links."""
        user_id = row["id"]
        tickets = self.db._all("SELECT * FROM tickets WHERE user_id = ? OR (kind = 'password_reset' AND username = ? "
                               "COLLATE NOCASE) ORDER BY updated_at DESC LIMIT 20", (user_id, row["username"]))
        filed = self.db._one("SELECT COUNT(*) FROM reports WHERE reporter_id = ?", (user_id,))[0]
        return {"reports": self.reports(user_id=user_id, limit=30), "filed": filed,
                "tickets": [self._ticket_json(t, True) for t in tickets],
                "links": self._links(user_id=user_id), "canReset": self._can_reset(row)}
