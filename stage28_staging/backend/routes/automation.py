"""API routes for ApplyFlow AI Automated Multi-Job Application Engine (Phase 5.8).

Strict safety guarantees:
- User-scoped ownership on every query & mutation (cross-user returns 404)
- Rejects password/credential keys in settings & provide-info payloads with HTTP 422
- Never fabricates submissions; confirmation_reference/evidence come strictly from browser verification
- Preserves SSRF safety on URL validation (test-only loopback opt-in via env flag)
"""
from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from config import settings
from models.application import Application, ApplicationEvent
from models.automation import AutomationRunItem, AutomationSettings
from models.database import SessionLocal, get_db
from models.job import Job
from models.user import User
from security.dependencies import get_current_user
from services.automation.queue_manager import (
    get_or_create_settings,
    process_queued_items_for_user,
    recover_stale_in_flight_items,
    spawn_background_processing,
)
from services.job_extractor import classify_job_url
from services.url_validator import normalize_job_url, validate_url

router = APIRouter()

CREDENTIAL_KEY_RE = re.compile(
    r"(password|passwd|passcode|otp|mfa|pin|cookie|session_?token|secret|api_?key|ssn|cvv|credit_?card)",
    re.I,
)


def _allow_loopback_for_test() -> bool:
    return (os.environ.get("AUTOMATION_ALLOW_LOOPBACK_FOR_TEST") or "").strip().lower() in ("1", "true", "yes")


def _is_loopback_test_url(raw_url: str) -> bool:
    from urllib.parse import urlparse
    try:
        p = urlparse((raw_url or "").strip())
    except ValueError:
        return False
    host = (p.hostname or "").lower().rstrip(".")
    return (p.scheme or "").lower() in ("http", "https") and host in ("127.0.0.1", "localhost", "::1")


def _normalize_batch_url(raw_url: str, allow_lb: bool) -> Optional[str]:
    norm = normalize_job_url(raw_url)
    if norm:
        return norm
    # Only allow ephemeral localhost ports in explicit local test mode
    if allow_lb and _is_loopback_test_url(raw_url):
        from urllib.parse import urlparse, urlunparse
        p = urlparse(raw_url.strip())
        path = (p.path or "/").rstrip("/") or "/"
        return urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", p.query, ""))
    return None


