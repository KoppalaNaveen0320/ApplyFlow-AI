from datetime import datetime
from typing import Optional, Dict, Any
from pydantic import BaseModel, Field, field_validator
import re

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
MAX_PASSWORD_BYTES = 72


def _validate_password_policy(v: str, label: str = "Password") -> str:
    if not v or len(v) < 8:
        raise ValueError(f"{label} must be at least 8 characters")
    if len(v.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"{label} must not exceed {MAX_PASSWORD_BYTES} bytes when UTF-8 encoded")
    return v


class UserCreate(BaseModel):
    email: str
    full_name: str
    password: str

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        val = (v or "").strip().lower()
        if not EMAIL_REGEX.match(val):
            raise ValueError("Please enter a valid email address")
        return val

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        val = (v or "").strip()
        if len(val) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return val

    @field_validator("password")
    @classmethod
    def validate_password(cls, v: str) -> str:
        return _validate_password_policy(v, "Password")


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    is_active: bool
    timezone: Optional[str] = "Central"
    preferred_language: Optional[str] = "English"
    notification_preferences: Optional[Dict[str, Any]] = None
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class UserUpdate(BaseModel):
    full_name: Optional[str] = None
    email: Optional[str] = None
    timezone: Optional[str] = None
    preferred_language: Optional[str] = None
    notification_preferences: Optional[Dict[str, Any]] = None

    @field_validator("email")
    @classmethod
    def validate_optional_email(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        val = v.strip().lower()
        if not EMAIL_REGEX.match(val):
            raise ValueError("Please enter a valid email address")
        return val

    @field_validator("full_name")
    @classmethod
    def validate_optional_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        val = v.strip()
        if len(val) < 2:
            raise ValueError("Full name must be at least 2 characters")
        return val


class PasswordChangeRequest(BaseModel):
    current_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, v: str) -> str:
        return _validate_password_policy(v, "New password")


class DeleteAccountRequest(BaseModel):
    password: str
    confirmation: str = Field(..., description="Must be DELETE")


class Token(BaseModel):
    access_token: str
    token_type: str


class TokenWithUser(BaseModel):
    access_token: str
    token_type: str
    user: UserOut


class LoginRequest(BaseModel):
    email: str
    password: str
