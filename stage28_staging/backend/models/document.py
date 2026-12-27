"""Document model."""
from sqlalchemy import Column, Integer, String, Text, ForeignKey, DateTime, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from models.database import Base


class Document(Base):
    __tablename__ = "documents"
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    filename = Column(String(500), nullable=False)
    original_name = Column(String(500))
    category = Column(String(100), default="resume")  # resume, cover_letter, certificate, supporting
    file_type = Column(String(127))
    size_bytes = Column(Integer)
    is_default = Column(Boolean, default=False)
    url = Column(Text)
    stored_path = Column(String(1000), nullable=True)
    file_hash = Column(String(64), nullable=True, index=True)
    idempotency_key = Column(String(128), nullable=True, index=True)
    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())

    user = relationship("User", back_populates="documents")
