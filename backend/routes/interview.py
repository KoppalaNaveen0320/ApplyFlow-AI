"""Authenticated routes for Stage 2.12 contextual AI interview preparation."""
from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import and_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from models.application import Application
from models.database import get_db
from models.document import Document
from models.interview import InterviewAttempt, InterviewQuestion, InterviewSession
from models.job import Job
from models.profile import Profile
from models.user import User
from schemas.interview import (
    InterviewAttemptCreate,
    InterviewAttemptOut,
    InterviewReadinessOut,
    InterviewSessionCreate,
    InterviewSessionDetailOut,
    InterviewSessionSummaryOut,
)
from security.dependencies import get_current_user
from services import interview_prep_service, interview_readiness_service, resume_extractor

router = APIRouter()


def _get_owned_session(db: Session, session_id: int, user_id: int) -> InterviewSession:
    sess = (
        db.query(InterviewSession)
        .filter(InterviewSession.id == session_id, InterviewSession.user_id == user_id)
        .first()
    )
    if not sess:
        raise HTTPException(status_code=404, detail="Interview session not found")
    return sess


def _get_owned_question(db: Session, question_id: int, user_id: int) -> InterviewQuestion:
    q = (
        db.query(InterviewQuestion)
        .filter(InterviewQuestion.id == question_id, InterviewQuestion.user_id == user_id)
        .first()
    )
    if not q:
        raise HTTPException(status_code=404, detail="Interview question not found")
    return q


def _get_owned_attempt(db: Session, attempt_id: int, user_id: int) -> InterviewAttempt:
    att = (
        db.query(InterviewAttempt)
        .filter(InterviewAttempt.id == attempt_id, InterviewAttempt.user_id == user_id)
        .first()
    )
    if not att:
        raise HTTPException(status_code=404, detail="Interview attempt not found")
    return att


