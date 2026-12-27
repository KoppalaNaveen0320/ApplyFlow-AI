from typing import Optional, Dict, Any, List
from datetime import datetime, timezone
from pydantic import BaseModel, Field, field_validator


def _ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class ApplicationEventOut(BaseModel):
    id: int
    application_id: int
    event_type: str
    stage: Optional[str] = None
    message: Optional[str] = None
    created_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class ApplicationCreate(BaseModel):
    job_id: Optional[int] = None
    company: Optional[str] = None
    title: Optional[str] = None
    job_url: Optional[str] = None
    selected_resume_id: Optional[int] = None
    answers: Optional[Dict[str, Any]] = None
    interview_at: Optional[datetime] = None
    notes: Optional[str] = Field(default=None, max_length=5000)
    follow_up_at: Optional[datetime] = None
    allow_new_attempt: bool = False

    @field_validator("interview_at", "follow_up_at")
    @classmethod
    def _norm_dt(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v)


class ApplicationUpdate(BaseModel):
    company: Optional[str] = None
    title: Optional[str] = None
    job_url: Optional[str] = None
    selected_resume_id: Optional[int] = None
    answers: Optional[Dict[str, Any]] = None
    requires_action_reason: Optional[str] = None
    interview_at: Optional[datetime] = None
    notes: Optional[str] = Field(default=None, max_length=5000)
    follow_up_at: Optional[datetime] = None

    @field_validator("interview_at", "follow_up_at")
    @classmethod
    def _norm_dt(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v)


class ApplicationApproveRequest(BaseModel):
    consent_confirmed: bool
    selected_resume_id: Optional[int] = None
    answers: Optional[Dict[str, Any]] = None
    idempotency_key: Optional[str] = None


class ApplicationStatusUpdate(BaseModel):
    status: str
    current_stage: Optional[str] = None
    execution_log: Optional[str] = None
    requires_action_reason: Optional[str] = None
    submission_verified: bool = False
    idempotency_key: Optional[str] = None


class ApplicationOut(BaseModel):
    id: int
    user_id: int
    job_id: Optional[int] = None
    company: Optional[str] = None
    title: Optional[str] = None
    job_url: Optional[str] = None
    status: str = "draft"
    selected_resume_id: Optional[int] = None
    current_stage: str = "draft"
    execution_log: str = ""
    answers: Optional[Dict[str, Any]] = None
    consent_confirmed: bool = False
    approved_at: Optional[datetime] = None
    requires_action_reason: Optional[str] = None
    attempt_number: int = 1
    submitted_at: Optional[datetime] = None
    interview_at: Optional[datetime] = None
    notes: Optional[str] = None
    follow_up_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    events: List[ApplicationEventOut] = []

    model_config = {"from_attributes": True}
