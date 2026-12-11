"""Challenge links: a player makes a link with the game's settings and sends it to a friend anywhere
(a messenger, a text). Whoever opens it and presses "Принять" starts that game with the sender at once.

A link is one random token in the address (/c/<token>). It lets the holder do one thing, start one game
with the sender, so it is kept in the database as is (the sender can copy it again from the list) and
lives in the database rather than in memory so that it survives a restart. A link is used once and runs
out after LINK_TTL. Closed links stay for KEEP_CLOSED, so that a late visitor reads "already used" instead
of "not found", and are then deleted when someone creates a new link (no timer, no extra writes).
"""

from __future__ import annotations

import logging
import re
import time

from ..net.http import HttpError, Request, Response
from ..rating import PROVISIONAL_RD
from . import auth
from .game import GameError, TimeControl
from .identity import SlidingLimit
from .lobby import assign_colors

log = logging.getLogger("chesslab.invites")

LINK_TTL = 24 * 3600            # an unused link runs out after a day
KEEP_CLOSED = 7 * 24 * 3600     # used, cancelled and expired links are deleted after this
MAX_OPEN_LINKS = 5              # open links one account may have at a time
LINKS_PER_HOUR = 20             # new links one account may make per hour
TOKEN_LENGTH = 16               # 62^16, about 95 bits: unguessable, still a short address
TOKEN_RE = re.compile(r"^[A-Za-z0-9]{%d}$" % TOKEN_LENGTH)
COLORS = ("random", "white", "black")

NOT_FOUND = "ссылка не найдена: возможно, она устарела"


def _ms(ts):
    return int(ts * 1000) if ts else None


