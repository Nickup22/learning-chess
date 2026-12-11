"""Who is on the other end when the network address says nothing.

Behind a tunnel every visitor reaches the server from 127.0.0.1, so the address cannot tell people
apart. Two things can:

* the real address, when the tunnel sends it with the PROXY protocol (see net/proxy.py), and
* a device id: a random id the server gives each browser in a long-lived cookie, signed with a key
  only the server knows, so it cannot be made up or edited. Clearing cookies gives a new id, so it
  is a good label for honest browsers (limits, "accounts on the same device"), not a lock: the hard
  limits stay on the account (sign-in lockout) and on the whole site.

Headers the visitor sends (X-Forwarded-For and the like) are never used for this: anyone can write them.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import secrets
import time
from collections import defaultdict, deque

DEVICE_COOKIE = "chesslab_device"
DEVICE_TTL = 2 * 365 * 24 * 3600
_SECRET_KEY = "device_secret"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


class DeviceIds:
    def __init__(self, db):
        secret = db.get_setting(_SECRET_KEY)
        if not isinstance(secret, str) or len(secret) < 32:
            secret = secrets.token_hex(32)
            db.set_setting(_SECRET_KEY, secret)
        self._key = bytes.fromhex(secret)

    def _sign(self, device_id: str) -> str:
        return _b64(hmac.new(self._key, device_id.encode(), hashlib.sha256).digest()[:16])

    def new(self) -> tuple[str, str]:
        """(device id, cookie value)."""
        device_id = _b64(secrets.token_bytes(12))
        return device_id, f"{device_id}.{self._sign(device_id)}"

    def verify(self, value: str | None) -> str | None:
        """The device id in a cookie value, or None if it is missing or was not made by this server."""
        if not value or not isinstance(value, str) or len(value) > 64:
            return None
        device_id, _, sig = value.partition(".")
        if not device_id or not sig or not hmac.compare_digest(sig, self._sign(device_id)):
            return None
        return device_id


def is_local(ip: str | None) -> bool:
    """True for addresses that say nothing about the visitor (a tunnel or proxy on this machine)."""
    if not ip:
        return True
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return True


def client_key(ip: str | None, device: str | None) -> str:
    """The key that per-visitor limits count against: the device, else a real address, else one
    shared bucket for everyone the server cannot tell apart."""
    if device:
        return f"device:{device}"
    if not is_local(ip):
        return f"ip:{ip}"
    return "anonymous"


class SlidingLimit:
    """At most `limit` events per `window` seconds for each key."""

    def __init__(self, limit: int, window: float):
        self.limit = limit
        self.window = window
        self.events: dict[str, deque] = defaultdict(deque)

    def _trim(self, key: str, now: float) -> deque:
        q = self.events[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def allow(self, key: str, limit: int | None = None, now: float | None = None) -> bool:
        """Count an event; False (and not counted) if the key is over its limit."""
        now = time.time() if now is None else now
        q = self._trim(key, now)
        if len(q) >= (self.limit if limit is None else limit):
            return False
        q.append(now)
        return True

    def count(self, key: str) -> int:
        return len(self._trim(key, time.time()))

    def prune(self) -> None:
        now = time.time()
        for key in [k for k, q in self.events.items() if not q or now - q[-1] > self.window]:
            del self.events[key]
