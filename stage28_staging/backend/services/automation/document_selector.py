"""Safe Document Studio selector & path-containment verifier for automated form uploads.

Never modifies original resume/cover-letter files and validates every path stays strictly
inside the configured upload root before passing to Playwright file upload controls.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional

from config import settings

ALLOWED_EXTENSIONS = {".pdf", ".docx", ".doc", ".txt"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB


def _safe_existing_file(stored_path: Optional[str]) -> Optional[Path]:
    if not stored_path:
        return None
    try:
        upload_root = Path(settings.UPLOAD_DIR).resolve()
        candidate = Path(stored_path).resolve()
        if not candidate.is_relative_to(upload_root):
            return None
        if not candidate.is_file():
            return None
        if candidate.suffix.lower() not in ALLOWED_EXTENSIONS:
            return None
        if candidate.stat().st_size <= 0 or candidate.stat().st_size > MAX_UPLOAD_BYTES:
            return None
        return candidate
    except Exception:
        return None


def select_documents_for_job(
    documents: List[Any],
    job_text: str = "",
    *,
    preferred_resume_id: Optional[int] = None,
    preferred_cover_letter_id: Optional[int] = None,
) -> Dict[str, Optional[Dict[str, Any]]]:
    """Select the safest matching resume and optional cover letter from user's Document Studio."""
    resumes = [d for d in documents if str(getattr(d, "category", "") or "").strip().lower() in ("resume", "cv")]
    covers = [d for d in documents if str(getattr(d, "category", "") or "").strip().lower() in ("cover_letter", "cover-letter")]

    def _pick(items: List[Any], pref_id: Optional[int]) -> Optional[Dict[str, Any]]:
        if not items:
            return None
        ordered: List[Any] = []
        if pref_id:
            ordered.extend(d for d in items if d.id == pref_id)
        ordered.extend(d for d in items if getattr(d, "is_default", False) and d not in ordered)
        # Prefer PDFs for ATS compatibility, then keyword overlap with job_text
        jt = (job_text or "").lower()
        remaining = [d for d in items if d not in ordered]
        remaining.sort(
            key=lambda d: (
                1 if str(getattr(d, "original_name", "") or "").lower().endswith(".pdf") else 0,
                sum(1 for tok in str(getattr(d, "original_name", "") or "").lower().replace("_", " ").replace("-", " ").split() if len(tok) >= 4 and tok in jt),
            ),
            reverse=True,
        )
        ordered.extend(remaining)
        for doc in ordered:
            safe_p = _safe_existing_file(getattr(doc, "stored_path", None))
            if safe_p is not None:
                return {
                    "id": doc.id,
                    "name": getattr(doc, "original_name", None) or getattr(doc, "filename", safe_p.name),
                    "path": str(safe_p),
                    "size_bytes": safe_p.stat().st_size,
                    "category": getattr(doc, "category", "resume"),
                }
        return None

    return {
        "resume": _pick(resumes, preferred_resume_id),
        "cover_letter": _pick(covers, preferred_cover_letter_id),
    }
