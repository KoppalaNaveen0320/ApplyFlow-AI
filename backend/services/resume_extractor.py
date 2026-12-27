"""Safe, PII-redacted resume text extractor for uploaded documents (.pdf, .docx, .txt)."""
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import xml.etree.ElementTree as ET
import zipfile

from pypdf import PdfReader


_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(r"(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}|\d{10,12})")


def _redact_pii(text: str, *, preserve_newlines: bool = False) -> str:
    cleaned = _EMAIL_RE.sub("[redacted-email]", text)
    cleaned = _PHONE_RE.sub("[redacted-phone]", cleaned)
    if preserve_newlines:
        lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
        return "\n".join(ln for ln in lines if ln).strip()
    return re.sub(r"\s+", " ", cleaned).strip()


def extract_raw_text_from_file(path: Path, max_chars: int = 8000) -> str:
    """Extract readable plain text preserving newlines and contact info strictly for self-owned profile import."""
    if not path.is_file():
        return ""
    ext = path.suffix.lower()
    raw_text = ""
    try:
        if ext == ".txt":
            raw_text = path.read_text(encoding="utf-8", errors="ignore")
        elif ext == ".docx":
            with zipfile.ZipFile(path, "r") as zf:
                if "word/document.xml" in zf.namelist():
                    root = ET.fromstring(zf.read("word/document.xml"))
                    paragraphs = []
                    for p in root.iter():
                        if p.tag.endswith("}p"):
                            segs = [e.text for e in p.iter() if e.tag.endswith("}t") and e.text]
                            if segs:
                                paragraphs.append("".join(segs))
                    raw_text = "\n".join(paragraphs)
        elif ext == ".pdf":
            reader = PdfReader(str(path))
            pages = []
            for page in reader.pages[:6]:
                txt = page.extract_text() or ""
                if txt.strip():
                    pages.append(txt)
            raw_text = "\n".join(pages)
    except Exception:
        return ""
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in raw_text.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()[:max_chars]


def extract_text_from_file(path: Path, max_chars: int = 2400, *, preserve_newlines: bool = False) -> str:
    """Extract readable plain text from .txt, .docx, or .pdf without inventing missing content."""
    if not path.is_file():
        return ""
    ext = path.suffix.lower()
    raw_text = ""

    try:
        if ext == ".txt":
            raw_text = path.read_text(encoding="utf-8", errors="ignore")
        elif ext == ".docx":
            with zipfile.ZipFile(path, "r") as zf:
                if "word/document.xml" in zf.namelist():
                    xml_bytes = zf.read("word/document.xml")
                    root = ET.fromstring(xml_bytes)
                    if preserve_newlines:
                        paragraphs = []
                        for p in root.iter():
                            if p.tag.endswith("}p"):
                                segs = [e.text for e in p.iter() if e.tag.endswith("}t") and e.text]
                                if segs:
                                    paragraphs.append("".join(segs))
                        raw_text = "\n".join(paragraphs)
                    else:
                        parts = [elem.text for elem in root.iter() if elem.tag.endswith("}t") and elem.text]
                        raw_text = " ".join(parts)
        elif ext == ".pdf":
            reader = PdfReader(str(path))
            pages = []
            for page in reader.pages[:6]:
                txt = page.extract_text() or ""
                if txt.strip():
                    pages.append(txt)
            raw_text = "\n".join(pages)
    except Exception:
        return ""

    if not raw_text.strip():
        return ""
    return _redact_pii(raw_text, preserve_newlines=preserve_newlines)[:max_chars]


def extract_user_resume_context(
    documents: Optional[List[Any]],
    max_chars: int = 2400,
    *,
    preserve_newlines: bool = False,
) -> Dict[str, Any]:
    """Extract verified text from the candidate's default or most recent resume document."""
    resumes = [d for d in (documents or []) if getattr(d, "category", None) == "resume"]
    if not resumes:
        return {
            "has_resume": False,
            "document_id": None,
            "original_name": None,
            "file_hash": None,
            "extracted_text": "",
            "extraction_note": "No resume document uploaded.",
        }

    # Prioritize default resume, then most recently uploaded
    resumes_sorted = sorted(
        resumes,
        key=lambda d: (bool(getattr(d, "is_default", False)), getattr(d, "id", 0)),
        reverse=True,
    )
    for doc in resumes_sorted:
        stored = getattr(doc, "stored_path", None)
        if not stored:
            continue
        text = extract_text_from_file(Path(stored), max_chars=max_chars, preserve_newlines=preserve_newlines)
        if text:
            return {
                "has_resume": True,
                "document_id": doc.id,
                "original_name": doc.original_name or doc.filename,
                "file_hash": getattr(doc, "file_hash", None),
                "extracted_text": text,
                "extraction_note": "Extracted from uploaded resume.",
            }

    primary = resumes_sorted[0]
    return {
        "has_resume": True,
        "document_id": primary.id,
        "original_name": primary.original_name or primary.filename,
        "file_hash": getattr(primary, "file_hash", None),
        "extracted_text": "",
        "extraction_note": "Resume file is uploaded, but no machine-readable text could be extracted (e.g. image/scanned or unsupported format).",
    }
