"""JWT creation and verification using validated configured secrets."""
from datetime import datetime, timedelta, timezone

from jose import jwt, JWTError
from config import is_insecure_secret, settings

ALGORITHM = "HS256"


def _secret_key() -> str:
    sec = settings.JWT_SECRET
    if is_insecure_secret(sec):
        if settings.ENVIRONMENT == "production":
            raise RuntimeError("JWT_SECRET must be configured securely in production.")
        raise RuntimeError("JWT_SECRET must be configured before signing or verifying tokens.")
    return sec


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, _secret_key(), algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict:
    return jwt.decode(token, _secret_key(), algorithms=[ALGORITHM])


def verify_token(token: str) -> bool:
    try:
        decode_access_token(token)
        return True
    except (JWTError, RuntimeError):
        return False
