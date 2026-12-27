from datetime import datetime
from typing import Optional
from pydantic import BaseModel


class DocumentCreate(BaseModel):
    filename: str
    original_name: Optional[str] = None
    category: str = "resume"
    file_type: Optional[str] = None
    size_bytes: Optional[int] = None
    is_default: bool = False
    url: Optional[str] = None


class DocumentUpdate(BaseModel):
    original_name: Optional[str] = None
    category: Optional[str] = None
    is_default: Optional[bool] = None


class DocumentOut(DocumentCreate):
    id: int
    user_id: int
    uploaded_at: Optional[datetime] = None

    model_config = {"from_attributes": True}
