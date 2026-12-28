"""Password hashing, one-time codes, tokens and encryption. Uses proven libraries only."""

import base64
import hashlib
import hmac
import re
import secrets
import struct
import threading
import time
import unicodedata
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import get_settings

MAX_PASSWORD_LENGTH = 128
_hasher = PasswordHasher(time_cost=2, memory_cost=19 * 1024, parallelism=1)  # OWASP minimum
# Hashing is slow on purpose. The cap stops a sign-in flood from using all memory and CPU.
_hash_slots = threading.BoundedSemaphore(8)


# ---- Passwords ----
def _normal(password: str) -> str:
    return unicodedata.normalize("NFKC", password)


def hash_password(password: str) -> str:
    with _hash_slots:
        return _hasher.hash(_normal(password))


@lru_cache
def _decoy_hash() -> str:
    return _hasher.hash(secrets.token_urlsafe(24))


def verify_password(stored: str | None, password: str) -> bool:
    """Takes the same time for unknown accounts, so response time doesn't reveal usernames."""
    with _hash_slots:
        try:
            _hasher.verify(stored or _decoy_hash(), _normal(password[: MAX_PASSWORD_LENGTH * 4]))
        except (VerificationError, InvalidHashError):
            return False
    return stored is not None


def needs_rehash(stored: str) -> bool:
    return _hasher.check_needs_rehash(stored)


@lru_cache
def _common_passwords() -> frozenset[str]:
    path = Path(__file__).parent.parent / "data" / "common_passwords.txt"
    return frozenset(path.read_text(encoding="ascii").splitlines())


def password_problem(password: str, username: str, full_name: str) -> str | None:
    minimum = get_settings().password_min_length
    text = _normal(password)
    if len(text) < minimum:
        return f"Use at least {minimum} characters."
    if len(text) > MAX_PASSWORD_LENGTH:
        return f"Use at most {MAX_PASSWORD_LENGTH} characters."
    low = text.casefold()
    words = [username, *(w for w in full_name.casefold().split() if len(w) > 3), "imprintid"]
    for word in words:
        if word.casefold() in low and len(low.replace(word.casefold(), "")) < 8:
            return "Don’t base your password on your name, username or the company name."
    if low in _common_passwords() or len(set(low)) < 5 or re.search(r"(.{1,4})\1{3,}", low):
        return "This password is too easy to guess."
    return None


def temporary_password() -> str:
    """80+ bits of randomness, without characters that look alike."""
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZabcdefghjkmnpqrstuvwxyz23456789"
    return "-".join("".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(4))


# ---- Tokens ----
def new_token() -> str:
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    """For random 256-bit tokens, where a fast hash is enough."""
    return hashlib.sha256(token.encode()).hexdigest()


def keyed_hash(purpose: str, value: str) -> str:
    key = get_settings().secret_key.get_secret_value().encode()
    return hmac.new(key, f"{purpose}:{value}".encode(), hashlib.sha256).hexdigest()


def csrf_token(session_token: str) -> str:
    return keyed_hash("csrf", session_token)


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


# ---- Authenticator app codes (RFC 6238: SHA-1, 6 digits, 30 seconds) ----
def new_totp_secret() -> bytes:
    return secrets.token_bytes(20)


def totp_at(secret: bytes, step: int) -> str:
    digest = hmac.new(secret, struct.pack(">Q", step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f"{(struct.unpack('>I', digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def totp_match(secret: bytes, code: str, last_step: int | None) -> int | None:
    """Return the matching time step, or None. Steps already used are refused."""
    now = int(time.time()) // 30
    for step in (now, now - 1, now + 1):
        if (last_step is None or step > last_step) and same(totp_at(secret, step), code):
            return step
    return None


def totp_uri(secret: bytes, username: str) -> str:
    label = quote(f"ImprintID Orders:{username}")
    return f"otpauth://totp/{label}?secret={totp_text(secret)}&issuer={quote('ImprintID Orders')}"


def totp_text(secret: bytes) -> str:
    return base64.b32encode(secret).decode().rstrip("=")


def recovery_codes() -> list[str]:
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return ["-".join("".join(secrets.choice(alphabet) for _ in range(5)) for _ in range(3)) for _ in range(10)]


def recovery_hash(user_id: object, code: str) -> str:
    return keyed_hash(f"recovery:{user_id}", re.sub(r"[^A-Z0-9]", "", code.upper()))


# ---- Encryption of authenticator secrets ----
def _cipher() -> AESGCM:
    return AESGCM(base64.urlsafe_b64decode(get_settings().mfa_encryption_key.get_secret_value()))


def encrypt(data: bytes, bound_to: str) -> bytes:
    nonce = secrets.token_bytes(12)
    return nonce + _cipher().encrypt(nonce, data, bound_to.encode())


def decrypt(blob: bytes, bound_to: str) -> bytes:
    return _cipher().decrypt(blob[:12], blob[12:], bound_to.encode())
