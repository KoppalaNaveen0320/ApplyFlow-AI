from typing import Optional, Dict, Any, List
from datetime import datetime
from pydantic import BaseModel


class JobCreate(BaseModel):
    url: Optional[str] = None
    company: Optional[str] = None
    title: Optional[str] = None
    source: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    description_source: Optional[str] = None
    extract: bool = True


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
    extracted_requirements: Optional[Dict[str, Any]] = None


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
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class JobBatchResult(BaseModel):
    created: List[JobOut]
    duplicates: List[Dict[str, Any]]
    invalid: List[Dict[str, Any]]
