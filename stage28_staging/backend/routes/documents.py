"""Document management routes with streaming upload size enforcement, signature checks, and safe preview headers."""
import hashlib
import io
import mimetypes
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Optional
from urllib.parse import quote
from uuid import uuid4
import xml.etree.ElementTree as ET
import zipfile

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse
from pypdf import PdfReader
from sqlalchemy import func
from sqlalchemy.orm import Session

from config import settings
from models.application import Application
from models.database import get_db
from models.document import Document
from models.user import User
from schemas.document import DocumentCreate, DocumentOut, DocumentUpdate
from security.dependencies import get_current_user

router = APIRouter()

ALLOWED_CATEGORIES = {"resume", "cover_letter", "certificate", "supporting"}
ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc", ".txt", ".png", ".jpg", ".jpeg"}
ALLOWED_MIME_TYPES = {
    "application/pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
    "text/plain",
    "image/png",
    "image/jpeg",
    "application/octet-stream",
}
PREVIEWABLE_MIME_TYPES = {"application/pdf", "text/plain", "image/png", "image/jpeg"}

DANGEROUS_MAGIC_PREFIXES = (
    b"MZ",                # Windows PE/EXE/DLL
    b"\x7fELF",           # Linux ELF binary
    b"\xca\xfe\xba\xbe",  # Mach-O
    b"\xfe\xed\xfa",      # Mach-O
    b"#!",                # Shell script shebang
)
MAX_DOCX_ENTRIES = 500
MAX_DOCX_UNCOMPRESSED_BYTES = 25 * 1024 * 1024
MAX_DOCX_COMPRESSION_RATIO = 100


def _validate_zip_member_safety(info: zipfile.ZipInfo) -> None:
    """Reject Zip-Slip path traversal, drive/UNC/absolute paths, symlinks, and extreme ratios."""
    raw_name = info.filename or ""
    if not raw_name or "\x00" in raw_name or any(ord(ch) < 32 for ch in raw_name):
        raise HTTPException(status_code=422, detail="DOCX archive contains invalid entry path")
    if raw_name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", raw_name):
        raise HTTPException(status_code=422, detail="DOCX archive contains unsafe absolute or drive path")
    norm = raw_name.replace("\\", "/")
    if norm.startswith("//") or PurePosixPath(norm).is_absolute():
        raise HTTPException(status_code=422, detail="DOCX archive contains unsafe absolute path")
    segments = [seg for seg in norm.split("/") if seg not in ("", ".")]
    if any(seg == ".." for seg in segments):
        raise HTTPException(status_code=422, detail="DOCX archive contains path traversal entry")
    unix_mode = (info.external_attr >> 16) & 0o170000
    if unix_mode == stat.S_IFLNK:
        raise HTTPException(status_code=422, detail="DOCX archive contains unsupported symbolic link")
    if info.file_size < 0 or info.compress_size < 0:
        raise HTTPException(status_code=422, detail="DOCX archive contains invalid entry size metadata")
    if info.compress_size > 0 and (info.file_size / info.compress_size) > MAX_DOCX_COMPRESSION_RATIO:
        raise HTTPException(status_code=422, detail="DOCX archive compression ratio exceeds safe limit")
    if info.compress_size == 0 and info.file_size > 1024:
        raise HTTPException(status_code=422, detail="DOCX archive contains suspicious zero-compressed entry")


def _upload_root() -> Path:
    root = Path(settings.UPLOAD_DIR).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_content_disposition(disposition: str, filename: str) -> str:
    """Build an injection-safe Content-Disposition header with ASCII fallback and RFC 5987 encoding."""
    base = Path((filename or "document").replace("\x00", "")).name or "document"
    cleaned = re.sub(r"[\r\n\x00-\x1f\x7f]+", "", base)
    ascii_safe = cleaned.replace("\\", "_").replace('"', "_")
    ascii_safe = ascii_safe.encode("ascii", errors="ignore").decode("ascii") or "document"
    encoded = quote(cleaned, safe="")
    return f"{disposition}; filename=\"{ascii_safe}\"; filename*=UTF-8''{encoded}"