def _reject_credential_keys(data: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    clean: Dict[str, Any] = {}
    for k, v in (data or {}).items():
        ks = str(k or "").strip()
        if not ks:
            continue
        if CREDENTIAL_KEY_RE.search(ks):
            raise HTTPException(
                status_code=422,
                detail=f"ApplyFlow AI never collects or stores credentials or sensitive keys ('{ks}').",
            )
        clean[ks[:64]] = str(v).strip()[:1000] if v is not None else ""
    return clean


def _fallback_evidence_summary(it: AutomationRunItem) -> Dict[str, Any]:
    """Build an honest summary for pre-migration items without inventing verification or screenshots."""
    logs = list(it.field_execution_log or [])
    field_logs = [l for l in logs if l.get("action") in ("fill", "upload", "unsupported", "missing", "skip_sensitive", "escalate")]
    filled_unver = sum(1 for l in field_logs if l.get("status") == "filled" and not l.get("dom_verified"))
    filled_ver = sum(1 for l in field_logs if l.get("status") == "filled" and l.get("dom_verified"))
    missing_cnt = len(it.missing_fields or [])
    failed_cnt = sum(1 for l in field_logs if l.get("status") == "error")
    reason = it.manual_review_reason or it.last_error
    doc_up = [l for l in field_logs if l.get("action") == "upload"]
    doc_info = {
        "selected_filename": doc_up[-1].get("value") if doc_up else None,
        "attempted": bool(doc_up),
        "status": ("filled_verified" if doc_up[-1].get("dom_verified") else "filled_unverified") if doc_up else "not_recorded",
        "verified": bool(doc_up[-1].get("dom_verified")) if doc_up else False,
        "reason": None if doc_up else "This run completed before field-level evidence tracking was enabled.",
    }
    return {
        "total_fields": len(field_logs),
        "filled_count": filled_ver + filled_unver,
        "verified_count": filled_ver,
        "unverified_count": filled_unver,
        "missing_count": missing_cnt,
        "unsupported_count": 0,
        "failed_count": failed_cnt,
        "not_attempted_count": 0,
        "document_upload": doc_info,
        "ai_answers": [],
        "manual_review": {
            "reason": reason,
            "what_completed": [f"Recorded {filled_ver + filled_unver} fill attempt(s) before pausing."] if (filled_ver + filled_unver) else [],
            "what_could_not_complete": [reason] if reason else [],
            "why_paused": reason,
            "fields_requiring_attention": list(it.missing_fields or []),
            "next_steps": [
                "Click Retry to re-run with updated Google Forms ARIA detection, DOM verification, and screenshot capture.",
                "Or open the original application directly in your browser (prior session values may not be retained).",
            ],
        },
    }


def _public_screenshots(it: AutomationRunItem) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for s in (it.screenshots or []):
        if not isinstance(s, dict):
            continue
        has_file = bool(s.get("stored_path") and not s.get("error"))
        out.append({
            "id": s.get("id"),
            "kind": s.get("kind"),
            "label": s.get("label"),
            "url": f"/automation/queue/{it.id}/screenshots/{s.get('id')}" if has_file else None,
            "page_url": s.get("page_url"),
            "captured_at": s.get("captured_at"),
            "size_bytes": s.get("size_bytes") or 0,
            "available": has_file,
            "error": s.get("error"),
        })
    return out


def _serialize_item(it: AutomationRunItem, include_log: bool = False) -> Dict[str, Any]:
    ev = it.evidence_summary if isinstance(it.evidence_summary, dict) and it.evidence_summary else _fallback_evidence_summary(it)
    shots = _public_screenshots(it)
    d = {
        "id": it.id,
        "job_id": it.job_id,
        "application_id": it.application_id,
        "original_url": it.original_url,
        "normalized_url": it.normalized_url,
        "resolved_url": it.resolved_url,
        "platform": it.platform,
        "adapter_name": it.adapter_name,
        "company": it.company,
        "job_title": it.job_title,
        "processing_status": it.processing_status,
        "retry_count": it.retry_count,
        "max_retries": it.max_retries,
        "last_error": it.last_error,
        "manual_review_reason": it.manual_review_reason or (it.last_error if it.processing_status in ("manual_review_required", "manual_intervention_required", "submission_uncertain") else None),
        "review_status": it.review_status,
        "review_completed_at": it.review_completed_at.isoformat() if it.review_completed_at else None,
        "selected_resume_id": it.selected_resume_id,
        "selected_cover_letter_id": it.selected_cover_letter_id,
        "confirmation_reference": it.confirmation_reference,
        "confirmation_evidence": it.confirmation_evidence,
        "missing_fields": it.missing_fields or [],
        "steps_completed": it.steps_completed,
        "evidence_counts": {
            "total_fields": ev.get("total_fields", 0),
            "filled_count": ev.get("filled_count", 0),
            "verified_count": ev.get("verified_count", 0),
            "unverified_count": ev.get("unverified_count", 0),
            "missing_count": ev.get("missing_count", 0),
            "unsupported_count": ev.get("unsupported_count", 0),
            "failed_count": ev.get("failed_count", 0),
            "document_upload_status": (ev.get("document_upload") or {}).get("status"),
            "screenshots_available": sum(1 for s in shots if s.get("available")),
        },
        "last_executed_at": it.last_executed_at.isoformat() if it.last_executed_at else None,
        "created_at": it.created_at.isoformat() if it.created_at else None,
        "updated_at": it.updated_at.isoformat() if it.updated_at else None,
    }
    if include_log:
        d["extracted_details"] = it.extracted_details or {}
        d["field_execution_log"] = it.field_execution_log or []
        d["evidence_summary"] = ev
        d["screenshots"] = shots
    return d


class AutomationSettingsUpdate(BaseModel):
    auto_submit_enabled: Optional[bool] = None
    max_concurrency: Optional[int] = Field(default=None, ge=1, le=3)
    is_paused: Optional[bool] = None
    saved_answers: Optional[Dict[str, Any]] = None


class BatchUrlsRequest(BaseModel):
    urls: List[str] = Field(min_length=1, max_length=25)
    start_immediately: bool = True
    run_sync: bool = False  # Deterministic option for automated verification


class ProvideInfoRequest(BaseModel):
    answers: Dict[str, Any] = Field(min_length=1)
    resume_processing: bool = True
    run_sync: bool = False


@router.get("/settings")
def get_automation_settings(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    s = get_or_create_settings(db, user.id)
    return {
        "auto_submit_enabled": bool(s.auto_submit_enabled),
        "auto_submit_authorized_at": s.auto_submit_authorized_at.isoformat() if s.auto_submit_authorized_at else None,
        "max_concurrency": s.max_concurrency,
        "is_paused": bool(s.is_paused),
        "saved_answers": s.saved_answers or {},
    }


@router.patch("/settings")
def update_automation_settings(
    payload: AutomationSettingsUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    s = get_or_create_settings(db, user.id)
    if payload.auto_submit_enabled is not None:
        s.auto_submit_enabled = bool(payload.auto_submit_enabled)
        s.auto_submit_authorized_at = datetime.now(timezone.utc) if s.auto_submit_enabled else None
    if payload.max_concurrency is not None:
        s.max_concurrency = max(1, min(3, int(payload.max_concurrency)))
    if payload.is_paused is not None:
        s.is_paused = bool(payload.is_paused)
    if payload.saved_answers is not None:
        clean = _reject_credential_keys(payload.saved_answers)
        merged = dict(s.saved_answers or {})
        merged.update(clean)
        s.saved_answers = merged
    db.commit()
    db.refresh(s)
    return {
        "auto_submit_enabled": bool(s.auto_submit_enabled),
        "auto_submit_authorized_at": s.auto_submit_authorized_at.isoformat() if s.auto_submit_authorized_at else None,
        "max_concurrency": s.max_concurrency,
        "is_paused": bool(s.is_paused),
        "saved_answers": s.saved_answers or {},
    }


@router.post("/batch")
def submit_automation_batch(
    payload: BatchUrlsRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Validate, deduplicate, enqueue 1..25 job application URLs and optionally start automation."""
    settings_row = get_or_create_settings(db, user.id)
    allow_lb = _allow_loopback_for_test()
    seen_norm = set()
    accepted: List[Dict[str, Any]] = []
    skipped_duplicates: List[str] = []
    rejected: List[Dict[str, str]] = []
    created_ids: List[int] = []

    for raw in payload.urls:
        raw_clean = (raw or "").strip()
        if not raw_clean:
            continue
        norm = _normalize_batch_url(raw_clean, allow_lb)
        if not norm:
            rejected.append({"url": raw_clean, "reason": "Invalid HTTP/HTTPS URL syntax."})
            continue
        if norm in seen_norm:
            skipped_duplicates.append(raw_clean)
            continue
        seen_norm.add(norm)

        # Enforce SSRF safety strictly unless loopback test mode is explicitly enabled
        if not (allow_lb and _is_loopback_test_url(norm)):
            vr = validate_url(raw_clean, check_reachability=False)
            if not vr.get("save_allowed"):
                rejected.append({"url": raw_clean, "reason": vr.get("message") or "URL blocked by security policy."})
                continue

        # Skip if already actively queued/verified for this user
        existing_item = (
            db.query(AutomationRunItem)
            .filter(
                AutomationRunItem.user_id == user.id,
                AutomationRunItem.normalized_url == norm,
                AutomationRunItem.processing_status.notin_(("cancelled", "failed")),
            )
            .first()
        )
        if existing_item:
            skipped_duplicates.append(raw_clean)
            continue

        # Ensure linked Job and Application records exist
        job = db.query(Job).filter(Job.user_id == user.id, Job.normalized_url == norm).first()
        cls_info = classify_job_url(norm)
        if not job:
            job = Job(
                user_id=user.id,
                url=raw_clean,
                normalized_url=norm,
                source=cls_info.get("platform") or "Career Site",
                url_classification=cls_info.get("url_classification"),
                url_status="pending",
                extraction_status="pending",
                analysis_status="pending",
            )
            db.add(job)
            db.flush()

        app = db.query(Application).filter(Application.user_id == user.id, Application.job_id == job.id).first()
        if not app:
            app = Application(
                user_id=user.id,
                job_id=job.id,
                company=job.company,
                title=job.title or "Queued Application",
                job_url=raw_clean,
                status="queued",
                current_stage="automation_queued",
            )
            db.add(app)
            db.flush()
            db.add(ApplicationEvent(
                application_id=app.id,
                user_id=user.id,
                event_type="automation_queued",
                stage="queued",
                message="Added to Automated Multi-Job Application Queue.",
            ))

        item = AutomationRunItem(
            user_id=user.id,
            job_id=job.id,
            application_id=app.id,
            original_url=raw_clean,
            normalized_url=norm,
            platform=cls_info.get("platform") or "Career Site",
            company=job.company,
            job_title=job.title,
            processing_status="queued",
        )
        db.add(item)
        db.flush()
        created_ids.append(item.id)
        accepted.append(_serialize_item(item))

    db.commit()

    processed_results: List[Dict[str, Any]] = []
    if payload.start_immediately and created_ids and not settings_row.is_paused:
        if payload.run_sync:
            bind = db.get_bind()
            from sqlalchemy.orm import sessionmaker
            sf = sessionmaker(bind=bind, autocommit=False, autoflush=False)
            processed_results = process_queued_items_for_user(
                user.id,
                item_ids=created_ids,
                session_factory=sf,
                allow_loopback_for_test=allow_lb,
            )
        else:
            spawn_background_processing(user.id, item_ids=created_ids)

    return {
        "accepted_count": len(accepted),
        "accepted": accepted,
        "skipped_duplicates": skipped_duplicates,
        "rejected": rejected,
        "auto_submit_enabled": bool(settings_row.auto_submit_enabled),
        "is_paused": bool(settings_row.is_paused),
        "processed_sync": processed_results,
    }


@router.get("/queue")
def get_automation_queue(
    status: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return user-scoped dashboard counters and paginated automation run items."""
    all_rows = (
        db.query(AutomationRunItem)
        .filter(AutomationRunItem.user_id == user.id)
        .order_by(AutomationRunItem.id.desc())
        .all()
    )

    counts = {
        "total_links": len(all_rows),
        "queued": 0,
        "processing": 0,
        "ready_to_submit": 0,
        "submitted_verified": 0,
        "submission_uncertain": 0,
        "awaiting_student_information": 0,
        "login_required": 0,
        "manual_intervention_required": 0,
        "failed": 0,
        "cancelled": 0,
    }
    in_flight = {"validating", "opening", "extracting", "form_detected", "mapping_fields", "filling", "validating_form", "submitting"}
    manual_statuses = {"manual_review_required", "manual_intervention_required"}
    for r in all_rows:
        st = r.processing_status
        if st in in_flight:
            counts["processing"] += 1
        elif st in manual_statuses:
            counts["manual_intervention_required"] += 1
        elif st in counts:
            counts[st] += 1

    filtered = all_rows
    if status and status != "all":
        if status == "processing":
            filtered = [r for r in all_rows if r.processing_status in in_flight]
        elif status in ("manual_review_required", "manual_intervention_required"):
            filtered = [r for r in all_rows if r.processing_status in manual_statuses]
        else:
            filtered = [r for r in all_rows if r.processing_status == status]

    page = filtered[offset: offset + limit]
    s = get_or_create_settings(db, user.id)
    return {
        "counts": counts,
        "settings": {
            "auto_submit_enabled": bool(s.auto_submit_enabled),
            "max_concurrency": s.max_concurrency,
            "is_paused": bool(s.is_paused),
        },
        "total": len(filtered),
        "items": [_serialize_item(it) for it in page],
    }


@router.get("/queue/{item_id}")
def get_automation_item(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")
    return _serialize_item(it, include_log=True)


@router.get("/queue/{item_id}/evidence")
def get_automation_evidence(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return full user-scoped evidence report for an automation run item."""
    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")
    serialized = _serialize_item(it, include_log=True)
    return {
        "application": {
            "id": serialized["id"],
            "job_title": serialized["job_title"],
            "company": serialized["company"],
            "original_url": serialized["original_url"],
            "resolved_url": serialized["resolved_url"],
            "platform": serialized["platform"],
            "adapter_name": serialized["adapter_name"],
            "processing_status": serialized["processing_status"],
            "review_status": serialized["review_status"],
            "review_completed_at": serialized["review_completed_at"],
            "steps_completed": serialized["steps_completed"],
            "last_executed_at": serialized["last_executed_at"],
            "confirmation_reference": serialized["confirmation_reference"],
            "confirmation_evidence": serialized["confirmation_evidence"],
            "browser_session_active": False,
        },
        "evidence_summary": serialized["evidence_summary"],
        "field_execution_log": serialized["field_execution_log"],
        "screenshots": serialized["screenshots"],
        "missing_fields": serialized["missing_fields"],
    }


@router.get("/queue/{item_id}/screenshots/{shot_id}")
def get_automation_screenshot(
    item_id: int,
    shot_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Serve a user-owned screenshot securely with path containment and private cache headers."""
    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")
    shot = next((s for s in (it.screenshots or []) if isinstance(s, dict) and s.get("id") == shot_id), None)
    if not shot or not shot.get("stored_path") or shot.get("error"):
        raise HTTPException(status_code=404, detail="Screenshot evidence not available")
    upload_root = Path(settings.UPLOAD_DIR).resolve()
    candidate = Path(str(shot["stored_path"])).resolve()
    if not candidate.is_relative_to(upload_root) or not candidate.is_file():
        raise HTTPException(status_code=404, detail="Screenshot file not found")
    return FileResponse(
        path=str(candidate),
        media_type="image/png",
        headers={
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
        },
    )


class CompleteReviewRequest(BaseModel):
    note: Optional[str] = Field(default=None, max_length=500)


@router.post("/queue/{item_id}/complete-review")
def complete_manual_review(
    item_id: int,
    payload: CompleteReviewRequest = CompleteReviewRequest(),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Mark manual review completed without falsely claiming the application was submitted."""
    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")
    if it.processing_status == "submitted_verified":
        raise HTTPException(status_code=409, detail="Application is already verified as submitted.")
    it.review_status = "review_completed"
    it.review_completed_at = datetime.now(timezone.utc)
    if payload.note:
        it.last_error = f"Manual review completed: {payload.note.strip()}"
    db.commit()
    db.refresh(it)
    return _serialize_item(it, include_log=True)


@router.post("/queue/{item_id}/provide-info")
def provide_missing_info(
    item_id: int,
    payload: ProvideInfoRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Save reusable non-credential student information and resume processing."""
    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")

    clean_answers = _reject_credential_keys(payload.answers)
    s = get_or_create_settings(db, user.id)
    merged = dict(s.saved_answers or {})
    merged.update(clean_answers)
    s.saved_answers = merged

    it.processing_status = "queued"
    it.missing_fields = []
    it.last_error = None
    db.commit()

    processed = []
    if payload.resume_processing and not s.is_paused:
        if payload.run_sync:
            bind = db.get_bind()
            from sqlalchemy.orm import sessionmaker
            sf = sessionmaker(bind=bind, autocommit=False, autoflush=False)
            processed = process_queued_items_for_user(
                user.id,
                item_ids=[it.id],
                session_factory=sf,
                allow_loopback_for_test=_allow_loopback_for_test(),
            )
            db.expire_all()
            it = db.query(AutomationRunItem).filter(AutomationRunItem.id == item_id).first()
        else:
            spawn_background_processing(user.id, item_ids=[it.id])

    return {
        "item": _serialize_item(it, include_log=True),
        "saved_keys": list(clean_answers.keys()),
        "processed_sync": processed,
    }


@router.post("/queue/{item_id}/retry")
def retry_automation_item(
    item_id: int,
    run_sync: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")
    if it.processing_status == "submitted_verified":
        raise HTTPException(status_code=409, detail="This application is already verified as submitted.")
    it.retry_count = int(it.retry_count or 0) + 1
    it.processing_status = "queued"
    it.last_error = None
    it.missing_fields = []
    db.commit()

    s = get_or_create_settings(db, user.id)
    if not s.is_paused:
        if run_sync:
            bind = db.get_bind()
            from sqlalchemy.orm import sessionmaker
            sf = sessionmaker(bind=bind, autocommit=False, autoflush=False)
            process_queued_items_for_user(
                user.id,
                item_ids=[it.id],
                session_factory=sf,
                allow_loopback_for_test=_allow_loopback_for_test(),
            )
            db.expire_all()
            it = db.query(AutomationRunItem).filter(AutomationRunItem.id == item_id).first()
        else:
            spawn_background_processing(user.id, item_ids=[it.id])
    return _serialize_item(it, include_log=True)


@router.post("/queue/{item_id}/cancel")
def cancel_automation_item(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")
    if it.processing_status == "submitted_verified":
        raise HTTPException(status_code=409, detail="Cannot cancel a verified submitted application.")
    it.processing_status = "cancelled"
    it.last_error = "Cancelled by user."
    db.commit()
    return _serialize_item(it)


@router.delete("/queue/{item_id}")
def delete_automation_item(
    item_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Remove a job link (and its automation screenshots/logs) from the user's automation queue."""
    import shutil
    from config import settings

    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")

    in_flight = {"validating", "opening", "extracting", "form_detected", "mapping_fields", "filling", "validating_form", "submitting"}
    if it.processing_status in in_flight:
        raise HTTPException(status_code=409, detail="This job link is currently running. Cancel it before deleting.")

    orig_url = it.original_url
    title = it.job_title or it.company or orig_url

    # Clean up stored screenshots strictly inside UPLOAD_DIR/automation_screenshots/
    try:
        shots_root = (Path(settings.UPLOAD_DIR).resolve() / "automation_screenshots").resolve()
        item_dir = (shots_root / f"user_{user.id}" / f"item_{item_id}").resolve()
        if item_dir.is_relative_to(shots_root) and item_dir.is_dir():
            shutil.rmtree(item_dir, ignore_errors=True)
    except Exception:
        pass

    db.delete(it)
    db.commit()
    return {"deleted": True, "id": item_id, "title": title, "original_url": orig_url}


@router.post("/pause")
def pause_automation(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    s = get_or_create_settings(db, user.id)
    s.is_paused = True
    db.commit()
    return {"is_paused": True}


@router.post("/resume")
def resume_automation(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    s = get_or_create_settings(db, user.id)
    s.is_paused = False
    db.commit()
    spawn_background_processing(user.id)
    return {"is_paused": False}


@router.post("/process-now")
def process_now(
    run_sync: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    recover_stale_in_flight_items(db, user_id=user.id)
    s = get_or_create_settings(db, user.id)
    if s.is_paused:
        raise HTTPException(status_code=409, detail="Automation queue is currently paused.")
    if run_sync:
        bind = db.get_bind()
        from sqlalchemy.orm import sessionmaker
        sf = sessionmaker(bind=bind, autocommit=False, autoflush=False)
        res = process_queued_items_for_user(
            user.id,
            session_factory=sf,
            allow_loopback_for_test=_allow_loopback_for_test(),
        )
        return {"started": True, "mode": "sync", "results": res}
    spawn_background_processing(user.id)
    return {"started": True, "mode": "background"}


class DraftAnswerRequest(BaseModel):
    question: str = Field(min_length=3, max_length=500)


@router.post("/queue/{item_id}/draft-answer")
def draft_question_answer(
    item_id: int,
    payload: DraftAnswerRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Generate a grounded screening answer via local Ollama (`applyflow-answerer` / `qwen2.5:3b`)."""
    from models.document import Document
    from models.profile import Profile
    from services.automation.answer_engine import answer_screening_question
    from services.automation.document_selector import select_documents_for_job
    from services.automation.queue_manager import _build_profile_summary

    it = db.query(AutomationRunItem).filter(
        AutomationRunItem.id == item_id,
        AutomationRunItem.user_id == user.id,
    ).first()
    if not it:
        raise HTTPException(status_code=404, detail="Automation item not found")

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    docs = db.query(Document).filter(Document.user_id == user.id).all()
    picked = select_documents_for_job(
        docs,
        job_text=f"{it.job_title or ''} {it.company or ''}",
        preferred_resume_id=it.selected_resume_id,
        preferred_cover_letter_id=it.selected_cover_letter_id,
    )
    summary = _build_profile_summary(profile, picked.get("resume"))
    res = answer_screening_question(
        payload.question.strip(),
        summary,
        {"title": it.job_title or "", "company": it.company or ""},
    )
    return {
        "answer": res.get("answer"),
        "escalate": bool(res.get("escalate")),
        "source": res.get("source"),
        "evidence_used": res.get("evidence_used") or [],
        "reason": res.get("reason"),
    }


class OpenBrowserSessionRequest(BaseModel):
    browser: Optional[str] = Field(default=None, max_length=24)


@router.get("/browser-session/status")
def get_browser_session(user: User = Depends(get_current_user)):
    """Return installed desktop browsers and isolated sign-in-once session status."""
    from services.automation.browser_session import get_browser_session_status
    return get_browser_session_status(user.id)


@router.post("/browser-session/open")
def launch_browser_session(
    payload: OpenBrowserSessionRequest = OpenBrowserSessionRequest(),
    user: User = Depends(get_current_user),
):
    """Open a real Chrome/Edge/Brave/Opera window against this user's isolated ApplyFlow profile."""
    from services.automation.browser_session import open_signin_browser
    try:
        return open_signin_browser(user.id, browser_id=payload.browser)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.delete("/browser-session")
def delete_browser_session(user: User = Depends(get_current_user)):
    """Clear this user's saved isolated browser session."""
    from services.automation.browser_session import clear_user_session
    try:
        return clear_user_session(user.id)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
