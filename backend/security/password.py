"""Bcrypt password hashing respecting settings.BCRYPT_ROUNDS and 72-byte UTF-8 safety."""
import bcrypt
from config import settings

MAX_BCRYPT_BYTES = 72


def _configured_rounds() -> int:
    try:
        rounds = int(settings.BCRYPT_ROUNDS)
    except (TypeError, ValueError):
        rounds = 12
    return max(4, min(31, rounds))


def get_password_hash(password: str) -> str:
    raw = (password or "").encode("utf-8")
    if len(raw) > MAX_BCRYPT_BYTES:
        raise ValueError(f"Password must not exceed {MAX_BCRYPT_BYTES} UTF-8 bytes")
    return bcrypt.hashpw(raw, bcrypt.gensalt(rounds=_configured_rounds())).decode("utf-8")


def verify_password(password: str, hashed_password: str) -> bool:
    if not password or not hashed_password:
        return False
    raw = password.encode("utf-8")
    if len(raw) > MAX_BCRYPT_BYTES:
        return False
    try:
        return bcrypt.checkpw(raw, hashed_password.encode("utf-8"))
    except ValueError:
        return False
