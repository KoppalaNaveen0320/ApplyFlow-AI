"""Persistent models for the Automated Multi-Job Application Engine (Phase 5.8).

Separates operational automation processing status (17-state lifecycle) from business
Application.status so partial progress, retries, login handoffs, and uncertain submissions
never masquerade as confirmed submissions.
"""
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.sql import func

from models.database import Base

AUTOMATION_STATUSES = (
    "queued",
    "validating",
    "opening",
    "extracting",
    "login_required",
    "form_detected",
    "mapping_fields",
    "awaiting_student_information",
    "filling",
    "validating_form",
    "ready_to_submit",
    "submitting",
    "submitted_verified",
    "submission_uncertain",
    "failed",
    "manual_review_required",
    "manual_intervention_required",
    "cancelled",
)

TERMINAL_AUTOMATION_STATUSES = {
    "submitted_verified",
    "cancelled",
}

IN_FLIGHT_AUTOMATION_STATUSES = {
    "validating",
    "opening",
    "extracting",
    "form_detected",
    "mapping_fields",
    "filling",
    "validating_form",
    "submitting",
}


class AutomationSettings(Base):
    __tablename__ = "automation_settings"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    auto_submit_enabled = Column(Boolean, default=False, nullable=False)
    auto_submit_authorized_at = Column(DateTime(timezone=True), nullable=True)
    max_concurrency = Column(Integer, default=2, nullable=False)
    is_paused = Column(Boolean, default=False, nullable=False)
    saved_answers = Column(JSON, nullable=True)  # Reusable non-credential student info only
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class AutomationRunItem(Base):
    __tablename__ = "automation_run_items"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    application_id = Column(Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True)

    original_url = Column(Text, nullable=False)
    normalized_url = Column(Text, nullable=False)
    resolved_url = Column(Text, nullable=True)
    platform = Column(String(100), nullable=True)
    adapter_name = Column(String(60), nullable=True)
    company = Column(String(255), nullable=True)
    job_title = Column(String(255), nullable=True)

    processing_status = Column(String(60), default="queued", nullable=False, index=True)
    retry_count = Column(Integer, default=0, nullable=False)
    max_retries = Column(Integer, default=2, nullable=False)
    last_error = Column(Text, nullable=True)

    selected_resume_id = Column(Integer, nullable=True)
    selected_cover_letter_id = Column(Integer, nullable=True)
    confirmation_reference = Column(String(255), nullable=True)
    confirmation_evidence = Column(Text, nullable=True)

    extracted_details = Column(JSON, nullable=True)
    missing_fields = Column(JSON, nullable=True)
    field_execution_log = Column(JSON, nullable=True)
    evidence_summary = Column(JSON, nullable=True)
    screenshots = Column(JSON, nullable=True)
    manual_review_reason = Column(Text, nullable=True)
    review_status = Column(String(40), nullable=True)  # pending_review, review_completed
    review_completed_at = Column(DateTime(timezone=True), nullable=True)
    steps_completed = Column(Integer, default=0, nullable=False)

    last_executed_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (
        Index("ix_auto_items_user_status", "user_id", "processing_status"),
        Index("ix_auto_items_user_norm_url", "user_id", "normalized_url"),
    )
