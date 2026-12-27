"""Application and ApplicationEvent models."""
from sqlalchemy import Column, Integer, String, Text, ForeignKey, DateTime, Boolean, JSON, Index
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from models.database import Base


class Application(Base):
    __tablename__ = "applications"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=True, index=True)
    company = Column(String(255))
    title = Column(String(255))
    job_url = Column(Text)
    status = Column(String(50), default="draft")  # draft, queued, processing, requires_action, submitted, failed, interview, rejected
    selected_resume_id = Column(Integer, nullable=True)
    current_stage = Column(String(100), default="draft")
    execution_log = Column(Text, default="")
    answers = Column(JSON, nullable=True)
    ai_answer_cache_key = Column(String(64), nullable=True)
    ai_provider = Column(String(50), nullable=True)
    ai_model = Column(String(120), nullable=True)
    consent_confirmed = Column(Boolean, default=False)
    approved_at = Column(DateTime(timezone=True), nullable=True)
    requires_action_reason = Column(Text, nullable=True)
    attempt_number = Column(Integer, default=1, nullable=False)
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    interview_at = Column(DateTime(timezone=True), nullable=True, index=True)
    notes = Column(Text, nullable=True)
    follow_up_at = Column(DateTime(timezone=True), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user = relationship("User", back_populates="applications")
    job = relationship("Job", back_populates="applications")
    events = relationship(
        "ApplicationEvent",
        back_populates="application",
        cascade="all, delete-orphan",
        order_by="ApplicationEvent.created_at.asc(), ApplicationEvent.id.asc()",
    )

    __table_args__ = (
        Index(
            "ix_applications_user_job_attempt",
            "user_id",
            "job_id",
            "attempt_number",
            unique=True,
            sqlite_where=job_id.isnot(None),
            postgresql_where=job_id.isnot(None),
        ),
    )


class ApplicationEvent(Base):
    __tablename__ = "application_events"
    id = Column(Integer, primary_key=True, index=True)
    application_id = Column(Integer, ForeignKey("applications.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    event_type = Column(String(100), nullable=False)
    stage = Column(String(100), nullable=True)
    message = Column(Text, nullable=True)
    idempotency_key = Column(String(128), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    application = relationship("Application", back_populates="events")

    __table_args__ = (
        Index(
            "ix_app_events_app_idempotency",
            "application_id",
            "idempotency_key",
            unique=True,
            sqlite_where=idempotency_key.isnot(None),
            postgresql_where=idempotency_key.isnot(None),
        ),
    )
