"""Passwords, tokens and account name rules."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets

USERNAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,19}$")
RESERVED_NAMES = {"admin", "administrator", "system", "server", "lobby", "anonymous", "guest", "chesslab",
                  "moderator", "root", "bot", "null", "undefined", "me", "api", "stockfish"}
MIN_PASSWORD = 6
MAX_PASSWORD = 256

_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}


def validate_username(name: str) -> str | None:
    """Return an error message, or None if the name is acceptable."""
    if not isinstance(name, str) or not USERNAME_RE.match(name):
        return "Имя: 2-20 символов, латинские буквы, цифры, _ и -, начинается с буквы или цифры"
    if name.lower() in RESERVED_NAMES:
        return "Это имя зарезервировано"
    return None


def validate_password(password: str) -> str | None:
    if not isinstance(password, str) or not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        return f"Пароль: от {MIN_PASSWORD} до {MAX_PASSWORD} символов"
    return None


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    try:
        digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
        return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${_b64(salt)}${_b64(digest)}"
    except (AttributeError, ValueError):  # Python built without OpenSSL scrypt
        iterations = 600_000
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
        return f"pbkdf2${iterations}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str | None) -> bool:
    if not stored or not isinstance(password, str):
        return False
    parts = stored.split("$")
    try:
        if parts[0] == "scrypt":
            n, r, p = int(parts[1]), int(parts[2]), int(parts[3])
            salt, expected = base64.b64decode(parts[4]), base64.b64decode(parts[5])
            digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=len(expected))
        elif parts[0] == "pbkdf2":
            iterations = int(parts[1])
            salt, expected = base64.b64decode(parts[2]), base64.b64decode(parts[3])
            digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations)
        else:
            return False
    except (IndexError, ValueError):
        return False
    return hmac.compare_digest(digest, expected)


def new_token() -> str:
    # Never starting with "-": on a command line (--token -x...) that would read as an option.
    while True:
        token = secrets.token_urlsafe(32)
        if not token.startswith("-"):
            return token


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def new_id(length: int = 8) -> str:
    alphabet = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))
