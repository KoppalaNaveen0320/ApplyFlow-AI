"""Shared database-backed authentication rate-limit bucket model (multi-worker safe)."""
from sqlalchemy import Column, DateTime, Integer, String, func
from models.database import Base


class AuthRateLimitBucket(Base):
    __tablename__ = "auth_rate_limits"

    bucket_key = Column(String(255), primary_key=True, index=True)
    attempt_count = Column(Integer, nullable=False, default=0)
    window_started_at = Column(DateTime(timezone=True), nullable=False)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
