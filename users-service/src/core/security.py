from __future__ import annotations

import hashlib
import hmac
import secrets

from passlib.hash import pbkdf2_sha256

DEFAULT_SCRYPT_N = 2**14
DEFAULT_SCRYPT_R = 8
DEFAULT_SCRYPT_P = 1
DEFAULT_SCRYPT_DKLEN = 64


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt.encode("utf-8"),
        n=DEFAULT_SCRYPT_N,
        r=DEFAULT_SCRYPT_R,
        p=DEFAULT_SCRYPT_P,
        dklen=DEFAULT_SCRYPT_DKLEN,
    ).hex()
    return f"scrypt${DEFAULT_SCRYPT_N}${DEFAULT_SCRYPT_R}${DEFAULT_SCRYPT_P}${salt}${derived}"


def _verify_scrypt(password: str, hashed: str) -> bool:
    try:
        algorithm, *parts = hashed.split("$")
    except ValueError:
        return False
    if algorithm != "scrypt" or len(parts) != 5:
        return False
    n_value, r_value, p_value, salt, digest = parts
    try:
        expected = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt.encode("utf-8"),
            n=int(n_value),
            r=int(r_value),
            p=int(p_value),
            dklen=len(bytes.fromhex(digest)),
        ).hex()
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(expected, digest)


def verify_password(password: str, hashed: str) -> bool:
    if hashed.startswith("scrypt$"):
        return _verify_scrypt(password, hashed)
    if hashed.startswith("$pbkdf2-sha256$"):
        try:
            return pbkdf2_sha256.verify(password, hashed)
        except ValueError:
            return False
    return False


def is_legacy_hash(hashed: str) -> bool:
    return hashed.startswith("$pbkdf2-sha256$")
