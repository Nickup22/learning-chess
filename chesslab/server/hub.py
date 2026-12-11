"""WebSocket connections, rooms and fan-out."""

from __future__ import annotations

import asyncio
import itertools
import json
import time
from collections import defaultdict

from ..net.websocket import ConnectionClosed, WebSocket

_ids = itertools.count(1)


class Conn:
    def __init__(self, ws: WebSocket, ip: str, user=None, ua: str = "", device: str | None = None):
        self.id = next(_ids)
        self.ws = ws
        self.ip = ip
        self.ua = ua
        self.device = device             # signed device id from the cookie (server/identity.py)
        self.connected_at = time.time()
        self.last_active = self.connected_at
        self.user = user                 # sqlite Row or None
        self.rooms: set[str] = set()
        self.analysis_task: asyncio.Task | None = None
        self.analysis_engine = None
        self._windows: dict[str, list] = {}  # bucket -> [window start, count]

    @property
    def user_id(self) -> int | None:
        return self.user["id"] if self.user is not None else None

    @property
    def username(self) -> str | None:
        return self.user["username"] if self.user is not None else None

    def allow_message(self, bucket: str = "msg", limit: int = 60, window: float = 10.0) -> bool:
        """Fixed-window rate limit per connection and bucket."""
        now = time.monotonic()
        state = self._windows.setdefault(bucket, [now, 0])
        if now - state[0] > window:
            state[0], state[1] = now, 0
        state[1] += 1
        return state[1] <= limit

    async def send_raw(self, data: str) -> None:
        if self.ws.closed:
            return
        try:
            await asyncio.wait_for(self.ws.send(data), 10)
        except (ConnectionClosed, asyncio.TimeoutError, OSError):
            pass

    async def send(self, msg: dict) -> None:
        await self.send_raw(json.dumps(msg, ensure_ascii=False, separators=(",", ":")))


class Hub:
    def __init__(self):
        self.conns: set[Conn] = set()
        self.rooms: dict[str, set[Conn]] = defaultdict(set)
        self.users: dict[int, set[Conn]] = defaultdict(set)

    def add(self, conn: Conn) -> None:
        self.conns.add(conn)
        if conn.user_id is not None:
            self.users[conn.user_id].add(conn)

    def set_user(self, conn: Conn, user) -> None:
        if conn.user_id is not None:
            self.users[conn.user_id].discard(conn)
        conn.user = user
        if user is not None:
            self.users[user["id"]].add(conn)

    def remove(self, conn: Conn) -> None:
        self.conns.discard(conn)
        for room in list(conn.rooms):
            self.leave(conn, room)
        if conn.user_id is not None:
            group = self.users.get(conn.user_id)
            if group is not None:
                group.discard(conn)
                if not group:
                    del self.users[conn.user_id]

    def join(self, conn: Conn, room: str) -> None:
        self.rooms[room].add(conn)
        conn.rooms.add(room)

    def leave(self, conn: Conn, room: str) -> None:
        group = self.rooms.get(room)
        if group is not None:
            group.discard(conn)
            if not group:
                del self.rooms[room]
        conn.rooms.discard(room)

    def join_user(self, user_id: int, room: str) -> None:
        for conn in list(self.users.get(user_id, ())):
            self.join(conn, room)

    def is_online(self, user_id: int) -> bool:
        return bool(self.users.get(user_id))

    def online_count(self) -> int:
        return len(self.users)

    def people_online(self) -> int:
        """Signed-in people with the site open now, bots left out."""
        n = 0
        for conns in self.users.values():
            conn = next(iter(conns), None)
            if conn is not None and conn.user is not None and not conn.user["is_bot"]:
                n += 1
        return n

    async def _emit(self, conns, msg: dict) -> None:
        if not conns:
            return
        data = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
        await asyncio.gather(*(c.send_raw(data) for c in list(conns)))

    async def to_room(self, room: str, msg: dict) -> None:
        await self._emit(self.rooms.get(room, ()), msg)

    async def to_user(self, user_id: int, msg: dict) -> None:
        await self._emit(self.users.get(user_id, ()), msg)

    async def to_all(self, msg: dict) -> None:
        await self._emit(self.conns, msg)
