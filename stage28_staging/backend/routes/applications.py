"""Application tracking, approval, event history, overview & analytics routes."""
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import case, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from config import settings
from models.application import Application, ApplicationEvent
from models.database import get_db
from models.document import Document
from models.interview import InterviewQuestion, InterviewSession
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
from services import action_center_service, external_application_assistant, groq_service, single_flight_lock, local_ai_pipeline_service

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


def _editable_answers(answers, previous=None):
    # Only the provider may populate the cached inference, even on a client round-trip.
    updated = dict(answers or {})
    updated.pop("_ai_meta", None)
    if isinstance(previous, dict) and "_ai_meta" in previous:
        updated["_ai_meta"] = previous["_ai_meta"]
    return updated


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
        if app.job_id is not None and app.job_id != job.id:
            raise HTTPException(status_code=422, detail="Choose the job linked to this application")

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

    local = settings.LOCAL_AI_ENABLED
    ai_cfg = local_ai_pipeline_service.check_ollama_availability() if local else settings.get_ai_config_status()
    if not ai_cfg["configured"] or (local and not ai_cfg.get("available")):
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
        "ollama-draft-v1" if local else groq_service.PROMPT_VERSION,
        ai_cfg["model"],
        job.id, job.title, job.company, job.location,
        job.description or "",
        question_text,
        minimized_profile,
    )

    with single_flight_lock.acquire_analysis_lock(db, user.id, job.id, "answer:" + cache_key) as acquired:
        if not acquired:
            raise HTTPException(status_code=409, detail="This draft is already being generated. Try again shortly.")
        if app is not None:
            db.refresh(app)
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
            result = local_ai_pipeline_service.draft_application_answer(
                minimized_profile, job, question_text
            ) if local else groq_service.generate_application_answer(
                minimized_profile,
                {
                    "title": job.title,
                    "company": job.company,
                    "location": job.location,
                    "description": job.description,
                },
                question_text,
            )
        except local_ai_pipeline_service.LocalAIServiceError as exc:
            return {"ai_provider_status": "unavailable", "ai_provider": "ollama", "ai_model": ai_cfg["model"],
                    "draft_answer": None, "used_profile_facts": [], "missing_information": missing_base,
                    "is_draft": True, "cache_hit": False, "detail": exc.message}
        except groq_service.GroqServiceError as exc:
            if exc.code == "rate_limit_local":
                raise HTTPException(status_code=429, detail=exc.message)
            return {
                "ai_provider_status": "fallback",
                "ai_provider": ai_cfg["provider"],
                "ai_model": ai_cfg["model"],
                "draft_answer": None,
                "used_profile_facts": [],
                "missing_information": missing_base,
                "is_draft": True,
                "cache_hit": False,
                "detail": exc.message,
            }

        if app is not None:
            # Merge with the latest user edits after the provider round trip.
            db.refresh(app, with_for_update=True)
            answers_copy = dict(app.answers or {})
            answers_copy["_ai_meta"] = result.model_dump()
            app.answers = answers_copy
            app.ai_answer_cache_key = cache_key
            app.ai_provider = ai_cfg["provider"]
            app.ai_model = ai_cfg["model"]
            db.commit()

        return {
            "ai_provider_status": "generated",
            "ai_provider": ai_cfg["provider"],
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
    response: Response,
    selected_resume_id: Optional[int] = Query(None, ge=1),
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = Query(None),
    company: Optional[str] = Query(None),
    sort: str = Query("newest"),
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = db.query(Application).filter(Application.user_id == user.id)
    if selected_resume_id is not None:
        query = query.filter(Application.selected_resume_id == selected_resume_id)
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
                Application.current_stage.ilike(term),
            )
        )

    total = query.count()
    response.headers["X-Total-Count"] = str(total)

    if sort == "oldest":
        query = query.order_by(Application.created_at.asc(), Application.id.asc())
    elif sort == "company":
        query = query.order_by(Application.company.asc(), Application.id.desc())
    elif sort == "status":
        query = query.order_by(Application.status.asc(), Application.id.desc())
    else:
        query = query.order_by(Application.created_at.desc(), Application.id.desc())

    if offset:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
        response.headers["X-Limit"] = str(limit)
        response.headers["X-Offset"] = str(offset)

    return query.options(selectinload(Application.events)).all()


