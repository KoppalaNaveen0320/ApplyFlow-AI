"""Job model."""
from sqlalchemy import Column, Integer, String, Text, ForeignKey, DateTime, JSON, Index
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from models.database import Base


class Job(Base):
    __tablename__ = "jobs"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    url = Column(Text)
    normalized_url = Column(String(1000), nullable=True, index=True)
    company = Column(String(255))
    title = Column(String(255))
    source = Column(String(100))  # linkedin, indeed, company, etc.
    location = Column(String(255))
    description = Column(Text)
    description_source = Column(String(40), nullable=True)  # employer_verified, ai_inferred, user_provided, unknown
    url_classification = Column(String(60), nullable=True)
    analysis = Column(JSON)
    extracted_requirements = Column(JSON, nullable=True)
    extraction_metadata = Column(JSON, nullable=True)
    candidate_fit_summary = Column(JSON, nullable=True)
    ai_provider = Column(String(50), nullable=True)
    ai_model = Column(String(120), nullable=True)
    ai_cache_key = Column(String(64), nullable=True, index=True)
    inferred_cache_key = Column(String(64), nullable=True, index=True)
    url_status = Column(String(50), default="valid")  # valid, invalid, inaccessible
    extraction_status = Column(String(50), default="pending")  # pending, completed, failed
    analysis_status = Column(String(50), default="pending")  # pending, completed, unavailable
    extracted_at = Column(DateTime(timezone=True), nullable=True)
    analyzed_at = Column(DateTime(timezone=True), nullable=True)
    application_deadline = Column(DateTime(timezone=True), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user = relationship("User", back_populates="jobs")
    applications = relationship("Application", back_populates="job")

    __table_args__ = (
        Index(
            "ix_jobs_user_normalized_url",
            "user_id",
            "normalized_url",
            unique=True,
            sqlite_where=normalized_url.isnot(None),
            postgresql_where=normalized_url.isnot(None),
        ),
    )
