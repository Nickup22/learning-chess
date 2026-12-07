"""WebSocket protocol (RFC 6455) on asyncio streams: server side and a small client.

No extensions (permessage-deflate) - plain text and binary messages, fragmentation,
ping/pong and the closing handshake.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import ssl
import struct
from urllib.parse import urlsplit

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA


class WebSocketError(Exception):
    pass


class ConnectionClosed(WebSocketError):
    def __init__(self, code: int = 1006, reason: str = ""):
        super().__init__(f"connection closed ({code}) {reason}".strip())
        self.code = code
        self.reason = reason


def accept_key(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def _apply_mask(data: bytes, mask: bytes) -> bytes:
    if not data:
        return data
    n = len(data)
    repeated = (mask * (n // 4 + 1))[:n]
    return (int.from_bytes(data, "big") ^ int.from_bytes(repeated, "big")).to_bytes(n, "big")


class WebSocket:
    """A connected WebSocket. Use recv()/send(); recv() returns None once closed."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, *,
                 client: bool = False, max_size: int = 1 << 20):
        self.reader = reader
        self.writer = writer
        self.client = client
        self.max_size = max_size
        self.closed = False
        self.close_code: int | None = None
        self._send_lock = asyncio.Lock()
        self._close_sent = False

    @property
    def remote_address(self):
        return self.writer.get_extra_info("peername")

    async def _read_frame(self):
        head = await self.reader.readexactly(2)
        b1, b2 = head[0], head[1]
        fin = bool(b1 & 0x80)
        if b1 & 0x70:
            raise WebSocketError("reserved bits set (no extensions negotiated)")
        opcode = b1 & 0x0F
        masked = bool(b2 & 0x80)
        length = b2 & 0x7F
        if length == 126:
            length = struct.unpack("!H", await self.reader.readexactly(2))[0]
        elif length == 127:
            length = struct.unpack("!Q", await self.reader.readexactly(8))[0]
        if masked == self.client:
            raise WebSocketError("bad masking: clients must mask frames, servers must not")
        if opcode >= 0x8 and (length > 125 or not fin):
            raise WebSocketError("bad control frame")
        if length > self.max_size:
            raise ConnectionClosed(1009, "message too big")
        mask = await self.reader.readexactly(4) if masked else b""
        payload = await self.reader.readexactly(length)
        if masked:
            payload = _apply_mask(payload, mask)
        return fin, opcode, payload

    async def recv(self):
        """Next text (str) or binary (bytes) message; None when the connection closes."""
        if self.closed:
            return None
        fragments: list[bytes] = []
        message_op = None
        size = 0
        try:
            while True:
                fin, opcode, payload = await self._read_frame()
                if opcode == OP_PING:
                    await self._send_frame(OP_PONG, payload)
                    continue
                if opcode == OP_PONG:
                    continue
                if opcode == OP_CLOSE:
                    code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else 1005
                    if not self._close_sent:
                        await self._send_close(1000 if code == 1005 else code)
                    self._finish(code)
                    return None
                if opcode in (OP_TEXT, OP_BINARY):
                    if message_op is not None:
                        raise WebSocketError("new message before previous one finished")
                    message_op = opcode
                elif opcode == OP_CONT:
                    if message_op is None:
                        raise WebSocketError("continuation without a message")
                else:
                    raise WebSocketError(f"unknown opcode {opcode}")
                size += len(payload)
                if size > self.max_size:
                    raise ConnectionClosed(1009, "message too big")
                fragments.append(payload)
                if fin:
                    data = b"".join(fragments)
                    if message_op == OP_TEXT:
                        try:
                            return data.decode("utf-8")
                        except UnicodeDecodeError:
                            raise ConnectionClosed(1007, "invalid utf-8") from None
                    return data
        except ConnectionClosed as exc:
            await self._fail(exc.code, exc.reason)
            return None
        except WebSocketError as exc:
            await self._fail(1002, str(exc)[:100])
            return None
        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            self._finish(1006)
            return None

    async def recv_json(self):
        """Next message parsed as JSON (None when closed). Raises ValueError on bad JSON."""
        while True:
            msg = await self.recv()
            if msg is None:
                return None
            if isinstance(msg, bytes):
                msg = msg.decode("utf-8", "replace")
            return json.loads(msg)

    async def _send_frame(self, opcode: int, payload: bytes) -> None:
        header = bytearray([0x80 | opcode])
        mask_bit = 0x80 if self.client else 0
        n = len(payload)
        if n < 126:
            header.append(mask_bit | n)
        elif n < 1 << 16:
            header.append(mask_bit | 126)
            header += struct.pack("!H", n)
        else:
            header.append(mask_bit | 127)
            header += struct.pack("!Q", n)
        if self.client:
            mask = os.urandom(4)
            header += mask
            payload = _apply_mask(payload, mask)
        async with self._send_lock:
            self.writer.write(bytes(header) + payload)
            await self.writer.drain()

    async def send(self, data) -> None:
        if self.closed:
            raise ConnectionClosed(self.close_code or 1006)
        try:
            if isinstance(data, str):
                await self._send_frame(OP_TEXT, data.encode("utf-8"))
            else:
                await self._send_frame(OP_BINARY, bytes(data))
        except (ConnectionError, OSError) as exc:
            self._finish(1006)
            raise ConnectionClosed(1006, str(exc)) from exc

    async def send_json(self, obj) -> None:
        await self.send(json.dumps(obj, separators=(",", ":"), ensure_ascii=False))

    async def ping(self, data: bytes = b"") -> None:
        if not self.closed:
            await self._send_frame(OP_PING, data)

    async def _send_close(self, code: int, reason: str = "") -> None:
        self._close_sent = True
        try:
            await self._send_frame(OP_CLOSE, struct.pack("!H", code) + reason.encode()[:120])
        except (ConnectionError, OSError):
            pass

    async def _fail(self, code: int, reason: str = "") -> None:
        if not self._close_sent and not self.closed:
            await self._send_close(code, reason)
        self._finish(code)

    def _finish(self, code: int) -> None:
        if not self.closed:
            self.closed = True
            self.close_code = code
            try:
                self.writer.close()
            except Exception:  # noqa: BLE001 - transport may already be gone
                pass

    async def close(self, code: int = 1000, reason: str = "") -> None:
        if self.closed:
            return
        if not self._close_sent:
            await self._send_close(code, reason)
        # Give the peer a moment to answer the close frame.
        try:
            await asyncio.wait_for(self._drain_until_close(), 2)
        except (asyncio.TimeoutError, Exception):  # noqa: BLE001
            pass
        self._finish(code)

    async def _drain_until_close(self) -> None:
        while True:
            _, opcode, _ = await self._read_frame()
            if opcode == OP_CLOSE:
                return