@router.get("/summary")
def get_applications_summary(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Exact SQL-aggregated application counts by status and distinct company list."""
    rows = (
        db.query(Application.status, func.count(Application.id))
        .filter(Application.user_id == user.id)
        .group_by(Application.status)
        .all()
    )
    counts_by_status = {st: 0 for st in sorted(VALID_STATUSES)}
    total = 0
    for st, cnt in rows:
        c_int = int(cnt or 0)
        if st in counts_by_status:
            counts_by_status[st] = c_int
        total += c_int

    queue_count = sum(counts_by_status.get(st, 0) for st in ACTIVE_QUEUE_STATUSES)

    company_rows = (
        db.query(Application.company)
        .filter(
            Application.user_id == user.id,
            Application.company.isnot(None),
            func.trim(Application.company) != "",
        )
        .distinct()
        .order_by(Application.company.asc())
        .all()
    )
    companies = [str(r[0]).strip() for r in company_rows if r[0] and str(r[0]).strip()]

    return {
        "total": total,
        "queue": queue_count,
        "requires_action": counts_by_status["requires_action"],
        "submitted": counts_by_status["submitted"],
        "counts_by_status": counts_by_status,
        "companies": companies,
    }


@router.get("/queue", response_model=list[ApplicationOut])
def active_queue(
    response: Response,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    query = db.query(Application).filter(
        Application.user_id == user.id,
        Application.status.in_(ACTIVE_QUEUE_STATUSES),
    )
    response.headers["X-Total-Count"] = str(query.count())
    query = query.order_by(Application.created_at.desc(), Application.id.desc())
    if offset:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
        response.headers["X-Limit"] = str(limit)
        response.headers["X-Offset"] = str(offset)
    return query.options(selectinload(Application.events)).all()


@router.get("/overview")
def get_overview(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    owned = db.query(Application).filter(Application.user_id == user.id)
    apps = owned.with_entities(
        Application.id, Application.job_id, Application.company, Application.title,
        Application.status, Application.current_stage, Application.requires_action_reason,
        Application.created_at, Application.submitted_at,
    ).order_by(Application.created_at.desc(), Application.id.desc()).limit(6).all()
    jobs = db.query(func.count(Job.id)).filter(Job.user_id == user.id).scalar()
    docs = db.query(func.count(Document.id)).filter(Document.user_id == user.id).scalar()
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    completeness = compute_profile_completeness(profile) if profile else 0

    counts = Counter(dict(owned.with_entities(Application.status, func.count()).group_by(Application.status).all()))
    in_progress = counts["queued"] + counts["processing"] + counts["draft"]
    submitted = counts["submitted"]
    requires_action = counts["requires_action"]
    interviews = counts["interview"]
    failed = counts["failed"]
    company = func.nullif(func.trim(Application.company), "")
    companies = owned.with_entities(func.count(func.distinct(company))).scalar()

    # Build 7-day momentum from actual DB timestamps
    today = datetime.now(timezone.utc).date()
    day_buckets = [(today - timedelta(days=offset)) for offset in range(6, -1, -1)]
    day_map = {d: {"date": d.isoformat(), "label": d.strftime("%a")[0], "submitted": 0, "in_progress": 0, "total": 0} for d in day_buckets}
    ref = func.coalesce(Application.submitted_at, Application.created_at)
    midnight = datetime.combine(day_buckets[0], datetime.min.time(), tzinfo=timezone.utc)
    bucket = case(*[(ref < midnight + timedelta(days=i + 1), i) for i in range(7)])
    rows = owned.with_entities(bucket, Application.status, func.count()).filter(
        ref >= midnight, ref < midnight + timedelta(days=7)
    ).group_by(bucket, Application.status)
    for index, state, count in rows:
        item = day_map[day_buckets[index]]
        item["total"] += count
        if state in ("submitted", "interview"):
            item["submitted"] += count
        elif state in ("queued", "processing", "requires_action", "draft"):
            item["in_progress"] += count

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
        "counts_by_status": dict(counts),
        "total_applications": sum(counts.values()),
        "in_progress": in_progress,
        "submitted": submitted,
        "requires_action": requires_action,
        "interviews": interviews,
        "failed": failed,
        "unique_companies": companies,
        "saved_jobs": jobs,
        "documents_count": docs,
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

    apps = db.query(Application).filter(Application.user_id == user.id)
    jobs = db.query(Job).filter(Job.user_id == user.id)
    practice = db.query(InterviewSession).filter(InterviewSession.user_id == user.id)
    if cutoff is not None:
        apps = apps.filter(Application.created_at >= cutoff)
        jobs = jobs.filter(Job.created_at >= cutoff)
        practice = practice.filter(InterviewSession.created_at >= cutoff)

    counts = Counter(dict(apps.with_entities(Application.status, func.count()).group_by(Application.status).all()))
    submitted_total = counts["submitted"] + counts["interview"]
    pending_total = counts["draft"] + counts["queued"] + counts["processing"] + counts["requires_action"]
    failed_total = counts["failed"]
    interview_total = counts["interview"]
    rejected_total = counts["rejected"]

    # A later rejection must not erase an interview from the conversion cohort.
    reached_interview = or_(
        Application.status == "interview",
        db.query(ApplicationEvent.id).filter(
            ApplicationEvent.user_id == user.id,
            ApplicationEvent.application_id == Application.id,
            ApplicationEvent.event_type == "status_interview",
        ).exists(),
    )
    sent = or_(Application.submitted_at.isnot(None), Application.status == "submitted", reached_interview)
    sent_count, interviewed_count = apps.with_entities(
        func.count(Application.id).filter(sent), func.count(Application.id).filter(reached_interview)
    ).one()

    terminal_or_submitted = submitted_total + failed_total + rejected_total
    submission_success_rate = round((submitted_total / terminal_or_submitted) * 100, 1) if terminal_or_submitted > 0 else 0.0
    interview_conversion_rate = round(100 * interviewed_count / sent_count, 1) if sent_count else 0.0

    # Include the full rolling window, assigning each boundary to just one interval.
    start = cutoff or now - timedelta(days=42)
    ends = [start + (now - start) * i / 6 for i in range(1, 7)]
    bucket = case(*[(Application.created_at <= end, i) for i, end in enumerate(ends)])
    trends = [
        {"label": end.strftime("%b %d"), "submitted": 0, "pending": 0, "total": 0}
        for end in ends
    ]
    rows = apps.with_entities(bucket, Application.status, func.count()).filter(
        Application.created_at.between(start, now)
    ).group_by(bucket, Application.status)
    for index, state, count in rows:
        trends[index]["total"] += count
        if state in ("submitted", "interview"):
            trends[index]["submitted"] += count
        elif state in ("draft", "queued", "processing", "requires_action"):
            trends[index]["pending"] += count

    source = func.coalesce(func.nullif(func.trim(Job.source), ""), "Other")
    frequency = func.count(Job.id)
    sources = jobs.with_entities(source, frequency).group_by(source).order_by(frequency.desc(), source).limit(6)
    categories = [{"name": name, "count": count} for name, count in sources]

    return {
        "days": days,
        "total_jobs": jobs.count(),
        "practice_sessions": practice.count(),
        "resumes_used": apps.with_entities(func.count(func.distinct(Application.selected_resume_id))).scalar(),
        "total_applications": sum(counts.values()),
        "counts_by_status": {status_name: counts[status_name] for status_name in sorted(VALID_STATUSES)},
        "submitted": submitted_total,
        "pending": pending_total,
        "failed": failed_total,
        "interviews": interview_total,
        "reached_interview": interviewed_count,
        "ever_submitted": sent_count,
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
        doc = db.query(Document).filter(Document.id == data.selected_resume_id, Document.user_id == user.id, Document.category == "resume").first()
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
            answers=_editable_answers(data.answers),
            status="draft",
            current_stage="Draft prepared",
            attempt_number=attempt_number,
            interview_at=data.interview_at,
            notes=(data.notes.strip() or None) if isinstance(data.notes, str) else None,
            follow_up_at=data.follow_up_at,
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


@router.get("/upcoming")
def get_upcoming_planning_items(
    days: int = Query(30, ge=0, le=365),
    include_overdue: bool = Query(True),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Chronological upcoming and overdue deadlines, interviews, and follow-ups owned by the current user."""
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=days) if days > 0 else None

    def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
        if dt is None:
            return None
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    jobs = db.query(Job).filter(Job.user_id == user.id).all()
    apps = db.query(Application).filter(Application.user_id == user.id).all()

    # Jobs with an application already submitted/interview/rejected no longer need deadline reminders
    completed_job_ids = {
        a.job_id for a in apps if a.job_id is not None and a.status in ("submitted", "interview", "rejected")
    }

    items: List[Dict[str, Any]] = []

    def _maybe_add(
        item_type: str,
        entity_type: str,
        entity_id: int,
        title: str,
        company: Optional[str],
        status: Optional[str],
        raw_dt: Optional[datetime],
        target_url: str,
    ) -> None:
        dt = _to_utc(raw_dt)
        if dt is None:
            return
        is_overdue = dt < now
        if is_overdue and not include_overdue:
            return
        if not is_overdue and horizon is not None and dt > horizon:
            return
        delta_days = (dt.date() - now.date()).days
        items.append(
            {
                "type": item_type,
                "entity_type": entity_type,
                "entity_id": entity_id,
                "title": title,
                "company": company or "Workspace",
                "status": status,
                "due_at": dt.isoformat(),
                "is_overdue": is_overdue,
                "days_until": delta_days,
                "target_url": target_url,
            }
        )

    for j in jobs:
        if j.id in completed_job_ids:
            continue
        _maybe_add(
            "deadline",
            "job",
            j.id,
            j.title or j.url or f"Job #{j.id}",
            j.company,
            j.analysis_status,
            j.application_deadline,
            f"/job-workspace?job_id={j.id}",
        )

    for a in apps:
        if a.status == "rejected":
            continue
        _maybe_add(
            "interview",
            "application",
            a.id,
            a.title or f"Application #{a.id}",
            a.company,
            a.status,
            a.interview_at,
            f"/applications?tab=all&app_id={a.id}",
        )
        _maybe_add(
            "follow_up",
            "application",
            a.id,
            a.title or f"Application #{a.id}",
            a.company,
            a.status,
            a.follow_up_at,
            f"/applications?tab=all&app_id={a.id}",
        )

    items.sort(key=lambda x: x["due_at"])
    overdue_count = sum(1 for x in items if x["is_overdue"])
    approaching_count = sum(1 for x in items if not x["is_overdue"] and x["days_until"] <= 7)
    return {
        "days": days,
        "total": len(items),
        "overdue_count": overdue_count,
        "approaching_count": approaching_count,
        "items": items,
    }


