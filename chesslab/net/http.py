"""A small HTTP/1.1 server on asyncio with routing, cookies, static files and WebSocket upgrade."""

from __future__ import annotations

import asyncio
import email.utils
import hashlib
import json
import logging
import mimetypes
import os
import re
import time
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from urllib.parse import parse_qsl, quote, unquote, urlsplit

from . import proxy
from .websocket import WebSocket, accept_key

log = logging.getLogger("chesslab.http")

MAX_HEADER_BYTES = 32 * 1024
KEEPALIVE_TIMEOUT = 30.0

SECURITY_HEADERS = [
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "same-origin"),
    ("X-Frame-Options", "DENY"),
]
mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("font/woff2", ".woff2")

HTML_CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data:; connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'none'; "
            "object-src 'none'; form-action 'self'")
# CR, LF and NUL in a header would let a value start a new header (say, Set-Cookie) or end the head.
_HEADER_UNSAFE = re.compile(r"[\r\n\x00]")


def header_safe(value) -> str:
    return _HEADER_UNSAFE.sub("", str(value))


class HttpError(Exception):
    def __init__(self, status: int, message: str = "", code: str | None = None):
        super().__init__(message or HTTPStatus(status).phrase)
        self.status = status
        self.message = message or HTTPStatus(status).phrase
        self.code = code or HTTPStatus(status).phrase.lower().replace(" ", "_")


