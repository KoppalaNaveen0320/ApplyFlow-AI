"""Interview preparation session, question, and practice attempt models."""
from sqlalchemy import Column, Integer, String, Text, ForeignKey, DateTime, JSON, UniqueConstraint
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from models.database import Base


class InterviewSession(Base):
    __tablename__ = "interview_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True, index=True)
    application_id = Column(Integer, ForeignKey("applications.id", ondelete="SET NULL"), nullable=True, index=True)
    title = Column(String(255), nullable=False)
    company = Column(String(255), nullable=True)
    provider = Column(String(50), nullable=False, default="ollama")  # ollama | deterministic
    model = Column(String(120), nullable=True)
    generation_status = Column(String(50), nullable=False, default="pending")
    error_message = Column(Text, nullable=True)
    skill_gap_snapshot = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    questions = relationship(
        "InterviewQuestion",
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="InterviewQuestion.question_index.asc(), InterviewQuestion.id.asc()",
    )


class InterviewQuestion(Base):
    __tablename__ = "interview_questions"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    question_index = Column(Integer, nullable=False, default=0)
    category = Column(String(40), nullable=False)  # technical | behavioral | situational | skill_gap | resume_evidence
    difficulty = Column(String(20), nullable=False, default="medium")  # easy | medium | hard
    source = Column(String(20), nullable=False, default="deterministic", server_default="deterministic")  # ollama | deterministic
    question = Column(Text, nullable=False)
    relevant_requirement = Column(String(255), nullable=True)
    why_it_matters = Column(Text, nullable=True)
    answer_guidance = Column(Text, nullable=True)
    verified_evidence = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    session = relationship("InterviewSession", back_populates="questions")
    attempts = relationship(
        "InterviewAttempt",
        back_populates="question",
        cascade="all, delete-orphan",
        order_by="InterviewAttempt.attempt_number.desc(), InterviewAttempt.id.desc()",
    )


class InterviewAttempt(Base):
    __tablename__ = "interview_attempts"
    __table_args__ = (
        UniqueConstraint("question_id", "attempt_number", name="uq_interview_attempts_question_attempt_num"),
    )

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(Integer, ForeignKey("interview_questions.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("interview_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    attempt_number = Column(Integer, nullable=False, default=1)
    answer_text = Column(Text, nullable=False)
    feedback_status = Column(String(40), nullable=False, default="pending")
    feedback = Column(JSON, nullable=True)
    feedback_error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    question = relationship("InterviewQuestion", back_populates="attempts")