@router.get("/action-center")
def get_career_action_center(
    days: int = Query(30, ge=0, le=365),
    tz_offset_minutes: int = Query(0, ge=-840, le=840),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Unified read-only Career Action Center strictly scoped to the authenticated user."""
    apps = (
        db.query(Application)
        .options(selectinload(Application.events))
        .filter(Application.user_id == user.id)
        .all()
    )
    jobs = db.query(Job).filter(Job.user_id == user.id).all()
    sessions = (
        db.query(InterviewSession)
        .options(selectinload(InterviewSession.questions).selectinload(InterviewQuestion.attempts))
        .filter(InterviewSession.user_id == user.id)
        .all()
    )
    return action_center_service.build_action_center_summary(
        user_id=user.id,
        apps=apps,
        jobs=jobs,
        sessions=sessions,
        days=days,
        tz_offset_minutes=tz_offset_minutes,
    )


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

    if "answers" in data:
        data["answers"] = _editable_answers(data["answers"], app.answers)
    if "selected_resume_id" in data and data["selected_resume_id"] is None:
        app.selected_resume_id = None
    if "selected_resume_id" in data and data["selected_resume_id"] is not None:
        doc = db.query(Document).filter(Document.id == data["selected_resume_id"], Document.user_id == user.id, Document.category == "resume").first()
        if not doc:
            raise HTTPException(status_code=404, detail="Selected resume not found")
        app.selected_resume_id = data["selected_resume_id"]

    def _norm_cmp(dt: Optional[datetime]) -> Optional[datetime]:
        if dt is None:
            return None
        return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    prev_interview = _norm_cmp(app.interview_at)
    prev_follow_up = _norm_cmp(app.follow_up_at)

    for field in ("company", "title", "job_url", "answers", "requires_action_reason", "interview_at", "follow_up_at"):
        if field in data:
            setattr(app, field, data[field])

    if "notes" in data:
        app.notes = (data["notes"].strip() or None) if isinstance(data["notes"], str) else None

    recorded_specific = False
    if "interview_at" in data and _norm_cmp(app.interview_at) != prev_interview:
        recorded_specific = True
        if app.interview_at is not None:
            _record_event(
                db,
                app,
                user.id,
                "interview_scheduled",
                app.current_stage,
                f"Interview set for {app.interview_at.strftime('%Y-%m-%d %H:%M UTC')}",
            )
        else:
            _record_event(db, app, user.id, "interview_cleared", app.current_stage, "Interview schedule cleared")

    if "follow_up_at" in data and _norm_cmp(app.follow_up_at) != prev_follow_up:
        recorded_specific = True
        if app.follow_up_at is not None:
            _record_event(
                db,
                app,
                user.id,
                "follow_up_updated",
                app.current_stage,
                f"Follow-up set for {app.follow_up_at.strftime('%Y-%m-%d %H:%M UTC')}",
            )
        else:
            _record_event(db, app, user.id, "follow_up_cleared", app.current_stage, "Follow-up date cleared")

    if not recorded_specific:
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

    doc = db.query(Document).filter(Document.id == resume_id, Document.user_id == user.id, Document.category == "resume").first()
    if not doc:
        raise HTTPException(status_code=404, detail="Selected resume not found")

    if payload.answers is not None:
        app.answers = _editable_answers(payload.answers, app.answers)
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


@router.get("/{app_id}/external-assist")
def get_external_application_assist(
    app_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Inspect external career-site/ATS URL safety, login/CAPTCHA handoff, and safe autofill preview.

    Never requests or stores external website credentials, and never bypasses login/CAPTCHA/MFA.
    """
    app = _get_owned_app(db, app_id, user.id)
    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    resume = (
        db.query(Document)
        .filter(Document.id == app.selected_resume_id, Document.user_id == user.id)
        .first()
        if app.selected_resume_id
        else db.query(Document)
        .filter(Document.user_id == user.id, Document.category == "resume", Document.is_default.is_(True))
        .first()
    )
    job = db.query(Job).filter(Job.id == app.job_id, Job.user_id == user.id).first() if app.job_id else None
    target_url = app.job_url or (job.url if job else None)
    assist = external_application_assistant.inspect_external_application(
        target_url,
        profile=profile,
        user=user,
        selected_resume=resume,
    )
    assist["application_id"] = app.id
    assist["application_status"] = app.status
    assist["current_stage"] = app.current_stage
    return assist


@router.post("/{app_id}/external-event", response_model=ApplicationOut)
def record_external_application_event(
    app_id: int,
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Record honest human-in-the-loop external application progress and confirmation evidence."""
    app = _get_owned_app(db, app_id, user.id)
    event_stage = str(payload.get("stage") or "").strip().lower()
    if event_stage not in external_application_assistant.EXTERNAL_ASSIST_STAGES:
        raise HTTPException(status_code=422, detail=f"Unsupported external assistance stage '{event_stage}'.")

    # Never accept external passwords or credentials
    for forbidden_key in ("password", "external_password", "credentials", "cookie", "session_token"):
        if forbidden_key in payload:
            raise HTTPException(status_code=422, detail="External website credentials are never accepted or stored.")

    if event_stage in ("login_required", "captcha_required", "needs_manual_action"):
        reason = str(payload.get("reason") or "").strip() or (
            "Login required on external career site — sign in directly on the employer website."
            if event_stage == "login_required"
            else "CAPTCHA or MFA verification required — complete it directly on the employer website."
            if event_stage == "captcha_required"
            else "Manual action needed on the external application website."
        )
        if app.status in ("draft", "queued", "processing", "requires_action"):
            app.status = "requires_action"
            app.requires_action_reason = reason
        app.current_stage = event_stage
        _record_event(db, app, user.id, f"external_{event_stage}", event_stage, reason)
    elif event_stage == "submitted_user_reported":
        if not payload.get("user_confirmed"):
            raise HTTPException(status_code=422, detail="Explicit user confirmation is required to record a manual submission.")
        if not app.consent_confirmed:
            app.consent_confirmed = True
            app.approved_at = app.approved_at or datetime.now(timezone.utc)
        app.status = "submitted"
        app.current_stage = "submitted_user_reported"
        app.requires_action_reason = None
        app.submitted_at = app.submitted_at or datetime.now(timezone.utc)
        note = str(payload.get("note") or "User confirmed manual submission on external career site.").strip()[:400]
        _record_event(db, app, user.id, "submitted_user_reported", "submitted_user_reported", note)
    elif event_stage == "submitted_verified":
        evidence = str(payload.get("confirmation_evidence") or "").strip()
        if not evidence or len(evidence) < 6:
            raise HTTPException(status_code=422, detail="Genuine external confirmation evidence is required for verified submission.")
        app.status = "submitted"
        app.current_stage = "submitted_verified"
        app.requires_action_reason = None
        app.submitted_at = app.submitted_at or datetime.now(timezone.utc)
        _record_event(db, app, user.id, "submitted_verified", "submitted_verified", f"Verified confirmation captured: {evidence[:300]}")
    else:
        app.current_stage = event_stage
        label_map = {
            "ready_for_application": "Application marked ready for external submission.",
            "external_opened": "User opened the official external career-site URL.",
            "form_prepared": "Safe profile and resume autofill preview prepared.",
            "awaiting_confirmation": "Awaiting explicit user confirmation before final submission.",
        }
        _record_event(db, app, user.id, f"external_{event_stage}", event_stage, str(payload.get("note") or label_map[event_stage])[:300])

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