async def _read_upload_bounded(file: UploadFile, max_bytes: int, chunk_size: int) -> bytes:
    """Stream uploaded file in bounded chunks so oversized uploads fail before full buffering."""
    chunks: list[bytes] = []
    total = 0
    step = max(4096, chunk_size)
    while True:
        chunk = await file.read(step)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File exceeds maximum size limit ({max_bytes // (1024 * 1024)} MB)",
            )
        chunks.append(chunk)
    if total == 0:
        raise HTTPException(status_code=422, detail="Uploaded file is empty")
    return b"".join(chunks)


def _validate_document_signature(ext: str, raw_bytes: bytes) -> None:
    """Validate true binary/structural signatures matching declared extension."""
    for prefix in DANGEROUS_MAGIC_PREFIXES:
        if raw_bytes.startswith(prefix):
            raise HTTPException(status_code=422, detail="Executable or script file content is not permitted")

    if ext == ".pdf":
        if not raw_bytes.lstrip().startswith(b"%PDF-"):
            raise HTTPException(status_code=422, detail="Invalid PDF file signature")
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            if len(reader.pages) < 1:
                raise ValueError("PDF contains zero pages")
        except Exception:
            raise HTTPException(status_code=422, detail="Corrupted or unreadable PDF document")

    elif ext == ".docx":
        if not raw_bytes.startswith((b"PK\x03\x04", b"PK\x05\x06")):
            raise HTTPException(status_code=422, detail="Invalid DOCX ZIP file signature")
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                infos = zf.infolist()
                if len(infos) > MAX_DOCX_ENTRIES:
                    raise HTTPException(status_code=422, detail="DOCX archive exceeds safe entry limit")
                total_uncompressed = 0
                for info in infos:
                    _validate_zip_member_safety(info)
                    total_uncompressed += info.file_size
                if total_uncompressed > MAX_DOCX_UNCOMPRESSED_BYTES:
                    raise HTTPException(status_code=422, detail="DOCX archive exceeds safe uncompressed size limit")
                names = set(zf.namelist())
                if "word/document.xml" not in names or "[Content_Types].xml" not in names:
                    raise ValueError("Missing required DOCX OOXML parts")
                ET.fromstring(zf.read("word/document.xml"))
        except HTTPException:
            raise
        except Exception:
            raise HTTPException(status_code=422, detail="Corrupted or malformed DOCX structure")

    elif ext == ".doc":
        if not raw_bytes.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            raise HTTPException(status_code=422, detail="Invalid legacy DOC OLE2 signature")

    elif ext == ".txt":
        if b"\x00" in raw_bytes:
            raise HTTPException(status_code=422, detail="Binary NUL bytes are not permitted in TXT files")
        try:
            decoded = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            raise HTTPException(status_code=422, detail="TXT files must be valid UTF-8 plain text")
        if not decoded.strip():
            raise HTTPException(status_code=422, detail="Uploaded TXT file contains no readable text")

    elif ext == ".png":
        if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise HTTPException(status_code=422, detail="Invalid PNG image signature")

    elif ext in (".jpg", ".jpeg"):
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise HTTPException(status_code=422, detail="Invalid JPEG image signature")


def _clear_default_for_category(db: Session, user_id: int, category: str, exclude_doc_id: Optional[int] = None) -> None:
    q = db.query(Document).filter(
        Document.user_id == user_id,
        Document.category == category,
        Document.is_default.is_(True),
    )
    if exclude_doc_id is not None:
        q = q.filter(Document.id != exclude_doc_id)
    q.update({Document.is_default: False}, synchronize_session=False)


def _owned_path(doc: Document) -> Path:
    folder = _upload_root() / f"user_{doc.user_id}"
    path = Path(doc.stored_path).resolve() if doc.stored_path else None
    if not path or path.parent != folder or not path.is_file():
        raise HTTPException(status_code=404, detail="Stored document file not found on server")
    return path


def _get_owned_doc(db: Session, doc_id: int, user_id: int) -> Document:
    doc = db.query(Document).filter(Document.id == doc_id, Document.user_id == user_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/summary")
def get_documents_summary(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Exact SQL-aggregated document counts, sizes, default flag, and resume usage counts."""
    rows = (
        db.query(
            Document.category,
            func.count(Document.id),
            func.coalesce(func.sum(Document.size_bytes), 0),
        )
        .filter(Document.user_id == user.id)
        .group_by(Document.category)
        .all()
    )
    counts_by_category = {cat: 0 for cat in sorted(ALLOWED_CATEGORIES)}
    total = 0
    total_size_bytes = 0
    for cat, cnt, sz in rows:
        c_int = int(cnt or 0)
        s_int = int(sz or 0)
        if cat in counts_by_category:
            counts_by_category[cat] = c_int
        total += c_int
        total_size_bytes += s_int

    has_default_resume = (
        db.query(Document.id)
        .filter(
            Document.user_id == user.id,
            Document.category == "resume",
            Document.is_default.is_(True),
        )
        .first()
        is not None
    )

    usage_rows = (
        db.query(Application.selected_resume_id, func.count(Application.id))
        .filter(Application.user_id == user.id, Application.selected_resume_id.isnot(None))
        .group_by(Application.selected_resume_id)
        .all()
    )
    usage_counts = {str(int(doc_id)): int(cnt) for doc_id, cnt in usage_rows if doc_id is not None}

    return {
        "total": total,
        "total_size_bytes": total_size_bytes,
        "counts_by_category": counts_by_category,
        "has_default_resume": has_default_resume,
        "usage_counts": usage_counts,
    }


@router.get("/", response_model=list[DocumentOut])
@router.get("", response_model=list[DocumentOut], include_in_schema=False)
def list_documents(
    response: Response,
    category: Optional[str] = Query(None),
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = db.query(Document).filter(Document.user_id == user.id)
    if category:
        if category not in ALLOWED_CATEGORIES:
            raise HTTPException(status_code=422, detail="Invalid document category")
        query = query.filter(Document.category == category)
    response.headers["X-Total-Count"] = str(query.count())
    query = query.order_by(Document.is_default.desc(), Document.uploaded_at.desc(), Document.id.desc())
    if offset:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
        response.headers["X-Limit"] = str(limit)
        response.headers["X-Offset"] = str(offset)
    return query.all()


@router.post("/upload", response_model=DocumentOut, status_code=201)
async def upload_document(
    file: UploadFile = File(...),
    category: str = Form("resume"),
    is_default: bool = Form(False),
    idempotency_key: Optional[str] = Form(None),
    x_idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if category not in ALLOWED_CATEGORIES:
        raise HTTPException(status_code=422, detail="Category must be resume, cover_letter, certificate, or supporting")

    effective_key = (idempotency_key or x_idempotency_key or "").strip() or None
    if effective_key and len(effective_key) > 128:
        raise HTTPException(status_code=422, detail="Upload identifier must be at most 128 characters")
    if effective_key:
        existing = (
            db.query(Document)
            .filter(Document.user_id == user.id, Document.idempotency_key == effective_key)
            .first()
        )
        if existing:
            return existing

    original_name = Path((file.filename or "document").replace("\x00", "")).name
    ext = Path(original_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=422,
            detail=f"Unsupported file extension '{ext or 'none'}'. Allowed: PDF, DOCX, DOC, TXT, PNG, JPG",
        )

    content_type = (file.content_type or "").split(";")[0].strip().lower()
    if content_type and content_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(status_code=422, detail=f"Unsupported MIME type '{content_type}'")

    # Stream bounded chunks BEFORE full memory buffering + validate true binary/structural signatures
    raw_bytes = await _read_upload_bounded(file, settings.MAX_UPLOAD_BYTES, settings.UPLOAD_CHUNK_BYTES)
    _validate_document_signature(ext, raw_bytes)

    size_bytes = len(raw_bytes)
    file_hash = hashlib.sha256(raw_bytes).hexdigest()
    resolved_mime = content_type
    if not resolved_mime or resolved_mime == "application/octet-stream":
        guessed, _ = mimetypes.guess_type(original_name)
        resolved_mime = guessed or "application/octet-stream"

    user_dir = _upload_root() / f"user_{user.id}"
    user_dir.mkdir(parents=True, exist_ok=True)
    stored_filename = f"{uuid4().hex}{ext}"
    stored_path = (user_dir / stored_filename).resolve()
    temp_path = (user_dir / f".tmp_{uuid4().hex}").resolve()
    if user_dir.resolve() not in stored_path.parents or user_dir.resolve() not in temp_path.parents:
        raise HTTPException(status_code=400, detail="Invalid storage path")

    try:
        temp_path.write_bytes(raw_bytes)
        temp_path.replace(stored_path)
        if is_default:
            _clear_default_for_category(db, user.id, category)

        doc = Document(
            user_id=user.id,
            filename=stored_filename,
            original_name=original_name,
            category=category,
            file_type=resolved_mime,
            size_bytes=size_bytes,
            is_default=bool(is_default),
            stored_path=str(stored_path),
            file_hash=file_hash,
            idempotency_key=effective_key,
        )
        db.add(doc)
        db.flush()
        doc.url = f"/documents/{doc.id}/download"
        db.commit()
    except Exception:
        temp_path.unlink(missing_ok=True)
        stored_path.unlink(missing_ok=True)
        db.rollback()
        raise
    # Once committed, a transient refresh failure must never unlink a persisted file.
    db.refresh(doc)
    return doc


@router.post("/", response_model=DocumentOut, status_code=201)
@router.post("", response_model=DocumentOut, status_code=201, include_in_schema=False)
def create_document(
    data: DocumentCreate,
    x_idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    if data.category not in ALLOWED_CATEGORIES:
        raise HTTPException(status_code=422, detail="Invalid document category")
    effective_key = (x_idempotency_key or "").strip() or None
    if effective_key:
        existing = (
            db.query(Document)
            .filter(Document.user_id == user.id, Document.idempotency_key == effective_key)
            .first()
        )
        if existing:
            return existing

    if data.is_default:
        _clear_default_for_category(db, user.id, data.category)

    document = Document(user_id=user.id, idempotency_key=effective_key, **data.model_dump())
    db.add(document)
    db.commit()
    db.refresh(document)
    return document


@router.get("/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _get_owned_doc(db, doc_id, user.id)


@router.get("/{doc_id}/download")
def download_document(doc_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    doc = _get_owned_doc(db, doc_id, user.id)
    path = _owned_path(doc)
    return FileResponse(
        path=path,
        media_type=doc.file_type or "application/octet-stream",
        headers={"Content-Disposition": _safe_content_disposition("attachment", doc.original_name or doc.filename)},
    )


@router.get("/{doc_id}/preview")
def preview_document(doc_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    doc = _get_owned_doc(db, doc_id, user.id)
    path = _owned_path(doc)
    mime = (doc.file_type or "").lower()
    if mime not in PREVIEWABLE_MIME_TYPES:
        raise HTTPException(
            status_code=415,
            detail="Inline preview is supported for PDF, TXT, PNG, and JPG files. Use Download for Word documents.",
        )
    return FileResponse(
        path=path,
        media_type=mime,
        headers={"Content-Disposition": _safe_content_disposition("inline", doc.original_name or doc.filename)},
    )


@router.patch("/{doc_id}", response_model=DocumentOut)
def update_document(
    doc_id: int,
    updates: DocumentUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    doc = _get_owned_doc(db, doc_id, user.id)
    data = updates.model_dump(exclude_unset=True)
    if "category" in data and data["category"] is not None:
        if data["category"] not in ALLOWED_CATEGORIES:
            raise HTTPException(status_code=422, detail="Invalid document category")
        if doc.category != data["category"]:
            if doc.category == "resume" and db.query(Application.id).filter(
                Application.user_id == user.id, Application.selected_resume_id == doc.id
            ).first():
                raise HTTPException(status_code=409, detail="This resume is linked to applications. Keep its resume category.")
            doc.is_default = False
            doc.category = data["category"]
    if "original_name" in data and data["original_name"] is not None:
        cleaned_name = Path(data["original_name"].strip()).name
        if not cleaned_name:
            raise HTTPException(status_code=422, detail="Document name cannot be empty")
        doc.original_name = cleaned_name
    if "is_default" in data and data["is_default"] is not None:
        if data["is_default"]:
            _clear_default_for_category(db, user.id, doc.category, exclude_doc_id=doc.id)
        doc.is_default = bool(data["is_default"])

    db.commit()
    db.refresh(doc)
    return doc


@router.post("/{doc_id}/default", response_model=DocumentOut)
def set_default_document(doc_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    doc = _get_owned_doc(db, doc_id, user.id)
    _clear_default_for_category(db, user.id, doc.category, exclude_doc_id=doc.id)
    doc.is_default = True
    db.commit()
    db.refresh(doc)
    return doc


@router.post("/{doc_id}/extract-profile")
def extract_profile_from_document(
    doc_id: int,
    apply_to_profile: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Extract structured profile details (name, education, experience, projects, skills, etc.) from an owned resume."""
    from services.resume_extractor import extract_raw_text_from_file
    from services.resume_profile_parser import apply_extracted_profile, extract_profile_from_resume_text

    doc = _get_owned_doc(db, doc_id, user.id)
    if doc.category != "resume":
        raise HTTPException(status_code=422, detail="Select a resume document for profile extraction.")
    path = _owned_path(doc)
    raw_text = extract_raw_text_from_file(path, max_chars=8000)
    if not raw_text.strip():
        raise HTTPException(
            status_code=422,
            detail="Could not read machine-readable text from this resume (scanned/image PDFs cannot be auto-extracted). Choose Enter Details Manually instead.",
        )
    parsed = extract_profile_from_resume_text(raw_text)
    applied_counts = {}
    if apply_to_profile:
        applied_counts = apply_extracted_profile(db, user, parsed["extracted"])
    return {
        "document_id": doc.id,
        "document_name": doc.original_name or doc.filename,
        "extraction_source": parsed["extraction_source"],
        "extracted": parsed["extracted"],
        "applied_counts": applied_counts,
        "applied": bool(apply_to_profile),
    }


@router.delete("/{doc_id}")
def delete_document(doc_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    doc = _get_owned_doc(db, doc_id, user.id)
    stored_path = _owned_path(doc) if doc.stored_path and Path(doc.stored_path).is_file() else None
    db.query(Application).filter(
        Application.user_id == user.id, Application.selected_resume_id == doc.id
    ).update({Application.selected_resume_id: None}, synchronize_session=False)
    db.delete(doc)
    db.commit()
    if stored_path:
        try:
            Path(stored_path).unlink(missing_ok=True)
        except OSError:
            pass
    return {"detail": "Document deleted", "id": doc_id}
