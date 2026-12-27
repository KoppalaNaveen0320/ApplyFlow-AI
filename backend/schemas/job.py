from typing import Optional, Dict, Any, List
from datetime import datetime, timezone
from pydantic import BaseModel, field_validator


def _ensure_utc(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


class JobCreate(BaseModel):
    url: Optional[str] = None
    company: Optional[str] = None
    title: Optional[str] = None
    source: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    description_source: Optional[str] = None
    application_deadline: Optional[datetime] = None
    extract: bool = True

    @field_validator("application_deadline")
    @classmethod
    def _norm_deadline(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v)


class JobBatchCreate(BaseModel):
    urls: List[str]
    extract: bool = True


class JobUpdate(BaseModel):
    url: Optional[str] = None
    company: Optional[str] = None
    title: Optional[str] = None
    source: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    description_source: Optional[str] = None
    application_deadline: Optional[datetime] = None
    extracted_requirements: Optional[Dict[str, Any]] = None

    @field_validator("application_deadline")
    @classmethod
    def _norm_deadline(cls, v: Optional[datetime]) -> Optional[datetime]:
        return _ensure_utc(v)


class JobOut(BaseModel):
    id: int
    user_id: int
    url: Optional[str] = None
    normalized_url: Optional[str] = None
    company: Optional[str] = None
    title: Optional[str] = None
    source: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    description_source: Optional[str] = None
    url_classification: Optional[str] = None
    analysis: Optional[Dict[str, Any]] = None
    extracted_requirements: Optional[Dict[str, Any]] = None
    extraction_metadata: Optional[Dict[str, Any]] = None
    candidate_fit_summary: Optional[Dict[str, Any]] = None
    ai_provider: Optional[str] = None
    ai_model: Optional[str] = None
    url_status: str = "valid"
    extraction_status: str = "pending"
    analysis_status: str = "pending"
    extracted_at: Optional[datetime] = None
    analyzed_at: Optional[datetime] = None
    application_deadline: Optional[datetime] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class JobBatchResult(BaseModel):
    created: List[JobOut]
    duplicates: List[Dict[str, Any]]
    invalid: List[Dict[str, Any]]