# -- client -------------------------------------------------------------------

async def connect(url: str, headers: dict | None = None, max_size: int = 1 << 22,
                  timeout: float = 15.0) -> WebSocket:
    """Open a client connection to ws:// or wss:// URL."""
    parts = urlsplit(url)
    if parts.scheme not in ("ws", "wss", "http", "https"):
        raise WebSocketError(f"unsupported URL scheme: {parts.scheme}")
    secure = parts.scheme in ("wss", "https")
    host = parts.hostname or "localhost"
    port = parts.port or (443 if secure else 80)
    path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    ctx = ssl.create_default_context() if secure else None
    reader, writer = await asyncio.wait_for(
        asyncio.open_connection(host, port, ssl=ctx, limit=max_size + 1024), timeout)
    key = base64.b64encode(os.urandom(16)).decode()
    host_header = host if parts.port is None else f"{host}:{port}"
    lines = [f"GET {path} HTTP/1.1", f"Host: {host_header}", "Upgrade: websocket", "Connection: Upgrade",
             f"Sec-WebSocket-Key: {key}", "Sec-WebSocket-Version: 13"]
    for name, value in (headers or {}).items():
        lines.append(f"{name}: {value}")
    writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
    await writer.drain()
    raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout)
    head = raw.decode("latin-1").split("\r\n")
    status = head[0].split(" ", 2)
    if len(status) < 2 or status[1] != "101":
        writer.close()
        raise WebSocketError(f"handshake failed: {head[0]}")
    resp_headers = {}
    for line in head[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            resp_headers[k.strip().lower()] = v.strip()
    if resp_headers.get("sec-websocket-accept") != accept_key(key):
        writer.close()
        raise WebSocketError("handshake failed: bad Sec-WebSocket-Accept")
    return WebSocket(reader, writer, client=True, max_size=max_size)
