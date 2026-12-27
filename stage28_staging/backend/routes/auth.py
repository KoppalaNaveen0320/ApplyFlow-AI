"""Authentication & account management routes with configurable DB-backed rate limiting."""
from pathlib import Path
import logging
from fastapi import APIRouter, Depends, HTTPException, Request, status
from config import settings
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from models.database import get_db
from models.user import User
from models.document import Document
from schemas.auth import (
    TokenWithUser,
    UserCreate,
    LoginRequest,
    UserOut,
    UserUpdate,
    PasswordChangeRequest,
    DeleteAccountRequest,
)
from security.password import verify_password, get_password_hash
from security.jwt import create_access_token
from security.dependencies import get_current_user
from security.rate_limit import (
    check_login_rate_limits,
    check_registration_rate_limits,
    clear_login_failures,
    record_login_failure,
)

router = APIRouter()
logger = logging.getLogger("applyflow.routes.auth")


def _safe_unlink_uploaded_document(stored_path: str | None) -> bool:
    """Safely delete an uploaded file ONLY if it is strictly contained inside settings.UPLOAD_DIR."""
    if not stored_path:
        return False
    try:
        upload_root = Path(settings.UPLOAD_DIR).resolve()
        candidate = Path(stored_path)
        if not candidate.is_absolute():
            candidate = upload_root / candidate
        # Never follow or delete symbolic links escaping the upload root
        if candidate.is_symlink():
            logger.warning("Skipped unlinking symlink document path during account deletion")
            return False
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(upload_root) or resolved == upload_root:
            logger.warning("Blocked document deletion outside configured upload root")
            return False
        if not resolved.exists() or not resolved.is_file():
            return False
        resolved.unlink(missing_ok=True)
        return True
    except OSError:
        return False

DEFAULT_NOTIFICATION_PREFS = {
    "email_updates": True,
    "action_required": True,
    "weekly_summary": False,
}


def _to_user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name or "",
        is_active=bool(user.is_active),
        timezone=user.timezone or "Central",
        preferred_language=user.preferred_language or "English",
        notification_preferences=user.notification_preferences or DEFAULT_NOTIFICATION_PREFS,
        created_at=user.created_at,
    )


@router.post("/register/", response_model=TokenWithUser, status_code=status.HTTP_201_CREATED)
@router.post("/register", response_model=TokenWithUser, status_code=status.HTTP_201_CREATED, include_in_schema=False)
def register(user_in: UserCreate, request: Request, db: Session = Depends(get_db)):
    """Register a new user with email normalization, duplicate check, and rate limiting."""
    normalized_email = user_in.email.strip().lower()
    check_registration_rate_limits(db, request, normalized_email)

    existing_user = db.query(User).filter(User.email == normalized_email).first()
    if existing_user:
        raise HTTPException(
            status_code=409,
            detail="Email already registered",
        )

    try:
        user = User(
            email=normalized_email,
            full_name=user_in.full_name.strip(),
            hashed_password=get_password_hash(user_in.password),
            notification_preferences=DEFAULT_NOTIFICATION_PREFS.copy(),
        )
        db.add(user)
        db.commit()
        db.refresh(user)

        access_token = create_access_token(data={"sub": str(user.id)})
        return TokenWithUser(
            access_token=access_token,
            token_type="bearer",
            user=_to_user_out(user),
        )
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail="Email already registered",
        )


@router.post("/login/", response_model=TokenWithUser)
@router.post("/login", response_model=TokenWithUser, include_in_schema=False)
def login(login_data: LoginRequest, request: Request, db: Session = Depends(get_db)):
    """Authenticate user with normalized email comparison and per-IP/per-account rate limiting."""
    normalized_email = (login_data.email or "").strip().lower()
    check_login_rate_limits(db, request, normalized_email)

    user = db.query(User).filter(User.email == normalized_email).first()

    if not user or not user.is_active or not verify_password(login_data.password, user.hashed_password):
        record_login_failure(db, normalized_email, request)
        raise HTTPException(
            status_code=401,
            detail="Invalid email or password",
        )

    clear_login_failures(db, normalized_email, request)
    access_token = create_access_token(data={"sub": str(user.id)})
    return TokenWithUser(
        access_token=access_token,
        token_type="bearer",
        user=_to_user_out(user),
    )


@router.get("/me/", response_model=UserOut)
@router.get("/me", response_model=UserOut, include_in_schema=False)
def me(current_user: User = Depends(get_current_user)):
    """Get current authenticated user profile."""
    return _to_user_out(current_user)


@router.patch("/me/", response_model=UserOut)
@router.patch("/me", response_model=UserOut, include_in_schema=False)
def update_me(
    updates: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update authenticated user's account details and preferences."""
    data = updates.model_dump(exclude_unset=True)
    if "email" in data and data["email"]:
        new_email = data["email"].strip().lower()
        if new_email != current_user.email:
            existing = db.query(User).filter(User.email == new_email, User.id != current_user.id).first()
            if existing:
                raise HTTPException(status_code=409, detail="Email already registered")
            current_user.email = new_email
    if "full_name" in data and data["full_name"] is not None:
        current_user.full_name = data["full_name"].strip()
    if "timezone" in data and data["timezone"] is not None:
        current_user.timezone = data["timezone"]
    if "preferred_language" in data and data["preferred_language"] is not None:
        current_user.preferred_language = data["preferred_language"]
    if "notification_preferences" in data and data["notification_preferences"] is not None:
        current_user.notification_preferences = data["notification_preferences"]

    try:
        db.commit()
        db.refresh(current_user)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Email already registered")
    return _to_user_out(current_user)


@router.post("/change-password")
def change_password(
    payload: PasswordChangeRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Change authenticated user's password after verifying current password."""
    if not verify_password(payload.current_password, current_user.hashed_password):
        raise HTTPException(status_code=400, detail="Current password is incorrect")
    if payload.current_password == payload.new_password:
        raise HTTPException(status_code=400, detail="New password must be different from current password")
    current_user.hashed_password = get_password_hash(payload.new_password)
    db.commit()
    return {"detail": "Password updated successfully"}


@router.post("/logout")
def logout(current_user: User = Depends(get_current_user)):
    """Stateless logout acknowledgment."""
    return {"detail": "Logged out"}


@router.delete("/me")
@router.delete("/me/", include_in_schema=False)
def delete_account(
    payload: DeleteAccountRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Permanently delete user account after explicit password and confirmation check."""
    if payload.confirmation.strip().upper() != "DELETE":
        raise HTTPException(status_code=422, detail="Please type DELETE to confirm account deletion")
    if not verify_password(payload.password, current_user.hashed_password):
        raise HTTPException(status_code=401, detail="Password verification failed")

    docs = db.query(Document).filter(Document.user_id == current_user.id).all()
    for doc in docs:
        _safe_unlink_uploaded_document(doc.stored_path)

    db.delete(current_user)
    db.commit()
    return {"detail": "Account deleted permanently"}
