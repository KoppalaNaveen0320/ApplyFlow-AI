"""Persistent bounded-concurrency queue manager for automated multi-job applications.

Guarantees:
- Per-job exception isolation (one failing site never interrupts other queued jobs)
- Bounded concurrency (1..3 workers per user batch)
- Respects pause/cancel flags & account-level auto_submit_enabled authorization
- Crash recovery (resets stale in-flight items cleanly)
- Syncs business Application.status='submitted' ONLY when confirmation is genuinely verified
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import threading
from typing import Any, Dict, List, Optional

from models.application import Application, ApplicationEvent
from models.automation import (
    AutomationRunItem,
    AutomationSettings,
    IN_FLIGHT_AUTOMATION_STATUSES,
)
from models.database import SessionLocal
from models.document import Document
from models.job import Job
from models.profile import Profile
from models.user import User
from services.automation.answer_engine import (
    answer_screening_question,
    choose_grounded_checkbox_options,
    choose_grounded_option,
)
from services.automation.browser_runner import run_application_in_browser
from services.automation.document_selector import select_documents_for_job
from services.automation.profile_mapper import build_student_data_map

_PROCESS_LOCK = threading.Lock()
_ACTIVE_ITEM_IDS = set()


def get_or_create_settings(db, user_id: int) -> AutomationSettings:
    s = db.query(AutomationSettings).filter(AutomationSettings.user_id == user_id).first()
    if not s:
        s = AutomationSettings(
            user_id=user_id,
            auto_submit_enabled=False,
            max_concurrency=2,
            is_paused=False,
            saved_answers={},
        )
        db.add(s)
        db.commit()
        db.refresh(s)
    return s


def recover_stale_in_flight_items(db, user_id: Optional[int] = None) -> int:
    """Safely recover items interrupted mid-run after a crash or restart."""
    q = db.query(AutomationRunItem).filter(
        AutomationRunItem.processing_status.in_(tuple(IN_FLIGHT_AUTOMATION_STATUSES))
    )
    if user_id is not None:
        q = q.filter(AutomationRunItem.user_id == user_id)
    rows = q.all()
    count = 0
    for item in rows:
        if item.id in _ACTIVE_ITEM_IDS:
            continue
        if item.processing_status == "submitting":
            item.processing_status = "submission_uncertain"
            item.last_error = "Process restarted while submitting. Verify directly on the portal before retrying."
        else:
            item.processing_status = "queued"
            item.last_error = "Recovered from interrupted run; queued for safe retry."
        count += 1
    if count:
        db.commit()
    return count


def _sync_business_records(db, item: AutomationRunItem, user: User) -> None:
    """Update linked Job and Application records truthfully from verified automation results."""
    ext = item.extracted_details or {}
    if item.job_id:
        job = db.query(Job).filter(Job.id == item.job_id, Job.user_id == user.id).first()
        if job:
            if not job.title and (ext.get("heading") or ext.get("page_title")):
                job.title = str(ext.get("heading") or ext.get("page_title"))[:255]
                item.job_title = job.title
            if not job.company and ext.get("company"):
                job.company = str(ext.get("company"))[:255]
                item.company = job.company
            if not job.location and ext.get("location"):
                job.location = str(ext.get("location"))[:255]
            if item.platform and not job.source:
                job.source = str(item.platform)[:100]

    if not item.application_id:
        return
    app = db.query(Application).filter(Application.id == item.application_id, Application.user_id == user.id).first()
    if not app:
        return

    st = item.processing_status
    if item.selected_resume_id and not app.selected_resume_id:
        app.selected_resume_id = item.selected_resume_id
    if item.company and not app.company:
        app.company = item.company
    if item.job_title and not app.title:
        app.title = item.job_title

    now = datetime.now(timezone.utc)
    if st == "submitted_verified":
        app.status = "submitted"
        app.current_stage = "submitted_verified"
        app.submitted_at = app.submitted_at or now
        app.consent_confirmed = True
        app.requires_action_reason = None
        msg = f"Automated submission verified on {item.platform or 'portal'}"
        if item.confirmation_reference:
            msg += f" (ref: {item.confirmation_reference})"
        ev = ApplicationEvent(
            application_id=app.id,
            user_id=user.id,
            event_type="automated_submission_verified",
            stage="submitted_verified",
            message=msg,
            idempotency_key=f"auto-submit-verified-{item.id}-{item.retry_count}",
        )
        db.add(ev)
    elif st == "submission_uncertain":
        app.status = "requires_action"
        app.current_stage = "submission_uncertain"
        app.requires_action_reason = item.last_error or "Submission could not be verified automatically."
        db.add(ApplicationEvent(
            application_id=app.id,
            user_id=user.id,
            event_type="submission_uncertain",
            stage="submission_uncertain",
            message=app.requires_action_reason,
        ))
    elif st in ("login_required", "awaiting_student_information", "manual_review_required", "manual_intervention_required"):
        app.status = "requires_action"
        app.current_stage = st
        app.requires_action_reason = item.last_error or f"Paused at {st}."
    elif st == "ready_to_submit":
        app.status = "requires_action"
        app.current_stage = "ready_to_submit"
        app.requires_action_reason = "Form filled and validated. Enable Auto-Submit or open the link to submit."
    elif st == "failed":
        app.status = "failed"
        app.current_stage = "failed"
        app.requires_action_reason = item.last_error
    elif st == "cancelled":
        app.current_stage = "cancelled"


def _build_profile_summary(profile: Optional[Profile], resume_doc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not profile:
        return {}
    resume_excerpt = ""
    if resume_doc and resume_doc.get("path"):
        try:
            from pathlib import Path
            from services.resume_extractor import extract_raw_text_from_file
            resume_excerpt = extract_raw_text_from_file(Path(resume_doc["path"]), max_chars=1800)
        except Exception:
            resume_excerpt = ""
    return {
        "headline": profile.headline,
        "target_role": profile.target_role,
        "experience_level": profile.experience_level,
        "summary": profile.summary,
        "skills": [s.name for s in (profile.skills or []) if s.name][:30],
        "experiences": [
            {
                "title": e.title,
                "company": e.company,
                "description": (e.description or "")[:400],
            }
            for e in (profile.experiences or [])[:6]
        ],
        "projects": [
            {
                "name": pr.name,
                "technologies": pr.technologies,
                "description": (pr.description or "")[:400],
            }
            for pr in (profile.projects or [])[:6]
        ],
        "certifications": [
            {"name": c.name, "issuer": c.issuer, "date": c.date}
            for c in (profile.certifications or [])[:5]
        ],
        "educations": [
            {"institution": ed.institution, "degree": ed.degree, "field": ed.field_of_study, "gpa": ed.gpa}
            for ed in (profile.educations or [])[:3]
        ],
        "resume_excerpt": resume_excerpt[:1800],
    }


def process_single_item(
    item_id: int,
    *,
    session_factory=SessionLocal,
    allow_loopback_for_test: bool = False,
    answer_transport=None,
) -> Optional[Dict[str, Any]]:
    """Run one queued item end-to-end with isolated DB session and exception safety."""
    with _PROCESS_LOCK:
        if item_id in _ACTIVE_ITEM_IDS:
            return None
        _ACTIVE_ITEM_IDS.add(item_id)

    db = session_factory()
    try:
        item = db.query(AutomationRunItem).filter(AutomationRunItem.id == item_id).first()
        if not item:
            return None
        if item.processing_status in ("cancelled", "submitted_verified"):
            return {"id": item.id, "status": item.processing_status}

        settings_row = get_or_create_settings(db, item.user_id)
        if settings_row.is_paused:
            return {"id": item.id, "status": "paused"}

        user = db.query(User).filter(User.id == item.user_id).first()
        if not user:
            return None
        profile = db.query(Profile).filter(Profile.user_id == user.id).first()
        docs = db.query(Document).filter(Document.user_id == user.id).all()

        # Clear stale run artifacts on start/retry so the live modal never flashes old screenshots
        item.field_execution_log = []
        item.screenshots = []
        item.missing_fields = []
        item.steps_completed = 0
        item.last_error = None
        db.commit()

        student_data = build_student_data_map(user, profile, settings_row.saved_answers or {})
        jt = (item.job_title or "").strip()
        if jt and not jt.lower().startswith(("http://", "https://")) and jt.lower() not in ("sign in", "log in", "google accounts", "google forms: sign-in"):
            student_data["applying_position"] = (jt, "queue:job_title")
        job_text = f"{item.job_title or ''} {item.company or ''}"
        picked_docs = select_documents_for_job(
            docs,
            job_text=job_text,
            preferred_resume_id=item.selected_resume_id,
            preferred_cover_letter_id=item.selected_cover_letter_id,
        )
        if picked_docs.get("resume"):
            item.selected_resume_id = picked_docs["resume"]["id"]
        if picked_docs.get("cover_letter"):
            item.selected_cover_letter_id = picked_docs["cover_letter"]["id"]

        profile_summary = _build_profile_summary(profile, picked_docs.get("resume"))
        raw_jt = (item.job_title or "").strip()
        safe_jt = "" if raw_jt.lower() in ("sign in", "log in", "google accounts", "google forms: sign-in") else raw_jt
        job_ctx = {"title": safe_jt, "company": item.company or ""}

        # Pass verified skills/resume corpus into mapper for multi-select skill/tool checkboxes (Feature 2)
        corpus_parts = [
            str(profile_summary.get("summary") or ""),
            " ".join(str(s) for s in (profile_summary.get("skills") or [])),
            " ".join(f"{e.get('title', '')} {e.get('description', '')}" for e in (profile_summary.get("experiences") or [])),
            " ".join(f"{pr.get('name', '')} {pr.get('technologies', '')} {pr.get('description', '')}" for pr in (profile_summary.get("projects") or [])),
            " ".join(f"{c.get('name', '')} {c.get('issuer', '')}" for c in (profile_summary.get("certifications") or [])),
            str(profile_summary.get("resume_excerpt") or ""),
        ]
        student_data["_verified_skills"] = (list(profile_summary.get("skills") or []), "profile:skills")
        student_data["_verified_skill_corpus"] = (" ".join(corpus_parts), "resume:verified_corpus")
        student_data["_verified_experiences"] = (list(profile_summary.get("experiences") or []), "profile:experiences")
        student_data["_job_context_text"] = (job_text, "queue:job_context")

        def _answer_gen(question: str) -> Dict[str, Any]:
            eff_ctx = dict(job_ctx)
            if not eff_ctx.get("title") and "_job_context_title" in student_data:
                eff_ctx["title"] = str(student_data["_job_context_title"][0] or "")
            return answer_screening_question(
                question,
                profile_summary,
                eff_ctx,
                transport=answer_transport,
            )

        def _choice_sel(question: str, options: List[str]) -> Dict[str, Any]:
            eff_ctx = dict(job_ctx)
            if not eff_ctx.get("title") and "_job_context_title" in student_data:
                eff_ctx["title"] = str(student_data["_job_context_title"][0] or "")
            return choose_grounded_option(
                question,
                options,
                profile_summary,
                eff_ctx,
                transport=answer_transport,
            )

        def _checkbox_sel(question: str, options: List[str]) -> Dict[str, Any]:
            eff_ctx = dict(job_ctx)
            if not eff_ctx.get("title") and "_job_context_title" in student_data:
                eff_ctx["title"] = str(student_data["_job_context_title"][0] or "")
            return choose_grounded_checkbox_options(
                question,
                options,
                profile_summary,
                eff_ctx,
                transport=answer_transport,
            )

        def _on_status(st: str, partial_log=None, cur_steps: Optional[int] = None, partial_shots=None) -> None:
            try:
                cur = db.query(AutomationRunItem).filter(AutomationRunItem.id == item_id).first()
                if cur and cur.processing_status not in ("cancelled",):
                    cur.processing_status = st
                    if partial_log is not None:
                        cur.field_execution_log = partial_log
                    if cur_steps is not None:
                        cur.steps_completed = cur_steps
                    if partial_shots is not None:
                        cur.screenshots = partial_shots
                    db.commit()
            except Exception:
                db.rollback()

        from pathlib import Path
        from config import settings
        from services.automation.browser_session import get_automation_browser_config, get_profile_lock
        shot_dir = Path(settings.UPLOAD_DIR).resolve() / "automation_screenshots" / f"user_{user.id}" / f"item_{item.id}"
        bcfg = get_automation_browser_config(user.id)
        if bcfg.get("user_data_dir"):
            with get_profile_lock(user.id, bcfg.get("browser_id")):
                result = run_application_in_browser(
                    url=item.original_url,
                    student_data=student_data,
                    resume_doc=picked_docs.get("resume"),
                    cover_letter_doc=picked_docs.get("cover_letter"),
                    answer_generator=_answer_gen,
                    choice_selector=_choice_sel,
                    checkbox_selector=_checkbox_sel,
                    auto_submit_enabled=bool(settings_row.auto_submit_enabled),
                    allow_loopback_for_test=allow_loopback_for_test,
                    screenshot_dir=shot_dir,
                    persistent_profile_dir=bcfg.get("user_data_dir"),
                    browser_executable=bcfg.get("executable_path"),
                    on_status=_on_status,
                )
        else:
            result = run_application_in_browser(
                url=item.original_url,
                student_data=student_data,
                resume_doc=picked_docs.get("resume"),
                cover_letter_doc=picked_docs.get("cover_letter"),
                answer_generator=_answer_gen,
                choice_selector=_choice_sel,
                checkbox_selector=_checkbox_sel,
                auto_submit_enabled=bool(settings_row.auto_submit_enabled),
                allow_loopback_for_test=allow_loopback_for_test,
                screenshot_dir=shot_dir,
                on_status=_on_status,
            )
            if bcfg.get("window_open") == "true" and result.get("status") == "login_required":
                bname = bcfg.get("browser_name") or "browser"
                result["last_error"] = (
                    f"Your ApplyFlow {bname} sign-in window is still open. "
                    f"Close the {bname} sign-in window first so ApplyFlow AI can use your saved Google session, then click Retry."
                )

        # Reload cleanly to respect concurrent cancel requests
        item = db.query(AutomationRunItem).filter(AutomationRunItem.id == item_id).first()
        if not item:
            return None
        if item.processing_status == "cancelled":
            return {"id": item.id, "status": "cancelled"}

        item.processing_status = result["status"]
        item.resolved_url = result.get("resolved_url") or item.resolved_url
        item.platform = result.get("platform") or item.platform
        item.adapter_name = result.get("adapter_name") or item.adapter_name
        item.last_error = result.get("last_error")
        item.manual_review_reason = result.get("manual_review_reason")
        item.review_status = result.get("review_status")
        item.review_completed_at = None
        item.extracted_details = result.get("extracted_details") or {}
        item.missing_fields = result.get("missing_fields") or []
        item.field_execution_log = result.get("field_execution_log") or []
        item.evidence_summary = result.get("evidence_summary") or {}
        item.screenshots = result.get("screenshots") or []
        item.steps_completed = int(result.get("steps_completed") or 0)
        item.confirmation_reference = result.get("confirmation_reference")
        item.confirmation_evidence = result.get("confirmation_evidence")
        item.last_executed_at = datetime.now(timezone.utc)

        ext = item.extracted_details or {}
        if not item.company and ext.get("company"):
            item.company = str(ext["company"])[:255]
        heading_candidate = str(ext.get("heading") or ext.get("page_title") or "").strip()
        bad_titles = ("", "sign in", "log in", "google forms: sign-in", "google accounts")
        if (item.job_title or "").strip().lower() in bad_titles and heading_candidate and heading_candidate.lower() not in bad_titles:
            item.job_title = heading_candidate[:255]

        _sync_business_records(db, item, user)
        db.commit()
        return {
            "id": item.id,
            "status": item.processing_status,
            "confirmation_reference": item.confirmation_reference,
            "platform": item.platform,
        }
    except Exception as exc:
        db.rollback()
        try:
            err_item = db.query(AutomationRunItem).filter(AutomationRunItem.id == item_id).first()
            if err_item and err_item.processing_status not in ("cancelled", "submitted_verified"):
                err_item.processing_status = "failed"
                err_item.last_error = f"Queue worker error: {str(exc)[:240]}"
                err_item.last_executed_at = datetime.now(timezone.utc)
                db.commit()
        except Exception:
            db.rollback()
        return {"id": item_id, "status": "failed", "error": str(exc)[:240]}
    finally:
        db.close()
        with _PROCESS_LOCK:
            _ACTIVE_ITEM_IDS.discard(item_id)


def process_queued_items_for_user(
    user_id: int,
    *,
    item_ids: Optional[List[int]] = None,
    session_factory=SessionLocal,
    max_concurrency: Optional[int] = None,
    allow_loopback_for_test: bool = False,
    answer_transport=None,
) -> List[Dict[str, Any]]:
    """Process all queued items for a user with bounded concurrency and per-job isolation."""
    db = session_factory()
    try:
        settings_row = get_or_create_settings(db, user_id)
        if settings_row.is_paused:
            return []
        workers = max(1, min(3, int(max_concurrency or settings_row.max_concurrency or 2)))
        q = db.query(AutomationRunItem).filter(
            AutomationRunItem.user_id == user_id,
            AutomationRunItem.processing_status == "queued",
        )
        if item_ids:
            q = q.filter(AutomationRunItem.id.in_(item_ids))
        target_ids = [r.id for r in q.order_by(AutomationRunItem.id.asc()).all()]
    finally:
        db.close()

    if not target_ids:
        return []

    results: List[Dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [
            ex.submit(
                process_single_item,
                iid,
                session_factory=session_factory,
                allow_loopback_for_test=allow_loopback_for_test,
                answer_transport=answer_transport,
            )
            for iid in target_ids
        ]
        for f in futs:
            try:
                res = f.result()
                if res:
                    results.append(res)
            except Exception as exc:
                results.append({"status": "failed", "error": str(exc)[:200]})
    return results


def spawn_background_processing(user_id: int, item_ids: Optional[List[int]] = None) -> None:
    """Kick off bounded queue execution on a daemon background thread."""
    import os
    allow_lb = (os.environ.get("AUTOMATION_ALLOW_LOOPBACK_FOR_TEST") or "").strip().lower() in ("1", "true", "yes")
    t = threading.Thread(
        target=process_queued_items_for_user,
        kwargs={
            "user_id": user_id,
            "item_ids": item_ids,
            "allow_loopback_for_test": allow_lb,
        },
        name=f"applyflow-auto-u{user_id}",
        daemon=True,
    )
    t.start()
