"""Strict Pydantic schemas for validated Groq structured outputs and API responses."""
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


class GroundedRequirementItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)
    category: Literal["skill", "tool", "certification", "license"] = "skill"
    classification: Literal["required", "preferred"] = "required"
    evidence_quote: Optional[str] = Field(default=None, max_length=280)
    confidence: Literal["high", "medium", "low"] = "medium"
    provenance: Literal["employer_verified", "ai_inferred", "unverified"] = "unverified"

    @field_validator("category", mode="before")
    @classmethod
    def _coerce_cat(cls, v):
        val = str(v or "skill").strip().lower()
        return val if val in ("skill", "tool", "certification", "license") else "skill"

    @field_validator("classification", mode="before")
    @classmethod
    def _coerce_cls(cls, v):
        val = str(v or "required").strip().lower()
        return "preferred" if "pref" in val or "nice" in val or "bonus" in val else "required"

    @field_validator("confidence", mode="before")
    @classmethod
    def _coerce_conf(cls, v):
        val = str(v or "medium").strip().lower()
        return val if val in ("high", "medium", "low") else "medium"

    @field_validator("provenance", mode="before")
    @classmethod
    def _coerce_prov(cls, v):
        val = str(v or "unverified").strip().lower()
        return val if val in ("employer_verified", "ai_inferred", "unverified") else "unverified"


class JobAnalysisResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_title: Optional[str] = None
    company_name: Optional[str] = None
    required_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    experience_requirements: List[str] = Field(default_factory=list)
    education_requirements: List[str] = Field(default_factory=list)
    responsibilities: List[str] = Field(default_factory=list)
    technical_tools: List[str] = Field(default_factory=list)
    important_qualifications: List[str] = Field(default_factory=list)
    grounded_requirements: List[GroundedRequirementItem] = Field(default_factory=list)

    @field_validator(
        "required_skills",
        "preferred_skills",
        "experience_requirements",
        "education_requirements",
        "responsibilities",
        "technical_tools",
        "important_qualifications",
        mode="before",
    )
    @classmethod
    def _coerce_str_list(cls, v):
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("Expected a list of strings")
        return [str(item).strip() for item in v if str(item).strip()][:25]


class SkillExtractionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    required_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    technical_tools: List[str] = Field(default_factory=list)

    @field_validator("required_skills", "preferred_skills", "technical_tools", mode="before")
    @classmethod
    def _coerce_skill_list(cls, v):
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("Expected a list of strings")
        return [str(item).strip() for item in v if str(item).strip()][:25]


class MatchExplanationResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(..., min_length=10, max_length=1500)
    matching_skills_explanation: str = Field(..., min_length=5, max_length=1200)
    missing_skills_explanation: str = Field(..., min_length=5, max_length=1200)
    experience_observations: str = Field(..., min_length=5, max_length=1200)
    resume_recommendation_reasoning: str = Field(..., min_length=5, max_length=1000)
    disclaimer: str = Field(
        default="This AI explanation interprets your deterministic match estimate and does not predict or guarantee hiring outcomes.",
        min_length=10,
        max_length=500,
    )


class ApplicationAnswerResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_answer: str = Field(..., min_length=10, max_length=1500)
    used_profile_facts: List[str] = Field(default_factory=list)
    missing_information: List[str] = Field(default_factory=list)
    is_draft: bool = True

    @field_validator("used_profile_facts", "missing_information", mode="before")
    @classmethod
    def _coerce_fact_list(cls, v):
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("Expected a list of strings")
        return [str(item).strip() for item in v if str(item).strip()][:15]


class GenerateAnswerRequest(BaseModel):
    job_id: int
    application_id: Optional[int] = None
    question: Optional[str] = None
    regenerate: bool = False


