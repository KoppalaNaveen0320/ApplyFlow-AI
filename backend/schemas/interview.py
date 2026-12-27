"""Pydantic schemas for Stage 2.12 contextual AI interview preparation."""
from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class InterviewSessionCreate(BaseModel):
    job_id: int
    application_id: Optional[int] = None


class InterviewAttemptCreate(BaseModel):
    answer_text: str = Field(..., min_length=1, max_length=4000)


class InterviewAttemptOut(BaseModel):
    id: int
    question_id: int
    session_id: int
    attempt_number: int
    answer_text: str
    feedback_status: str
    feedback: Optional[Dict[str, Any]] = None
    feedback_error: Optional[str] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None

    model_config = {"from_attributes": True}


class InterviewQuestionOut(BaseModel):
    id: int
    session_id: int
    question_index: int
    category: str
    difficulty: str
    source: str = "deterministic"
    question: str
    relevant_requirement: Optional[str] = None
    why_it_matters: Optional[str] = None
    answer_guidance: Optional[str] = None
    verified_evidence: Optional[List[Dict[str, Any]]] = None
    attempts: List[InterviewAttemptOut] = []

    model_config = {"from_attributes": True}


class InterviewSessionSummaryOut(BaseModel):
    id: int
    job_id: Optional[int] = None
    application_id: Optional[int] = None
    title: str
    company: Optional[str] = None
    provider: str
    model: Optional[str] = None
    generation_status: str
    error_message: Optional[str] = None
    question_count: int = 0
    answered_count: int = 0
    feedback_count: int = 0
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None


class InterviewSessionDetailOut(BaseModel):
    id: int
    job_id: Optional[int] = None
    application_id: Optional[int] = None
    title: str
    company: Optional[str] = None
    provider: str
    model: Optional[str] = None
    generation_status: str
    error_message: Optional[str] = None
    skill_gap_snapshot: Optional[Dict[str, Any]] = None
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    questions: List[InterviewQuestionOut] = []

    model_config = {"from_attributes": True}


class ReadinessOverviewOut(BaseModel):
    total_sessions: int = 0
    total_questions: int = 0
    questions_answered: int = 0
    questions_remaining: int = 0
    total_attempts: int = 0
    attempts_with_feedback: int = 0
    attempts_without_feedback: int = 0
    latest_activity_at: Optional[datetime] = None


class ReadinessProgressDayOut(BaseModel):
    date: str
    sessions_created: int = 0
    attempts_saved: int = 0
    feedback_generated: int = 0


class ReadinessConceptCountOut(BaseModel):
    concept: str
    count: int


class ReadinessGlobalConceptOut(BaseModel):
    concept: str
    count: int
    categories: List[str] = []


class ReadinessSuggestionOut(BaseModel):
    suggestion: str
    count: int
    categories: List[str] = []


class ReadinessSkillCountOut(BaseModel):
    skill: str
    session_count: int


class ReadinessSkillGapContextOut(BaseModel):
    missing_required_skills: List[ReadinessSkillCountOut] = []
    review_required_skills: List[ReadinessSkillCountOut] = []


class ReadinessCategoryOut(BaseModel):
    category: str
    label: str
    total_questions: int = 0
    answered_questions: int = 0
    unanswered_questions: int = 0
    feedback_available_questions: int = 0
    feedback_missing_questions: int = 0
    ollama_questions: int = 0
    deterministic_questions: int = 0
    recurring_missing_concepts: List[ReadinessConceptCountOut] = []


class ReadinessWeakAreasOut(BaseModel):
    has_feedback: bool = False
    disclaimer: str
    recurring_missing_concepts: List[ReadinessGlobalConceptOut] = []
    recurring_suggestions: List[ReadinessSuggestionOut] = []
    skill_gap_context: ReadinessSkillGapContextOut


class ReadinessRecommendationOut(BaseModel):
    id: str
    kind: str
    priority: str
    title: str
    detail: str
    target_url: str
    evidence: str


class ReadinessSessionOut(BaseModel):
    id: int
    title: str
    company: Optional[str] = None
    job_id: Optional[int] = None
    application_id: Optional[int] = None
    provider: str
    generation_status: str
    question_count: int = 0
    answered_count: int = 0
    attempts_count: int = 0
    feedback_count: int = 0
    latest_activity_at: Optional[datetime] = None
    created_at: Optional[datetime] = None
    job_exists: bool = False
    application_exists: bool = False
    prep_url: str
    job_url: Optional[str] = None
    application_url: Optional[str] = None


class InterviewReadinessOut(BaseModel):
    overview: ReadinessOverviewOut
    progress_over_time: List[ReadinessProgressDayOut] = []
    categories: List[ReadinessCategoryOut] = []
    weak_areas: ReadinessWeakAreasOut
    recommendations: List[ReadinessRecommendationOut] = []
    sessions: List[ReadinessSessionOut] = []
