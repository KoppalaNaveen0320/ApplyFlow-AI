from typing import Optional, Dict, Any, List
from datetime import datetime
from pydantic import BaseModel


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
    allow_new_attempt: bool = False


class ApplicationUpdate(BaseModel):
    company: Optional[str] = None
    title: Optional[str] = None
    job_url: Optional[str] = None
    selected_resume_id: Optional[int] = None
    answers: Optional[Dict[str, Any]] = None
    requires_action_reason: Optional[str] = None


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
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    events: List[ApplicationEventOut] = []

    model_config = {"from_attributes": True}
