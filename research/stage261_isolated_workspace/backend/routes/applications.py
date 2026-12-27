"""Application tracking, approval, event history, overview & analytics routes."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from config import settings
from models.application import Application, ApplicationEvent
from models.database import get_db
from models.document import Document
from models.job import Job
from models.profile import Profile
from models.user import User
from routes.profile import compute_profile_completeness
from schemas.ai import GenerateAnswerRequest
from schemas.application import (
    ApplicationApproveRequest,
    ApplicationCreate,
    ApplicationEventOut,
    ApplicationOut,
    ApplicationStatusUpdate,
    ApplicationUpdate,
)
from security.dependencies import get_current_user
from services import groq_service

router = APIRouter()

VALID_STATUSES = {
    "draft",
    "queued",
    "processing",
    "requires_action",
    "submitted",
    "failed",
    "interview",
    "rejected",
}

ALLOWED_TRANSITIONS = {
    "draft": {"queued", "failed"},
    "queued": {"processing", "requires_action", "submitted", "draft", "failed"},
    "processing": {"requires_action", "submitted", "failed", "queued"},
    "requires_action": {"queued", "processing", "submitted", "failed", "draft"},
    "submitted": {"interview", "rejected"},
    "failed": {"queued", "draft"},
    "interview": {"rejected", "submitted"},
    "rejected": set(),
}

ACTIVE_QUEUE_STATUSES = {"queued", "processing", "requires_action"}


def _get_owned_app(db: Session, app_id: int, user_id: int) -> Application:
    app = db.query(Application).filter(Application.id == app_id, Application.user_id == user_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    return app


def _record_event(
    db: Session,
    app: Application,
    user_id: int,
    event_type: str,
    stage: Optional[str],
    message: str,
    idempotency_key: Optional[str] = None,
) -> Optional[ApplicationEvent]:
    clean_key = (idempotency_key or "").strip() or None
    if clean_key:
        existing = (
            db.query(ApplicationEvent)
            .filter(ApplicationEvent.application_id == app.id, ApplicationEvent.idempotency_key == clean_key)
            .first()
        )
        if existing:
            return existing

    ev = ApplicationEvent(
        application_id=app.id,
        user_id=user_id,
        event_type=event_type,
        stage=stage,
        message=message,
        idempotency_key=clean_key,
    )
    db.add(ev)
    timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    line = f"[{timestamp}] {event_type}: {message}"
    app.execution_log = f"{app.execution_log}\n{line}".strip() if app.execution_log else line
    return ev


@router.post("/generate-answer")
def generate_application_answer_route(
    payload: GenerateAnswerRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Generate an editable AI draft application answer grounded strictly in verified user profile data."""
    job = db.query(Job).filter(Job.id == payload.job_id, Job.user_id == user.id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    app = None
    if payload.application_id is not None:
        app = _get_owned_app(db, payload.application_id, user.id)

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    docs = db.query(Document).filter(Document.user_id == user.id).all()
    minimized_profile = groq_service.build_minimized_profile(profile, docs)

    missing_base = []
    if not minimized_profile.get("skills"):
        missing_base.append("No verified skills listed in Career Profile")
    if not minimized_profile.get("experiences"):
        missing_base.append("No work experience entries in Career Profile")
    if not minimized_profile.get("summary"):
        missing_base.append("No professional summary in Career Profile")

    ai_cfg = settings.get_ai_config_status()
    if not ai_cfg["configured"]:
        return {
            "ai_provider_status": "unavailable",
            "ai_provider": ai_cfg["provider"],
            "ai_model": ai_cfg["model"],
            "draft_answer": None,
            "used_profile_facts": [],
            "missing_information": missing_base,
            "is_draft": True,
            "cache_hit": False,
            "detail": ai_cfg["reason"],
        }

    question_text = (payload.question or "").strip() or f"Why are you interested in {job.company or 'this company'}?"
    cache_key = groq_service.compute_cache_key(
        groq_service.PROMPT_VERSION,
        ai_cfg["model"],
        job.id,
        job.description or "",
        question_text,
        minimized_profile,
    )

    if (
        app is not None
        and not payload.regenerate
        and app.ai_answer_cache_key == cache_key
        and isinstance(app.answers, dict)
        and isinstance(app.answers.get("_ai_meta"), dict)
        and app.answers["_ai_meta"].get("draft_answer")
    ):
        cached = app.answers["_ai_meta"]
        return {
            "ai_provider_status": "generated",
            "ai_provider": app.ai_provider or "groq",
            "ai_model": app.ai_model or ai_cfg["model"],
            "draft_answer": cached["draft_answer"],
            "used_profile_facts": cached.get("used_profile_facts", []),
            "missing_information": cached.get("missing_information", []),
            "is_draft": True,
            "cache_hit": True,
            "detail": "Loaded cached AI draft for unchanged profile and job description.",
        }

    try:
        groq_service.check_user_rate_limit(user.id)
        result = groq_service.generate_application_answer(
            minimized_profile,
            {
                "title": job.title,
                "company": job.company,
                "location": job.location,
                "description": job.description,
            },
            question_text,
        )
    except groq_service.GroqServiceError as exc:
        if exc.code == "rate_limit_local":
            raise HTTPException(status_code=429, detail=exc.message)
        return {
            "ai_provider_status": "fallback",
            "ai_provider": "groq",
            "ai_model": ai_cfg["model"],
            "draft_answer": None,
            "used_profile_facts": [],
            "missing_information": missing_base,
            "is_draft": True,
            "cache_hit": False,
            "detail": exc.message,
        }

    if app is not None:
        answers_copy = dict(app.answers or {})
        answers_copy["_ai_meta"] = result.model_dump()
        app.answers = answers_copy
        app.ai_answer_cache_key = cache_key
        app.ai_provider = "groq"
        app.ai_model = ai_cfg["model"]
        db.commit()

    return {
        "ai_provider_status": "generated",
        "ai_provider": "groq",
        "ai_model": ai_cfg["model"],
        "draft_answer": result.draft_answer,
        "used_profile_facts": result.used_profile_facts,
        "missing_information": result.missing_information,
        "is_draft": True,
        "cache_hit": False,
        "detail": "Generated AI-assisted draft from your verified profile.",
    }


@router.get("/", response_model=list[ApplicationOut])
@router.get("", response_model=list[ApplicationOut], include_in_schema=False)
def list_applications(
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None),
    company: Optional[str] = Query(None),
    sort: str = Query("newest"),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = db.query(Application).filter(Application.user_id == user.id)
    if status_filter:
        sf = status_filter.strip().lower()
        if sf == "active_queue":
            query = query.filter(Application.status.in_(ACTIVE_QUEUE_STATUSES))
        elif sf in VALID_STATUSES:
            query = query.filter(Application.status == sf)
    if company:
        query = query.filter(Application.company.ilike(company.strip()))
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                Application.company.ilike(term),
                Application.title.ilike(term),
                Application.status.ilike(term),
            )
        )

    if sort == "oldest":
        query = query.order_by(Application.created_at.asc(), Application.id.asc())
    elif sort == "company":
        query = query.order_by(Application.company.asc(), Application.id.desc())
    elif sort == "status":
        query = query.order_by(Application.status.asc(), Application.id.desc())
    else:
        query = query.order_by(Application.created_at.desc(), Application.id.desc())

    return query.all()


