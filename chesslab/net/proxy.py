"""PROXY protocol (v1 text and v2 binary): the visitor's address, sent by a tunnel or load balancer
in front of the server before the HTTP request itself.

https://www.haproxy.org/download/2.9/doc/proxy-protocol.txt

Only a peer we trust may send the header (by default, a process on this machine: the tunnel client).
Anyone else could write any address into it, so a header from an untrusted peer ends the connection.
"""

from __future__ import annotations

import asyncio
import ipaddress
import struct

V1_PREFIX = b"PROXY "
V1_MAX = 107                                   # the longest v1 line, CRLF included
V2_SIGNATURE = b"\r\n\r\n\x00\r\nQUIT\n"
V2_MAX_PAYLOAD = 512                           # addresses plus a few TLVs; anything bigger is not a tunnel
PEEK = 6                                       # an HTTP request is always longer than this


class ProxyHeaderError(Exception):
    pass


def parse_v1(line: bytes) -> str | None:
    """'PROXY TCP4 src dst sport dport\\r\\n' -> src; 'PROXY UNKNOWN ...' -> None (keep the peer)."""
    if not line.startswith(V1_PREFIX) or not line.endswith(b"\r\n") or len(line) > V1_MAX:
        raise ProxyHeaderError("bad PROXY v1 line")
    parts = line[:-2].decode("ascii", "replace").split(" ")
    if len(parts) >= 2 and parts[1] == "UNKNOWN":
        return None
    if len(parts) != 6 or parts[1] not in ("TCP4", "TCP6"):
        raise ProxyHeaderError("bad PROXY v1 line")
    try:
        address = ipaddress.ip_address(parts[2])
        ipaddress.ip_address(parts[3])
        if not (0 <= int(parts[4]) <= 65535 and 0 <= int(parts[5]) <= 65535):
            raise ValueError
    except ValueError:
        raise ProxyHeaderError("bad address in PROXY v1 line") from None
    if (address.version == 4) != (parts[1] == "TCP4"):
        raise ProxyHeaderError("address family does not match")
    return str(address)


def parse_v2(head: bytes, payload: bytes) -> str | None:
    """16-byte head (signature, version/command, family, length) and its payload -> source address."""
    if len(head) != 16 or head[:12] != V2_SIGNATURE:
        raise ProxyHeaderError("bad PROXY v2 signature")
    version, command = head[12] >> 4, head[12] & 0x0F
    if version != 2 or command not in (0, 1):
        raise ProxyHeaderError("bad PROXY v2 version or command")
    if command == 0:                 # LOCAL: the proxy's own connection (a health check), keep the peer
        return None
    family = head[13] >> 4
    if family == 1 and len(payload) >= 12:
        return str(ipaddress.IPv4Address(payload[:4]))
    if family == 2 and len(payload) >= 36:
        return str(ipaddress.IPv6Address(payload[:16]))
    if family == 0:                  # UNSPEC
        return None
    raise ProxyHeaderError("unsupported PROXY v2 address family")


async def read_header(reader: asyncio.StreamReader) -> tuple[bytes, str | None, bool]:
    """Read the start of a connection. Returns (bytes that belong to the HTTP request, the visitor's
    address or None, whether a PROXY header was there)."""
    try:
        start = await reader.readexactly(PEEK)
    except asyncio.IncompleteReadError as exc:
        return exc.partial, None, False
    if start == V1_PREFIX:
        try:
            rest = await reader.readuntil(b"\n")
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError):
            raise ProxyHeaderError("unterminated PROXY v1 line") from None
        return b"", parse_v1(start + rest), True
    if start == V2_SIGNATURE[:PEEK]:
        try:
            head = start + await reader.readexactly(16 - PEEK)
            (length,) = struct.unpack("!H", head[14:16])
            if length > V2_MAX_PAYLOAD:
                raise ProxyHeaderError("PROXY v2 header too long")
            payload = await reader.readexactly(length)
        except asyncio.IncompleteReadError:
            raise ProxyHeaderError("truncated PROXY v2 header") from None
        return b"", parse_v2(head, payload), True
    return start, None, False


def loopback_only(remote: str) -> bool:
    """The default rule for who may send a PROXY header: a process on this machine."""
    try:
        return ipaddress.ip_address(remote).is_loopback
    except ValueError:
        return remote == "unix"
