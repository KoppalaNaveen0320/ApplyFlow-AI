"""JWT creation and verification using PyJWT with validated HS256 secrets."""
from datetime import datetime, timedelta, timezone

import jwt
from jwt import InvalidTokenError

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
    if not token or not isinstance(token, str):
        raise InvalidTokenError("Token must be a non-empty string")
    return jwt.decode(
        token,
        _secret_key(),
        algorithms=[ALGORITHM],
        options={"require": ["exp"]},
    )


def verify_token(token: str) -> bool:
    try:
        decode_access_token(token)
        return True
    except (InvalidTokenError, RuntimeError):
        return False
