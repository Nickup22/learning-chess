"""ES256: ECDSA on the NIST P-256 curve with SHA-256, in pure Python, for VAPID (RFC 8292).

The standard library has no elliptic-curve code, and Web Push needs exactly one thing from it: the
server signs a short JWT so push services know which server sends. The nonce k comes from RFC 6979
(deterministic, derived from the key and the message), so a weak random generator can never leak the
key. Integer arithmetic here is not constant-time; that is acceptable for a key that only identifies
the server to push services (it opens no account and decrypts nothing), and signatures are rare
because the JWT is cached for hours.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time

# Curve parameters (FIPS 186-4, D.1.2.3; SEC 2 secp256r1).
P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
A = P - 3
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
     0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def b64url_decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# -- points in Jacobian coordinates (X, Y, Z) ~ (X/Z^2, Y/Z^3); None is the point at infinity

def _double(pt):
    if pt is None:
        return None
    x, y, z = pt
    if y == 0:
        return None
    yy = y * y % P
    s = 4 * x * yy % P
    zz = z * z % P
    m = 3 * (x - zz) * (x + zz) % P          # a = -3
    x3 = (m * m - 2 * s) % P
    y3 = (m * (s - x3) - 8 * yy * yy) % P
    z3 = 2 * y * z % P
    return x3, y3, z3


def _add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1, z1 = p1
    x2, y2, z2 = p2
    z1z1, z2z2 = z1 * z1 % P, z2 * z2 % P
    u1, u2 = x1 * z2z2 % P, x2 * z1z1 % P
    s1, s2 = y1 * z2 * z2z2 % P, y2 * z1 * z1z1 % P
    if u1 == u2:
        return _double(p1) if s1 == s2 else None
    h = (u2 - u1) % P
    r = (s2 - s1) % P
    hh = h * h % P
    hhh = h * hh % P
    v = u1 * hh % P
    x3 = (r * r - hhh - 2 * v) % P
    y3 = (r * (v - x3) - s1 * hhh) % P
    z3 = h * z1 * z2 % P
    return x3, y3, z3


def _affine(pt):
    if pt is None:
        return None
    x, y, z = pt
    zi = pow(z, -1, P)
    zi2 = zi * zi % P
    return x * zi2 % P, y * zi2 * zi % P


def _jacobian(pt):
    return (pt[0], pt[1], 1)


def multiply(k: int, point=G):
    """k * point in affine coordinates (None for infinity)."""
    result, addend = None, _jacobian(point)
    while k:
        if k & 1:
            result = _add(result, addend)
        addend = _double(addend)
        k >>= 1
    return _affine(result)


def _combine(u1: int, u2: int, q):
    """u1*G + u2*Q (Shamir's trick: one pass over the bits)."""
    g, qj = _jacobian(G), _jacobian(q)
    gq = _add(g, qj)
    result = None
    for i in range(max(u1.bit_length(), u2.bit_length()) - 1, -1, -1):
        result = _double(result)
        bits = ((u1 >> i) & 1, (u2 >> i) & 1)
        if bits == (1, 1):
            result = _add(result, gq)
        elif bits[0]:
            result = _add(result, g)
        elif bits[1]:
            result = _add(result, qj)
    return _affine(result)


def on_curve(pt) -> bool:
    x, y = pt
    return 0 <= x < P and 0 <= y < P and (y * y - (x * x * x + A * x + B)) % P == 0


# -- keys

def generate_key() -> int:
    return secrets.randbelow(N - 1) + 1


def public_key(d: int):
    return multiply(d)


def encode_point(pt) -> bytes:
    """Uncompressed SEC 1 form: 0x04 || X || Y (65 bytes), what browsers take as applicationServerKey."""
    return b"\x04" + pt[0].to_bytes(32, "big") + pt[1].to_bytes(32, "big")


def decode_point(data: bytes):
    if len(data) != 65 or data[0] != 4:
        raise ValueError("not an uncompressed P-256 point")
    pt = (int.from_bytes(data[1:33], "big"), int.from_bytes(data[33:], "big"))
    if not on_curve(pt):
        raise ValueError("point is not on the curve")
    return pt


# -- RFC 6979 nonce and signatures

def _bits2int(data: bytes) -> int:
    return int.from_bytes(data, "big")   # qlen == hlen == 256 bits: no shift needed


def _nonces(d: int, digest: bytes):
    """The RFC 6979 (section 3.2) sequence of candidate k values for HMAC-SHA-256."""
    x = d.to_bytes(32, "big")
    h1 = (_bits2int(digest) % N).to_bytes(32, "big")
    v, k = b"\x01" * 32, b"\x00" * 32
    k = hmac.new(k, v + b"\x00" + x + h1, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    k = hmac.new(k, v + b"\x01" + x + h1, hashlib.sha256).digest()
    v = hmac.new(k, v, hashlib.sha256).digest()
    while True:
        v = hmac.new(k, v, hashlib.sha256).digest()
        candidate = _bits2int(v)
        if 1 <= candidate < N:
            yield candidate
        k = hmac.new(k, v + b"\x00", hashlib.sha256).digest()
        v = hmac.new(k, v, hashlib.sha256).digest()


def sign(d: int, message: bytes) -> tuple[int, int]:
    digest = hashlib.sha256(message).digest()
    e = _bits2int(digest) % N
    for k in _nonces(d, digest):
        r = multiply(k)[0] % N
        if r == 0:
            continue
        s = pow(k, -1, N) * (e + r * d) % N
        if s:
            return r, s
    raise AssertionError("unreachable")


def verify(q, message: bytes, r: int, s: int) -> bool:
    if not (1 <= r < N and 1 <= s < N) or not on_curve(q):
        return False
    e = _bits2int(hashlib.sha256(message).digest()) % N
    w = pow(s, -1, N)
    pt = _combine(e * w % N, r * w % N, q)
    return pt is not None and pt[0] % N == r


# -- JWT (RFC 7515/7519 compact form, "alg": "ES256", signature = r || s)

def jwt(d: int, claims: dict) -> str:
    header = b64url(json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode())
    body = b64url(json.dumps(claims, separators=(",", ":")).encode())
    signing_input = f"{header}.{body}".encode("ascii")
    r, s = sign(d, signing_input)
    return f"{header}.{body}.{b64url(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def verify_jwt(q, token: str) -> dict | None:
    """The claims of a valid ES256 JWT signed by q's key, else None (used by the tests)."""
    try:
        header, body, sig = token.split(".")
        raw = b64url_decode(sig)
        if len(raw) != 64 or json.loads(b64url_decode(header)).get("alg") != "ES256":
            return None
        if not verify(q, f"{header}.{body}".encode("ascii"), int.from_bytes(raw[:32], "big"),
                      int.from_bytes(raw[32:], "big")):
            return None
        return json.loads(b64url_decode(body))
    except (ValueError, UnicodeDecodeError):
        return None


def vapid_jwt(d: int, audience: str, subject: str, ttl: int = 12 * 3600, now: float | None = None) -> str:
    """The token for `Authorization: vapid t=..., k=...` (RFC 8292 section 2): aud is the push
    service's origin, exp at most 24 hours ahead, sub a contact for its operators."""
    now = time.time() if now is None else now
    return jwt(d, {"aud": audience, "exp": int(now) + ttl, "sub": subject})
