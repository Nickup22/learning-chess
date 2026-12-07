"""Small async clients used by the network and server tests (no blocking calls inside the event loop)."""

from __future__ import annotations

import asyncio
import json

from chesslab.net.websocket import connect


class HttpResult:
    def __init__(self, status: int, headers: dict, body: bytes):
        self.status = status
        self.headers = headers  # lower-case name -> list of values
        self.body = body

    def header(self, name: str) -> str | None:
        values = self.headers.get(name.lower())
        return values[0] if values else None

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")

    def json(self):
        return json.loads(self.body)


async def http(port: int, method: str, path: str, body=None, token: str | None = None,
               headers: dict | None = None, raw: bytes | None = None) -> HttpResult:
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        hdrs = {"Host": f"127.0.0.1:{port}", "Connection": "close"}
        payload = b""
        if raw is not None:
            payload = raw
        elif body is not None:
            payload = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        if payload or method in ("POST", "PUT", "DELETE"):
            hdrs["Content-Length"] = str(len(payload))
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        hdrs.update(headers or {})
        head = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
        writer.write(head.encode() + payload)
        await writer.drain()
        data = await asyncio.wait_for(reader.read(), 30)
    finally:
        writer.close()
    head, _, rest = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split()[1])
    headers: dict[str, list[str]] = {}
    for line in lines[1:]:
        name, _, value = line.partition(":")
        headers.setdefault(name.strip().lower(), []).append(value.strip())
    length = headers.get("content-length")
    if length:
        rest = rest[:int(length[0])]
    return HttpResult(status, headers, rest)


class WsClient:
    """A WebSocket client that buffers incoming messages so tests can wait for specific ones."""

    def __init__(self, ws):
        self.ws = ws
        self.inbox: list[dict] = []
        self._event = asyncio.Event()
        self._reader = asyncio.create_task(self._read())
        self._next_id = 1

    @classmethod
    async def open(cls, port: int, token: str | None = None, headers: dict | None = None) -> "WsClient":
        hdrs = dict(headers or {})
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        return cls(await connect(f"ws://127.0.0.1:{port}/ws", hdrs))

    async def _read(self) -> None:
        try:
            while True:
                msg = await self.ws.recv_json()
                if msg is None:
                    break
                self.inbox.append(msg)
                self._event.set()
        except Exception:  # noqa: BLE001 - connection closed under us
            pass
        self._event.set()

    async def send(self, msg: dict) -> None:
        await self.ws.send_json(msg)

    async def request(self, msg: dict, timeout: float = 10.0) -> dict:
        ref = self._next_id
        self._next_id += 1
        await self.send({**msg, "id": ref})
        return await self.expect(None, timeout, lambda m: m.get("re") == ref)

    async def expect(self, t: str | None, timeout: float = 10.0, pred=None) -> dict:
        """Wait for (and consume) the first message of type t matching pred."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            for i, msg in enumerate(self.inbox):
                if (t is None or msg.get("t") == t) and (pred is None or pred(msg)):
                    return self.inbox.pop(i)
            if self._reader.done():
                raise AssertionError(f"connection closed while waiting for {t!r}; inbox: {self.inbox}")
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise AssertionError(f"timed out waiting for {t!r}; inbox: {self.inbox}")
            self._event.clear()
            try:
                await asyncio.wait_for(self._event.wait(), remaining)
            except asyncio.TimeoutError:
                pass

    async def close(self) -> None:
        await self.ws.close()
        self._reader.cancel()
        await asyncio.gather(self._reader, return_exceptions=True)