class GeneratedJobDescription(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_title: str = Field(..., min_length=2, max_length=255)
    role_summary: str = Field(..., min_length=15, max_length=1800)
    responsibilities: List[str] = Field(default_factory=list)
    required_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    education_requirements: List[str] = Field(default_factory=list)
    experience_requirements: List[str] = Field(default_factory=list)
    technical_tools: List[str] = Field(default_factory=list)
    other_requirements: List[str] = Field(default_factory=list)
    source: str = "ai_inferred"

    @field_validator(
        "responsibilities",
        "required_skills",
        "preferred_skills",
        "education_requirements",
        "experience_requirements",
        "technical_tools",
        "other_requirements",
        mode="before",
    )
    @classmethod
    def _coerce_gen_list(cls, v):
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("Expected a list of strings")
        return [str(item).strip() for item in v if str(item).strip()][:20]


class CandidateFitSummary(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fit_summary: str = Field(..., min_length=15, max_length=1800)
    matching_skills: List[str] = Field(default_factory=list)
    missing_skills: List[str] = Field(default_factory=list)
    unverified_qualifications: List[str] = Field(default_factory=list)
    improvement_suggestions: List[str] = Field(default_factory=list)
    experience_and_projects_highlights: List[str] = Field(default_factory=list)
    disclaimer: str = Field(
        default="Candidate fit is assessed against verified profile/resume data and AI-inferred role expectations.",
        min_length=10,
        max_length=500,
    )

    @field_validator(
        "matching_skills",
        "missing_skills",
        "unverified_qualifications",
        "improvement_suggestions",
        "experience_and_projects_highlights",
        mode="before",
    )
    @classmethod
    def _coerce_fit_list(cls, v):
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("Expected a list of strings")
        return [str(item).strip() for item in v if str(item).strip()][:20]


class InferredJobAndFitResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_description: GeneratedJobDescription
    candidate_fit: CandidateFitSummary


class GenerateJobDescriptionRequest(BaseModel):
    title: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    source: Optional[str] = None
    existing_description: Optional[str] = None
    applicant_questions: Optional[List[str]] = None
    try_extract_first: bool = True
    regenerate: bool = False
    draft_only: bool = False


class ExtractedJobIntelligenceResult(BaseModel):
    """Structured Groq classification and normalization of extracted raw URL/document text."""

    model_config = ConfigDict(extra="forbid")

    content_classification: str = Field(
        ...,
        description="actual_job_description | job_application_form | recruitment_announcement | candidate_questionnaire | general_information | insufficient_job_information",
    )
    has_sufficient_job_details: bool = False
    job_title: Optional[str] = None
    company_name: Optional[str] = None
    location: Optional[str] = None
    work_mode: Optional[str] = None
    employment_type: Optional[str] = None
    salary_or_compensation: Optional[str] = None
    experience_range: Optional[str] = None
    education_requirements: List[str] = Field(default_factory=list)
    required_skills: List[str] = Field(default_factory=list)
    preferred_skills: List[str] = Field(default_factory=list)
    responsibilities: List[str] = Field(default_factory=list)
    qualifications: List[str] = Field(default_factory=list)
    technical_tools: List[str] = Field(default_factory=list)
    eligibility_requirements: List[str] = Field(default_factory=list)
    application_deadline: Optional[str] = None
    application_instructions: Optional[str] = None
    clean_summary: Optional[str] = None
    fields_extracted: List[str] = Field(default_factory=list)

    @field_validator("content_classification")
    @classmethod
    def _validate_classification(cls, v: str) -> str:
        allowed = {
            "actual_job_description",
            "job_application_form",
            "recruitment_announcement",
            "candidate_questionnaire",
            "general_information",
            "insufficient_job_information",
        }
        cleaned = (v or "").strip().lower()
        return cleaned if cleaned in allowed else "insufficient_job_information"

    @field_validator(
        "education_requirements",
        "required_skills",
        "preferred_skills",
        "responsibilities",
        "qualifications",
        "technical_tools",
        "eligibility_requirements",
        "fields_extracted",
        mode="before",
    )
    @classmethod
    def _coerce_extracted_list(cls, v):
        if v is None:
            return []
        if not isinstance(v, list):
            raise ValueError("Expected a list of strings")
        return [str(item).strip() for item in v if str(item).strip()][:25]
