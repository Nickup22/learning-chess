"""Announcements: notices administrators post, one text per language. Each person sees one full screen,
once, when opening the site, and only if their account existed before it was published."""

from __future__ import annotations

import json
import re
import time

from ..net.http import HttpError, Request, Response

LANGS = ("en", "sr", "ru")
LEVELS = ("info", "warning")
MAX_LIVE = 5
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _ms(ts):
    return int(ts * 1000) if ts else None


class Announcements:
    def __init__(self, server):
        self.s = server
        self.db = server.db

    def register(self, router) -> None:
        router.add("POST", "/api/announcements/{id}/seen", self.http_seen)
        router.add("GET", "/api/admin/announcements", self.http_all)
        router.add("POST", "/api/admin/announcements", self.http_create)
        router.add("POST", "/api/admin/announcements/{id}", self.http_toggle)
        router.add("DELETE", "/api/admin/announcements/{id}", self.http_delete)

    def _json(self, row) -> dict:
        try:
            texts = json.loads(row["texts"])
        except ValueError:
            texts = {}
        expires = row["expires_at"]
        seen, meant = self.db.announcement_reach(row["id"], row["created_at"])
        return {"seen": seen, "audience": meant, "id": row["id"], "texts": texts, "level": row["level"], "admin": row["admin_name"],
                "createdAt": _ms(row["created_at"]), "expiresAt": _ms(expires), "active": bool(row["active"]),
                "expired": bool(expires and expires < time.time())}

    def pending(self, user) -> list[dict]:
        """What this person has yet to see (nothing for guests and bots)."""
        if user is None or user["is_bot"]:
            return []
        return [self._json(r) for r in self.db.announcements_for(user["id"], user["created_at"])]

    async def _broadcast(self) -> None:
        """Everyone online gets their own current list: new ones appear, switched-off ones go away."""
        hub = self.s.hub
        for uid in list(hub.users):
            await hub.to_user(uid, {"t": "announcements", "items": self.pending(self.db.get_user(uid))})

    async def http_seen(self, req: Request) -> Response:
        user = self.s._require_user(req)
        try:
            self.db.mark_announcement_seen(int(req.params["id"]), user["id"])
        except ValueError:
            raise HttpError(404, "объявление не найдено", "not_found") from None
        return Response.json({"ok": True})

    async def http_all(self, req: Request) -> Response:
        self.s._require_admin(req)
        return Response.json([self._json(r) for r in self.db.announcements()])

    async def http_create(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        body = req.json()
        raw = body.get("texts") if isinstance(body.get("texts"), dict) else {}
        texts = {}
        for lang in LANGS:
            value = raw.get(lang)
            text = CONTROL_CHARS.sub("", value).strip()[:500] if isinstance(value, str) else ""
            if text:
                texts[lang] = text
        if not texts:
            raise HttpError(400, "введите текст объявления", "invalid")
        level = body.get("level") if body.get("level") in LEVELS else "info"
        try:
            hours = float(body.get("hours") or 0)
        except (TypeError, ValueError):
            hours = 0
        expires = time.time() + min(hours, 24 * 365) * 3600 if hours > 0 else None
        if len(self.db.announcements(live_only=True, limit=MAX_LIVE + 1)) >= MAX_LIVE:
            raise HttpError(400, "уже опубликовано 5 объявлений: снимите одно из них", "too_many")
        new_id = self.db.add_announcement(admin["username"], texts, level, expires)
        self.s.watch.audit(admin, "announce", None, {"id": new_id, "text": next(iter(texts.values()))[:120]})
        await self._broadcast()
        return Response.json(self._json(self.db.get_announcement(new_id)), 201)

    def _row(self, req: Request):
        try:
            row = self.db.get_announcement(int(req.params["id"]))
        except ValueError:
            row = None
        if row is None:
            raise HttpError(404, "объявление не найдено", "not_found")
        return row

    async def http_toggle(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        row = self._row(req)
        active = bool(req.json().get("active"))
        self.db.set_announcement_active(row["id"], active)
        self.s.watch.audit(admin, "announce_on" if active else "announce_off", None, {"id": row["id"]})
        await self._broadcast()
        return Response.json(self._json(self.db.get_announcement(row["id"])))

    async def http_delete(self, req: Request) -> Response:
        admin = self.s._require_admin(req)
        row = self._row(req)
        self.db.delete_announcement(row["id"])
        self.s.watch.audit(admin, "announce_delete", None, {"id": row["id"]})
        await self._broadcast()
        return Response.json({"ok": True})