class Request:
    def __init__(self, method: str, target: str, version: str, headers: dict, body: bytes, remote: str):
        self.method = method
        self.target = target
        self.version = version
        self.headers = headers
        self.body = body
        self.remote = remote
        parts = urlsplit(target)
        self.path = unquote(parts.path) or "/"
        self.query = dict(parse_qsl(parts.query, keep_blank_values=True))
        self.params: dict[str, str] = {}
        self.user = None
        self._cookies = None

    def header(self, name: str, default: str = "") -> str:
        return self.headers.get(name.lower(), default)

    @property
    def cookies(self) -> dict:
        if self._cookies is None:
            self._cookies = {}
            raw = self.header("cookie")
            if raw:
                try:
                    jar = SimpleCookie()
                    jar.load(raw)
                    self._cookies = {k: m.value for k, m in jar.items()}
                except CookieError:
                    pass
        return self._cookies

    def json(self):
        if not self.body:
            return {}
        ctype = self.header("content-type").split(";")[0].strip().lower()
        if ctype not in ("application/json", "text/json"):
            raise HttpError(415, "expected application/json")
        try:
            return json.loads(self.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise HttpError(400, "invalid JSON body") from None

    @property
    def is_websocket(self) -> bool:
        return (self.method == "GET" and self.header("upgrade").lower() == "websocket"
                and "upgrade" in self.header("connection").lower())


class Response:
    def __init__(self, body=b"", status: int = 200, content_type: str = "text/plain; charset=utf-8",
                 headers: list | None = None):
        self.body = body.encode("utf-8") if isinstance(body, str) else body
        self.status = status
        self.headers = [("Content-Type", content_type)] + list(headers or [])

    @classmethod
    def json(cls, obj, status: int = 200) -> "Response":
        body = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
        return cls(body, status, "application/json; charset=utf-8", [("Cache-Control", "no-store")])

    @classmethod
    def redirect(cls, location: str, status: int = 302) -> "Response":
        # Paths reach here already percent-decoded: encode them again so nothing in them
        # (CR/LF, spaces, quotes) can break out of the Location header.
        return cls(b"", status, headers=[("Location", quote(location, safe="/#@:?=&%-._~!$'()*+,;"))])

    def set_cookie(self, name: str, value: str, max_age: int | None = None, path: str = "/",
                   http_only: bool = True, same_site: str = "Lax", secure: bool = False) -> None:
        cookie = f"{name}={value}; Path={path}; SameSite={same_site}"
        if max_age is not None:
            cookie += f"; Max-Age={max_age}"
        if http_only:
            cookie += "; HttpOnly"
        if secure:
            cookie += "; Secure"
        self.headers.append(("Set-Cookie", cookie))


class Router:
    """Maps (method, path pattern) to async handlers. Patterns: /api/users/{name}, /static/{path:path}."""

    def __init__(self):
        self.routes: list[tuple[str, re.Pattern, object]] = []

    @staticmethod
    def _compile(pattern: str) -> re.Pattern:
        regex = ""
        for part in re.split(r"(\{[^}]+\})", pattern):
            if part.startswith("{"):
                name, _, kind = part[1:-1].partition(":")
                regex += f"(?P<{name}>.+)" if kind == "path" else f"(?P<{name}>[^/]+)"
            else:
                regex += re.escape(part)
        return re.compile(f"^{regex}$")

    def add(self, method: str, pattern: str, handler) -> None:
        self.routes.append((method.upper(), self._compile(pattern), handler))

    def route(self, method: str, pattern: str):
        def decorator(fn):
            self.add(method, pattern, fn)
            return fn
        return decorator

    def match(self, method: str, path: str):
        allowed = False
        for m, regex, handler in self.routes:
            found = regex.match(path)
            if found:
                if m == method or (m == "GET" and method == "HEAD"):
                    return handler, found.groupdict()
                allowed = True
        raise HttpError(405 if allowed else 404)


class StaticFiles:
    def __init__(self, root: str):
        self.root = os.path.realpath(root)

    def response(self, rel_path: str, request: Request) -> Response:
        if "\x00" in rel_path:
            raise HttpError(404)
        full = os.path.realpath(os.path.join(self.root, rel_path.lstrip("/")))
        if not (full == self.root or full.startswith(self.root + os.sep)) or not os.path.isfile(full):
            raise HttpError(404)
        stat = os.stat(full)
        etag = '"' + hashlib.sha1(f"{stat.st_mtime_ns}-{stat.st_size}".encode()).hexdigest()[:16] + '"'
        headers = [("ETag", etag), ("Cache-Control", "no-cache")]
        if request.header("if-none-match") == etag:
            resp = Response(b"", 304, headers=headers)
            resp.headers = headers
            return resp
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        if full.endswith(".js") or full.endswith(".mjs"):
            ctype = "text/javascript"
        if ctype.startswith("text/") or ctype in ("application/json", "image/svg+xml", "application/manifest+json"):
            ctype += "; charset=utf-8"
        if ctype.startswith("text/html"):
            headers.append(("Content-Security-Policy", HTML_CSP))
        with open(full, "rb") as fh:
            return Response(fh.read(), 200, ctype, headers)


class HttpServer:
    """Serves a Router; GET requests to ws_path upgrade to WebSocket and go to ws_handler(request, ws)."""

    def __init__(self, router: Router, ws_handler=None, ws_path: str = "/ws", max_body: int = 8 << 20,
                 ws_max_message: int = 1 << 20, proxy_protocol: bool = False, proxy_trusted=proxy.loopback_only):
        self.router = router
        # PROXY protocol: a tunnel in front of us may start each connection with the visitor's address.
        # The header is optional (a health check from this machine sends none) and taken only from
        # peers that proxy_trusted() accepts.
        self.proxy_protocol = proxy_protocol
        self.proxy_trusted = proxy_trusted
        self.ws_handler = ws_handler
        self.ws_path = ws_path
        self.max_body = max_body
        self.ws_max_message = ws_max_message
        self._server: asyncio.base_events.Server | None = None
        self._connections: set[asyncio.Task] = set()

    async def start(self, host: str, port: int):
        self._server = await asyncio.start_server(self._handle, host, port, limit=MAX_HEADER_BYTES)
        return self._server

    @property
    def port(self) -> int:
        return self._server.sockets[0].getsockname()[1]

    async def close(self) -> None:
        if self._server:
            self._server.close()
            for task in list(self._connections):
                task.cancel()
            await asyncio.gather(*self._connections, return_exceptions=True)
            await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        self._connections.add(task)
        peer = writer.get_extra_info("peername")
        remote = peer[0] if isinstance(peer, tuple) else "unix"
        prefix = b""
        try:
            if self.proxy_protocol:
                try:
                    prefix, visitor, had_header = await asyncio.wait_for(proxy.read_header(reader), KEEPALIVE_TIMEOUT)
                except (asyncio.TimeoutError, proxy.ProxyHeaderError) as exc:
                    log.debug("PROXY header from %s refused: %s", remote, exc)
                    return
                if had_header and not self.proxy_trusted(remote):
                    log.warning("PROXY header from untrusted peer %s refused", remote)
                    return
                if visitor:
                    remote = visitor
            while True:
                try:
                    request = await asyncio.wait_for(self._read_request(reader, remote, prefix), KEEPALIVE_TIMEOUT)
                    prefix = b""
                except asyncio.TimeoutError:
                    break
                except HttpError as exc:
                    await self._write(writer, self._error_response(exc), close=True)
                    break
                if request is None:
                    break
                if request.is_websocket and request.path == self.ws_path and self.ws_handler:
                    await self._upgrade(request, reader, writer)
                    return
                started = time.monotonic()
                response = await self._dispatch(request)
                keep_alive = request.header("connection").lower() != "close" and request.version == "HTTP/1.1"
                await self._write(writer, response, close=not keep_alive, head=request.method == "HEAD")
                log.debug("%s %s %s %.1fms", request.method, request.path, response.status,
                          (time.monotonic() - started) * 1000)
                if not keep_alive:
                    break
        except (ConnectionError, asyncio.IncompleteReadError, OSError):
            pass
        except asyncio.CancelledError:
            pass
        finally:
            self._connections.discard(task)
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass

    async def _read_request(self, reader: asyncio.StreamReader, remote: str, prefix: bytes = b"") -> Request | None:
        try:
            raw = prefix + await reader.readuntil(b"\r\n\r\n")
        except asyncio.IncompleteReadError as exc:
            if (prefix + exc.partial).strip():
                raise HttpError(400, "incomplete request") from None
            return None
        except asyncio.LimitOverrunError:
            raise HttpError(431) from None
        try:
            head = raw.decode("latin-1").split("\r\n")
            method, target, version = head[0].split(" ")
        except ValueError:
            raise HttpError(400, "bad request line") from None
        if version not in ("HTTP/1.1", "HTTP/1.0"):
            raise HttpError(505)
        headers = {}
        for line in head[1:]:
            if not line:
                continue
            name, sep, value = line.partition(":")
            if not sep:
                raise HttpError(400, "bad header line")
            headers[name.strip().lower()] = value.strip()
        if "transfer-encoding" in headers:
            raise HttpError(501, "chunked request bodies are not supported")
        try:
            length = int(headers.get("content-length", "0"))
        except ValueError:
            raise HttpError(400, "bad Content-Length") from None
        if length < 0:
            raise HttpError(400, "bad Content-Length")
        if length > self.max_body:
            raise HttpError(413)
        body = await reader.readexactly(length) if length else b""
        return Request(method.upper(), target, version, headers, body, remote)

    async def _dispatch(self, request: Request) -> Response:
        try:
            handler, params = self.router.match(request.method, request.path)
            request.params = params
            return await handler(request)
        except HttpError as exc:
            return self._error_response(exc)
        except Exception:  # noqa: BLE001
            log.exception("error handling %s %s", request.method, request.path)
            return Response.json({"error": "internal server error", "code": "internal"}, 500)

    @staticmethod
    def _error_response(exc: HttpError) -> Response:
        return Response.json({"error": exc.message, "code": exc.code}, exc.status)

    async def _write(self, writer: asyncio.StreamWriter, response: Response, close: bool = False,
                     head: bool = False) -> None:
        reason = HTTPStatus(response.status).phrase
        lines = [f"HTTP/1.1 {response.status} {reason}",
                 f"Date: {email.utils.formatdate(usegmt=True)}",
                 "Server: chesslab",
                 f"Content-Length: {len(response.body)}",
                 f"Connection: {'close' if close else 'keep-alive'}"]
        lines += [f"{header_safe(k)}: {header_safe(v)}" for k, v in SECURITY_HEADERS + response.headers]
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode("latin-1", "replace"))
        if not head and response.status != 304:
            writer.write(response.body)
        await writer.drain()

    async def _upgrade(self, request: Request, reader, writer) -> None:
        key = request.header("sec-websocket-key")
        if request.header("sec-websocket-version") != "13" or not key:
            await self._write(writer, Response.json({"error": "bad websocket handshake"}, 400), close=True)
            return
        lines = ["HTTP/1.1 101 Switching Protocols", "Upgrade: websocket", "Connection: Upgrade",
                 f"Sec-WebSocket-Accept: {accept_key(key)}"]
        writer.write(("\r\n".join(lines) + "\r\n\r\n").encode())
        await writer.drain()
        ws = WebSocket(reader, writer, client=False, max_size=self.ws_max_message)
        code = 1000
        try:
            await self.ws_handler(request, ws)
        except asyncio.CancelledError:
            code = 1001
        except Exception:  # noqa: BLE001
            log.exception("websocket handler error")
            code = 1011
        finally:
            if not ws.closed:
                await ws.close(code)