@router.get("/queue", response_model=list[ApplicationOut])
def active_queue(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return (
        db.query(Application)
        .filter(Application.user_id == user.id, Application.status.in_(ACTIVE_QUEUE_STATUSES))
        .order_by(Application.created_at.desc(), Application.id.desc())
        .all()
    )


@router.get("/overview")
def get_overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    apps = (
        db.query(Application)
        .filter(Application.user_id == user.id)
        .order_by(Application.created_at.desc(), Application.id.desc())
        .all()
    )
    jobs = db.query(Job).filter(Job.user_id == user.id).all()
    docs = db.query(Document).filter(Document.user_id == user.id).all()
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    completeness = compute_profile_completeness(profile) if profile else 0

    counts = Counter(a.status for a in apps)
    in_progress = counts["queued"] + counts["processing"] + counts["draft"]
    submitted = counts["submitted"]
    requires_action = counts["requires_action"]
    interviews = counts["interview"]
    failed = counts["failed"]
    companies = {a.company.strip() for a in apps if a.company and a.company.strip()}

    # Build 7-day momentum from actual DB timestamps
    today = datetime.now(timezone.utc).date()
    day_buckets = [(today - timedelta(days=offset)) for offset in range(6, -1, -1)]
    day_map = {d: {"date": d.isoformat(), "label": d.strftime("%a")[0], "submitted": 0, "in_progress": 0, "total": 0} for d in day_buckets}
    for a in apps:
        ref_dt = a.submitted_at or a.created_at
        if not ref_dt:
            continue
        ref_date = ref_dt.date() if isinstance(ref_dt, datetime) else ref_dt
        if ref_date in day_map:
            day_map[ref_date]["total"] += 1
            if a.status in ("submitted", "interview"):
                day_map[ref_date]["submitted"] += 1
            elif a.status in ("queued", "processing", "requires_action", "draft"):
                day_map[ref_date]["in_progress"] += 1

    recent_activity = [
        {
            "id": a.id,
            "job_id": a.job_id,
            "company": a.company or "Unknown company",
            "title": a.title or "Untitled role",
            "status": a.status,
            "current_stage": a.current_stage,
            "requires_action_reason": a.requires_action_reason,
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "submitted_at": a.submitted_at.isoformat() if a.submitted_at else None,
        }
        for a in apps[:6]
    ]

    return {
        "total_applications": len(apps),
        "in_progress": in_progress,
        "submitted": submitted,
        "requires_action": requires_action,
        "interviews": interviews,
        "failed": failed,
        "unique_companies": len(companies),
        "saved_jobs": len(jobs),
        "documents_count": len(docs),
        "profile_completeness": completeness,
        "onboarding_completed": bool(profile.onboarding_completed) if profile else False,
        "recent_activity": recent_activity,
        "weekly_momentum": [day_map[d] for d in day_buckets],
    }


@router.get("/analytics")
def get_analytics(
    days: int = Query(30, ge=0, le=365),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=days)) if days > 0 else None

    all_apps = db.query(Application).filter(Application.user_id == user.id).all()
    all_jobs = db.query(Job).filter(Job.user_id == user.id).all()

    def _in_range(dt: Optional[datetime]) -> bool:
        if cutoff is None or dt is None:
            return True
        dt_aware = dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        return dt_aware >= cutoff

    apps = [a for a in all_apps if _in_range(a.created_at)]
    jobs = [j for j in all_jobs if _in_range(j.created_at)]

    counts = Counter(a.status for a in apps)
    submitted_total = counts["submitted"] + counts["interview"]
    pending_total = counts["draft"] + counts["queued"] + counts["processing"] + counts["requires_action"]
    failed_total = counts["failed"]
    interview_total = counts["interview"]
    rejected_total = counts["rejected"]

    terminal_or_submitted = submitted_total + failed_total + rejected_total
    submission_success_rate = round((submitted_total / terminal_or_submitted) * 100, 1) if terminal_or_submitted > 0 else 0.0
    interview_conversion_rate = round((interview_total / submitted_total) * 100, 1) if submitted_total > 0 else 0.0

    # Time series buckets (6 equal buckets over timeframe, or last 6 weeks if days==0)
    span_days = days if days > 0 else 42
    bucket_count = 6
    bucket_len = max(1, span_days // bucket_count)
    trends: List[Dict[str, Any]] = []
    for i in range(bucket_count - 1, -1, -1):
        end_dt = now - timedelta(days=i * bucket_len)
        start_dt = end_dt - timedelta(days=bucket_len)
        b_apps = [
            a for a in apps
            if a.created_at and start_dt <= (a.created_at if a.created_at.tzinfo else a.created_at.replace(tzinfo=timezone.utc)) <= end_dt
        ]
        trends.append(
            {
                "label": end_dt.strftime("%b %d"),
                "submitted": sum(1 for a in b_apps if a.status in ("submitted", "interview")),
                "pending": sum(1 for a in b_apps if a.status in ("draft", "queued", "processing", "requires_action")),
                "total": len(b_apps),
            }
        )

    # Job category / source distribution from actual jobs & applications
    cat_counts: Dict[str, int] = defaultdict(int)
    for j in jobs:
        cat = (j.source or "Other").strip() or "Other"
        cat_counts[cat] += 1
    if not cat_counts and apps:
        for a in apps:
            cat_counts[a.status.replace("_", " ").title()] += 1

    categories = [
        {"name": name, "count": count}
        for name, count in sorted(cat_counts.items(), key=lambda item: (-item[1], item[0]))[:6]
    ]

    return {
        "days": days,
        "total_jobs": len(jobs),
        "total_applications": len(apps),
        "counts_by_status": {status_name: counts[status_name] for status_name in sorted(VALID_STATUSES)},
        "submitted": submitted_total,
        "pending": pending_total,
        "failed": failed_total,
        "interviews": interview_total,
        "rejected": rejected_total,
        "submission_success_rate": submission_success_rate,
        "interview_conversion_rate": interview_conversion_rate,
        "trends": trends,
        "categories": categories,
    }


@router.post("/", response_model=ApplicationOut, status_code=201)
@router.post("", response_model=ApplicationOut, status_code=201, include_in_schema=False)
def create_application(data: ApplicationCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    company = data.company
    title = data.title
    job_url = data.job_url
    attempt_number = 1

    if data.job_id is not None:
        job = db.query(Job).filter(Job.id == data.job_id, Job.user_id == user.id).first()
        if not job:
            raise HTTPException(status_code=404, detail="Referenced job not found")
        company = company or job.company
        title = title or job.title
        job_url = job_url or job.url

        existing_apps = (
            db.query(Application)
            .filter(Application.user_id == user.id, Application.job_id == data.job_id)
            .order_by(Application.attempt_number.desc())
            .all()
        )
        if existing_apps:
            latest = existing_apps[0]
            if not data.allow_new_attempt:
                raise HTTPException(
                    status_code=409,
                    detail=f"An application for this job already exists (ID #{latest.id}, status: {latest.status})",
                )
            if latest.status not in ("failed", "rejected"):
                raise HTTPException(
                    status_code=409,
                    detail="Cannot start a new application attempt while an active or submitted application exists",
                )
            attempt_number = latest.attempt_number + 1

    if data.selected_resume_id is not None:
        doc = db.query(Document).filter(Document.id == data.selected_resume_id, Document.user_id == user.id).first()
        if not doc:
            raise HTTPException(status_code=404, detail="Selected resume not found")

    try:
        app = Application(
            user_id=user.id,
            job_id=data.job_id,
            company=company,
            title=title,
            job_url=job_url,
            selected_resume_id=data.selected_resume_id,
            answers=data.answers or {},
            status="draft",
            current_stage="Draft prepared",
            attempt_number=attempt_number,
        )
        db.add(app)
        db.flush()
        _record_event(
            db,
            app,
            user.id,
            "created",
            "Draft prepared",
            f"Application draft created (attempt #{attempt_number})",
        )
        db.commit()
        db.refresh(app)
        return app
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Duplicate application for this job")


@router.get("/{app_id}", response_model=ApplicationOut)
def get_application(app_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _get_owned_app(db, app_id, user.id)


@router.patch("/{app_id}", response_model=ApplicationOut)
def update_application(
    app_id: int,
    updates: ApplicationUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    app = _get_owned_app(db, app_id, user.id)
    data = updates.model_dump(exclude_unset=True)

    if "selected_resume_id" in data and data["selected_resume_id"] is not None:
        doc = db.query(Document).filter(Document.id == data["selected_resume_id"], Document.user_id == user.id).first()
        if not doc:
            raise HTTPException(status_code=404, detail="Selected resume not found")
        app.selected_resume_id = data["selected_resume_id"]

    for field in ("company", "title", "job_url", "answers", "requires_action_reason"):
        if field in data:
            setattr(app, field, data[field])

    _record_event(db, app, user.id, "draft_saved", app.current_stage, "Application details updated")
    db.commit()
    db.refresh(app)
    return app


@router.post("/{app_id}/approve", response_model=ApplicationOut)
def approve_application(
    app_id: int,
    payload: ApplicationApproveRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    app = _get_owned_app(db, app_id, user.id)
    if not payload.consent_confirmed:
        raise HTTPException(status_code=422, detail="Explicit user consent confirmation is required before queuing")

    if app.status not in ("draft", "requires_action"):
        raise HTTPException(status_code=409, detail=f"Cannot approve application in '{app.status}' state")

    resume_id = payload.selected_resume_id if payload.selected_resume_id is not None else app.selected_resume_id
    if resume_id is None:
        raise HTTPException(status_code=422, detail="Please select a resume before approving this application")

    doc = db.query(Document).filter(Document.id == resume_id, Document.user_id == user.id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="Selected resume not found")

    if payload.answers is not None:
        app.answers = payload.answers
    app.selected_resume_id = resume_id
    app.consent_confirmed = True
    app.approved_at = datetime.now(timezone.utc)
    app.status = "queued"
    app.current_stage = "Queued after approval"
    app.requires_action_reason = None

    _record_event(
        db,
        app,
        user.id,
        "approved",
        app.current_stage,
        "User verified profile, selected resume, and approved application for queue",
        idempotency_key=payload.idempotency_key,
    )
    db.commit()
    db.refresh(app)
    return app


@router.post("/{app_id}/transition", response_model=ApplicationOut)
@router.patch("/{app_id}/status", response_model=ApplicationOut)
def transition_application_status(
    app_id: int,
    payload: ApplicationStatusUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    app = _get_owned_app(db, app_id, user.id)
    target = (payload.status or "").strip().lower()
    if target not in VALID_STATUSES:
        raise HTTPException(status_code=422, detail=f"Unsupported status '{payload.status}'")

    if target == app.status:
        if payload.current_stage is not None:
            app.current_stage = payload.current_stage
        if payload.requires_action_reason is not None:
            app.requires_action_reason = payload.requires_action_reason
        db.commit()
        db.refresh(app)
        return app

    allowed = ALLOWED_TRANSITIONS.get(app.status, set())
    if target not in allowed:
        raise HTTPException(
            status_code=409,
            detail=f"Invalid status transition from '{app.status}' to '{target}'",
        )

    if target == "queued" and not app.consent_confirmed:
        raise HTTPException(
            status_code=422,
            detail="Application cannot be queued without explicit user approval",
        )

    if target == "submitted" and not payload.submission_verified:
        raise HTTPException(
            status_code=422,
            detail="Cannot mark application as submitted without verified submission confirmation",
        )

    old_status = app.status
    app.status = target
    app.current_stage = payload.current_stage or target.replace("_", " ").title()
    if target == "requires_action":
        app.requires_action_reason = payload.requires_action_reason or "Human review or portal verification required"
    elif target != "requires_action":
        app.requires_action_reason = None

    if target == "submitted" and not app.submitted_at:
        app.submitted_at = datetime.now(timezone.utc)

    msg = payload.execution_log or f"Status transitioned from {old_status} to {target}"
    _record_event(
        db,
        app,
        user.id,
        f"status_{target}",
        app.current_stage,
        msg,
        idempotency_key=payload.idempotency_key,
    )
    db.commit()
    db.refresh(app)
    return app


@router.get("/{app_id}/events", response_model=list[ApplicationEventOut])
def get_application_events(app_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    app = _get_owned_app(db, app_id, user.id)
    return app.events


@router.delete("/{app_id}")
def delete_application(app_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    app = _get_owned_app(db, app_id, user.id)
    if app.status == "submitted":
        raise HTTPException(status_code=409, detail="Submitted applications cannot be deleted")
    db.delete(app)
    db.commit()
    return {"detail": "Application deleted", "id": app_id}