class Invites:
    def __init__(self, server):
        self.s = server
        self.db = server.db
        self._created = SlidingLimit(LINKS_PER_HOUR, 3600)

    def register(self, router) -> None:
        router.add("GET", "/c/{token}", self.http_open)
        router.add("GET", "/api/invites", self.http_list)
        router.add("POST", "/api/invites", self.http_create)
        router.add("GET", "/api/invites/{token}", self.http_get)
        router.add("POST", "/api/invites/{token}/accept", self.http_accept)
        router.add("DELETE", "/api/invites/{token}", self.http_cancel)

    # -- helpers ----------------------------------------------------------------------

    @staticmethod
    def _tc(row) -> TimeControl | None:
        if row["base"] is None:
            return None
        return TimeControl(row["base"], row["inc"], row["days"] or 0)

    @staticmethod
    def state(row, now: float | None = None) -> str:
        if row["status"] != "open":
            return row["status"]
        return "expired" if row["expires_at"] <= (now or time.time()) else "open"

    def _json(self, row, viewer=None) -> dict:
        tc = self._tc(row)
        sender = self.db.get_user(row["user_id"])
        perf = tc.perf if tc else "correspondence"
        rating = self.db.get_rating(sender["id"], perf) if sender else None
        data = {"token": row["token"], "path": f"/c/{row['token']}", "tc": tc.to_json() if tc else None,
                "rated": bool(row["rated"]), "color": row["color"], "state": self.state(row),
                "createdAt": _ms(row["created_at"]), "expiresAt": _ms(row["expires_at"]),
                "from": {"id": sender["id"], "name": sender["username"], "title": sender["title"],
                         "avatar": int(sender["avatar_at"]) if sender["avatar_at"] else None,
                         "rating": round(rating["rating"]), "provisional": rating["rd"] > PROVISIONAL_RD} if sender else None,
                "mine": viewer is not None and viewer["id"] == row["user_id"]}
        # Whoever played the game by this link can find it again from the link.
        if row["game_id"] and viewer is not None and viewer["id"] in (row["user_id"], row["used_by"]):
            data["game"] = row["game_id"]
        return data

    def _row(self, token: str):
        row = self.db.get_invite(token) if TOKEN_RE.match(token or "") else None
        if row is None:
            raise HttpError(404, NOT_FOUND, "not_found")
        return row

    # -- routes -----------------------------------------------------------------------

    async def http_open(self, req: Request) -> Response:
        """The address friends get: into the site's hash router, like /game/<id> and /@/<name>."""
        token = req.params["token"]
        # A mangled link still lands on the page, which then says that the link was not found.
        return Response.redirect(f"/#/c/{token if TOKEN_RE.match(token) else '0'}")

    async def http_list(self, req: Request) -> Response:
        user = self.s._require_user(req)
        now = time.time()
        rows = [r for r in self.db.user_invites(user["id"]) if self.state(r, now) == "open"]
        return Response.json([self._json(r, user) for r in rows])

    async def http_create(self, req: Request) -> Response:
        user = self.s._require_user(req)
        if user["is_bot"]:
            raise HttpError(403, "ссылки-вызовы только для людей", "bot_forbidden")
        body = req.json() if req.body else {}
        if not isinstance(body, dict):
            raise HttpError(400, "bad request", "bad_request")
        try:
            tc = TimeControl.parse(body.get("tc"))
        except GameError as exc:
            raise HttpError(400, exc.message, exc.code) from None
        rated = bool(body.get("rated")) and tc is not None
        color = body.get("color") if body.get("color") in COLORS else "random"
        if rated:
            try:
                self.s.fairplay.check(user)
            except GameError as exc:
                raise HttpError(403, exc.message, exc.code) from None
        now = time.time()
        if sum(1 for r in self.db.user_invites(user["id"]) if self.state(r, now) == "open") >= MAX_OPEN_LINKS:
            raise HttpError(400, "слишком много открытых ссылок: отмените ненужные", "too_many_links")
        self._created.prune()
        if not self._created.allow(str(user["id"])):
            raise HttpError(429, "слишком много ссылок, подождите немного", "rate_limited")
        self.db.prune_invites(now - KEEP_CLOSED)
        while True:
            token = auth.new_id(TOKEN_LENGTH)
            if self.db.get_invite(token) is None:
                break
        self.db.add_invite(token, user["id"], now, now + LINK_TTL, tc.base if tc else None,
                           tc.inc if tc else None, rated, color, tc.days if tc else None)
        return Response.json(self._json(self.db.get_invite(token), user), 201)

    async def http_get(self, req: Request) -> Response:
        """Who invites and to what. Open to visitors who are not signed in: they see it before signing up."""
        viewer, _ = self.s.request_user(req)
        return Response.json(self._json(self._row(req.params["token"]), viewer))

    async def http_cancel(self, req: Request) -> Response:
        user = self.s._require_user(req)
        row = self._row(req.params["token"])
        if row["user_id"] != user["id"]:
            raise HttpError(404, NOT_FOUND, "not_found")
        if row["status"] == "open":
            self.db.close_invite(row["token"], "canceled")
        return Response.json({"ok": True})

    async def http_accept(self, req: Request) -> Response:
        user = self.s._require_user(req)
        row = self._row(req.params["token"])
        try:
            game = await self.accept(user, row)
        except GameError as exc:
            status = {"not_found": 404, "link_closed": 410, "matchmaking_banned": 403,
                      "opponent_matchmaking_banned": 403}.get(exc.code, 400)
            raise HttpError(status, exc.message, exc.code) from None
        return Response.json({"game": game.id})

    # -- accepting ----------------------------------------------------------------------

    async def accept(self, user, row):
        state = self.state(row)
        if state == "used":
            raise GameError("link_closed", "по этой ссылке уже начали партию")
        if state == "canceled":
            raise GameError("link_closed", "приглашение отменено")
        if state == "expired":
            raise GameError("link_closed", "срок действия ссылки истёк, попросите новую")
        if row["user_id"] == user["id"]:
            raise GameError("own_link", "это ваша ссылка: отправьте её другу")
        if user["is_bot"]:
            raise GameError("bot_forbidden", "ссылки-вызовы только для людей")
        sender = self.db.get_user(row["user_id"])
        if sender is None or sender["disabled"]:
            raise GameError("link_closed", "приглашение больше не действует")
        tc = self._tc(row)
        rated = bool(row["rated"]) and tc is not None
        if rated:
            self.s.fairplay.check(user)
            if self.s.fairplay.active_ban(sender["id"]) is not None:
                raise GameError("opponent_matchmaking_banned", "этот игрок сейчас не может играть на рейтинг")
        # Claim the link first: two friends pressing at the same moment get one game, not two.
        if not self.db.claim_invite(row["token"], user["id"], time.time()):
            raise GameError("link_closed", "по этой ссылке уже начали партию")
        sender_white = assign_colors(row["color"], "random")
        white, black = (sender, user) if sender_white else (user, sender)
        try:
            game = await self.s.create_game(white, black, tc, rated)
        except Exception:
            self.db.reopen_invite(row["token"])
            raise
        self.db.set_invite_game(row["token"], game.id)
        # The sender gets gameStart over the WebSocket when online; the game waits for them otherwise.
        # Notification hook: tell an offline sender "your friend accepted" here (push notifications).
        log.info("challenge link of %s accepted by %s: game %s", sender["username"], user["username"], game.id)
        return game