@router.get("/readiness", response_model=InterviewReadinessOut)
def get_interview_readiness(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    sessions = (
        db.query(InterviewSession)
        .options(selectinload(InterviewSession.questions).selectinload(InterviewQuestion.attempts)
                 .defer(InterviewAttempt.answer_text))
        .filter(InterviewSession.user_id == user.id)
        .order_by(InterviewSession.created_at.desc(), InterviewSession.id.desc())
        .all()
    )
    job_ids = {int(s.job_id) for s in sessions if s.job_id is not None}
    app_ids = {int(s.application_id) for s in sessions if s.application_id is not None}

    owned_job_ids: set[int] = set()
    if job_ids:
        owned_job_ids = {
            int(r[0])
            for r in db.query(Job.id).filter(Job.user_id == user.id, Job.id.in_(job_ids)).all()
        }

    owned_app_ids: set[int] = set()
    if app_ids:
        owned_app_ids = {
            int(r[0])
            for r in db.query(Application.id)
            .filter(Application.user_id == user.id, Application.id.in_(app_ids))
            .all()
        }

    return interview_readiness_service.build_interview_readiness_summary(
        user_id=user.id,
        sessions=sessions,
        owned_job_ids=owned_job_ids,
        owned_app_ids=owned_app_ids,
    )


@router.get("/sessions", response_model=list[InterviewSessionSummaryOut])
def list_interview_sessions(
    response: Response,
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    base_q = db.query(InterviewSession).filter(InterviewSession.user_id == user.id)
    response.headers["X-Total-Count"] = str(base_q.count())
    q = (
        base_q
        .order_by(InterviewSession.created_at.desc(), InterviewSession.id.desc())
    )
    if offset:
        q = q.offset(offset)
    if limit is not None:
        q = q.limit(limit)
        response.headers["X-Limit"] = str(limit)
        response.headers["X-Offset"] = str(offset)
    sessions = q.all()
    if not sessions:
        return []
    counts = db.query(
        InterviewQuestion.session_id,
        func.count(func.distinct(InterviewQuestion.id)),
        func.count(func.distinct(InterviewAttempt.question_id)),
        func.count(func.distinct(InterviewAttempt.question_id)).filter(InterviewAttempt.feedback_status == "generated"),
    ).outerjoin(InterviewAttempt, and_(
        InterviewAttempt.question_id == InterviewQuestion.id,
        InterviewAttempt.session_id == InterviewQuestion.session_id,
        InterviewAttempt.user_id == user.id,
    )).filter(
        InterviewQuestion.user_id == user.id,
        InterviewQuestion.session_id.in_([s.id for s in sessions]),
    ).group_by(InterviewQuestion.session_id)
    by_session = {sid: (total, answered, feedback) for sid, total, answered, feedback in counts}
    out = []
    for s in sessions:
        total, answered, fb_count = by_session.get(s.id, (0, 0, 0))
        out.append(
            InterviewSessionSummaryOut(
                id=s.id,
                job_id=s.job_id,
                application_id=s.application_id,
                title=s.title,
                company=s.company,
                provider=s.provider,
                model=s.model,
                generation_status=s.generation_status,
                error_message=s.error_message,
                question_count=total,
                answered_count=answered,
                feedback_count=fb_count,
                created_at=s.created_at,
                updated_at=s.updated_at,
            )
        )
    return out


@router.post("/sessions", response_model=InterviewSessionDetailOut, status_code=201)
def create_interview_session(
    payload: InterviewSessionCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    job = db.query(Job).filter(Job.id == payload.job_id, Job.user_id == user.id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if payload.application_id is not None:
        app_rec = (
            db.query(Application)
            .filter(Application.id == payload.application_id, Application.user_id == user.id)
            .first()
        )
        if not app_rec:
            raise HTTPException(status_code=404, detail="Application not found")
        if app_rec.job_id is not None and app_rec.job_id != job.id:
            raise HTTPException(status_code=422, detail="Choose the job linked to this application")

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    docs = db.query(Document).filter(Document.user_id == user.id).all()
    resume_ctx = resume_extractor.extract_user_resume_context(
        docs, max_chars=8000, preserve_newlines=True
    )

    gen = interview_prep_service.generate_interview_questions(
        job, profile, resume_ctx.get("extracted_text") or ""
    )

    sess = InterviewSession(
        user_id=user.id,
        job_id=job.id,
        application_id=payload.application_id,
        title=job.title or job.url or f"Job #{job.id}",
        company=job.company,
        provider=gen["provider"],
        model=gen["model"],
        generation_status=gen["status"],
        error_message=gen["error"],
        skill_gap_snapshot=gen["skill_gap_snapshot"],
    )
    db.add(sess)
    db.flush()

    for q_data in gen["questions"]:
        db.add(
            InterviewQuestion(
                session_id=sess.id,
                user_id=user.id,
                question_index=q_data["question_index"],
                category=q_data["category"],
                difficulty=q_data["difficulty"],
                source=q_data.get("source") or "deterministic",
                question=q_data["question"],
                relevant_requirement=q_data.get("relevant_requirement") or None,
                why_it_matters=q_data.get("why_it_matters") or None,
                answer_guidance=q_data.get("answer_guidance") or None,
                verified_evidence=q_data.get("verified_evidence") or [],
            )
        )

    db.commit()
    db.refresh(sess)
    return sess


@router.get("/sessions/{session_id}", response_model=InterviewSessionDetailOut)
def get_interview_session(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return _get_owned_session(db, session_id, user.id)


@router.delete("/sessions/{session_id}")
def delete_interview_session(
    session_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    sess = _get_owned_session(db, session_id, user.id)
    db.delete(sess)
    db.commit()
    return {"deleted": True, "session_id": session_id}


@router.post("/questions/{question_id}/attempts", response_model=InterviewAttemptOut, status_code=201)
def save_interview_attempt(
    question_id: int,
    payload: InterviewAttemptCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    cleaned = payload.answer_text.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="Answer text cannot be empty.")

    dialect_name = (db.bind.dialect.name if db.bind is not None else "")
    max_retries = 5
    for _attempt_try in range(max_retries):
        q_query = db.query(InterviewQuestion).filter(
            InterviewQuestion.id == question_id,
            InterviewQuestion.user_id == user.id,
        )
        if dialect_name == "postgresql":
            q_query = q_query.with_for_update()
        q = q_query.first()
        if not q:
            raise HTTPException(status_code=404, detail="Interview question not found")

        max_num = (
            db.query(func.max(InterviewAttempt.attempt_number))
            .filter(InterviewAttempt.question_id == q.id)
            .scalar()
        )
        att = InterviewAttempt(
            question_id=q.id,
            session_id=q.session_id,
            user_id=user.id,
            attempt_number=int(max_num or 0) + 1,
            answer_text=cleaned,
            feedback_status="pending",
            feedback=None,
            feedback_error=None,
        )
        db.add(att)
        try:
            db.commit()
            db.refresh(att)
            return att
        except IntegrityError:
            db.rollback()
            continue

    raise HTTPException(
        status_code=409,
        detail="Concurrent retry conflict while allocating attempt number. Please try again.",
    )


@router.post("/attempts/{attempt_id}/feedback", response_model=InterviewAttemptOut)
def generate_attempt_feedback(
    attempt_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    att = _get_owned_attempt(db, attempt_id, user.id)
    q = _get_owned_question(db, att.question_id, user.id)
    sess = _get_owned_session(db, q.session_id, user.id)
    if att.session_id != sess.id or q.session_id != sess.id:
        raise HTTPException(status_code=404, detail="Interview attempt not found")
    snapshot = sess.skill_gap_snapshot if isinstance(sess.skill_gap_snapshot, dict) else {}

    res = interview_prep_service.evaluate_interview_answer(q, att.answer_text, snapshot)
    att.feedback_status = res["status"]
    att.feedback = res["feedback"]
    att.feedback_error = res["error"]
    db.commit()
    db.refresh(att)
    return att
