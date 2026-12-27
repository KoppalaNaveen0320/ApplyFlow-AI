"""Job workspace & candidate-job intelligence routes."""
from datetime import datetime, timezone
import re
import threading
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import or_, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from config import settings
from models.application import Application
from models.database import get_db
from models.document import Document
from models.job import Job
from models.profile import Profile
from models.user import User
from schemas.ai import GenerateJobDescriptionRequest, GroundedRequirementItem, JobAnalysisResult
from schemas.job import JobBatchCreate, JobBatchResult, JobCreate, JobOut, JobUpdate
from security.dependencies import get_current_user
from services import compatibility_engine, groq_service, job_extractor, local_ai_pipeline_service, resume_extractor, single_flight_lock, url_validator

router = APIRouter()


def _get_analyze_lock(user_id: int, job_id: int, prompt_version: str) -> threading.Lock:
    return single_flight_lock.get_local_analyze_lock(user_id, job_id, prompt_version)

TRACKING_QUERY_PARAMS = url_validator.TRACKING_QUERY_PARAMS

ACCESS_WALL_MARKERS = (
    "captcha",
    "verify you are human",
    "cf-browser-verification",
    "cloudflare",
    "authwall",
    "sign in to view",
    "please enable cookies",
    "access denied",
)

COMMON_COMPETENCIES = [
    "python", "javascript", "typescript", "react", "vue", "angular", "next.js", "node.js",
    "fastapi", "django", "flask", "sql", "postgresql", "mysql", "sqlite", "mongodb", "redis",
    "docker", "kubernetes", "aws", "gcp", "azure", "terraform", "ci/cd", "git",
    "html", "css", "tailwind", "figma", "sketch", "prototyping", "design systems",
    "user research", "ux research", "product design", "accessibility", "wcag", "wireframing",
    "product strategy", "roadmap", "agile", "scrum", "analytics", "a/b testing",
    "machine learning", "pytorch", "tensorflow", "data analysis", "spark", "airflow",
    "java", "go", "rust", "c++", "graphql", "rest api", "microservices", "security",
]


def normalize_job_url(raw_url: str) -> Optional[str]:
    return url_validator.normalize_job_url(raw_url)


def _merge_url_validation_metadata(job: Job, validation: Dict[str, Any]) -> None:
    meta = dict(job.extraction_metadata) if isinstance(job.extraction_metadata, dict) else {}
    meta["url_validation"] = {
        "status": validation["status"],
        "message": validation["message"],
        "reason_code": validation["reason_code"],
        "http_status": validation["http_status"],
        "final_url": validation["final_url"],
        "redirect_count": validation["redirect_count"],
        "checked_at": validation["checked_at"],
    }
    if validation.get("final_url"):
        meta["canonical_url"] = validation["final_url"]
    if validation.get("redirect_count") is not None:
        meta["redirect_count"] = validation["redirect_count"]
    job.extraction_metadata = meta
    job.url_status = validation["status"]


def infer_job_source(normalized_url: Optional[str]) -> str:
    if not normalized_url:
        return "Manual entry"
    return job_extractor.classify_job_url(normalized_url).get("platform") or "Company site"


def _extract_job_metadata(normalized_url: str) -> Dict[str, Any]:
    """Delegate extraction to the universal SSRF-safe multi-adapter extraction engine."""
    return job_extractor.extract_from_url(normalized_url)


def _apply_universal_extraction_to_job(
    job: Job,
    extracted: Dict[str, Any],
    *,
    run_groq_classify: bool = True,
) -> None:
    """Apply universal extraction result and optional Groq content identification without fabricating employer data."""
    meta = dict(extracted.get("metadata") or {})
    job.url_classification = meta.get("url_type") or job.url_classification
    job.url_status = extracted.get("url_status") or "inaccessible"
    if meta.get("platform") and (not job.source or job.source in ("forms.gle", "Manual entry", meta.get("domain"))):
        job.source = meta["platform"][:100]

    if extracted.get("title") and not job.title:
        job.title = str(extracted["title"])[:255]
    if extracted.get("company") and not job.company:
        job.company = str(extracted["company"])[:255]
    if extracted.get("location") and not job.location:
        job.location = str(extracted["location"])[:255]

    raw_text = (extracted.get("raw_text") or extracted.get("description") or "").strip()
    ext_status = extracted.get("extraction_status") or "failed"

    if extracted.get("description") and raw_text:
        ai_cfg = settings.get_ai_config_status()
        if run_groq_classify and ai_cfg.get("provider") == "groq" and ai_cfg["configured"]:
            try:
                groq_service.check_user_rate_limit(job.user_id)
                ident = groq_service.identify_and_structure_job(
                    raw_text=raw_text,
                    url_classification=meta.get("url_type") or "generic_web_page",
                    platform=meta.get("platform") or (job.source or "Web Page"),
                    title_hint=job.title,
                    company_hint=job.company,
                    location_hint=job.location,
                )
                meta["content_classification"] = ident.content_classification
                meta["work_mode"] = ident.work_mode
                meta["employment_type"] = ident.employment_type
                meta["salary_or_compensation"] = ident.salary_or_compensation
                meta["experience_range"] = ident.experience_range
                meta["application_deadline"] = ident.application_deadline
                meta["application_instructions"] = ident.application_instructions
                if ident.fields_extracted:
                    meta["fields_extracted"] = list(dict.fromkeys((meta.get("fields_extracted") or []) + ident.fields_extracted))

                if ident.job_title and not job.title:
                    job.title = ident.job_title[:255]
                if ident.company_name and not job.company:
                    job.company = ident.company_name[:255]
                if ident.location and not job.location:
                    job.location = ident.location[:255]

                if ident.has_sufficient_job_details:
                    job.description = extracted["description"]
                    job.description_source = "employer_verified"
                    job.extraction_status = "completed"
                    job.extracted_at = datetime.now(timezone.utc)
                    job.ai_provider = "groq"
                    job.ai_model = ai_cfg["model"]
                    raw_reqs = JobAnalysisResult(
                        job_title=job.title or ident.job_title,
                        company_name=job.company or ident.company_name,
                        required_skills=ident.required_skills,
                        preferred_skills=ident.preferred_skills,
                        experience_requirements=[ident.experience_range] if ident.experience_range else [],
                        education_requirements=ident.education_requirements,
                        responsibilities=ident.responsibilities,
                        technical_tools=ident.technical_tools,
                        important_qualifications=ident.qualifications + ident.eligibility_requirements,
                        grounded_requirements=[
                            *[GroundedRequirementItem(name=s, category="skill", classification="required", evidence_quote=s, provenance="employer_verified") for s in ident.required_skills],
                            *[GroundedRequirementItem(name=t, category="tool", classification="required", evidence_quote=t, provenance="employer_verified") for t in ident.technical_tools],
                            *[GroundedRequirementItem(name=p, category="skill", classification="preferred", evidence_quote=p, provenance="employer_verified") for p in ident.preferred_skills],
                        ],
                    )
                    verified_reqs = groq_service.verify_grounded_requirements(raw_reqs, extracted["description"], "employer_verified")
                    job.extracted_requirements = verified_reqs.model_dump()
                    meta["source_classification"] = "employer_verified"
                    meta["confidence_level"] = "high"
                else:
                    # Extracted text was an applicant questionnaire / form / insufficient info — do NOT misclassify as employer_verified
                    if job.description_source != "ai_inferred":
                        job.description = None
                        job.description_source = "unknown"
                    job.extraction_status = "partial" if job.title else "title_required"
                    meta["source_classification"] = "unknown"
                    meta["confidence_level"] = "low"
                    meta["error_reason"] = (
                        f"Page classified as '{ident.content_classification}' with insufficient employer role requirements."
                    )
                job.extraction_metadata = meta
                return
            except groq_service.GroqServiceError as exc:
                meta.setdefault("warnings", []).append(f"Groq classification skipped ({exc.code}); kept extracted content.")

        # Groq unconfigured or fallback when real description was extracted
        job.description = extracted["description"]
        job.description_source = extracted.get("source_classification") or "employer_verified"
        job.extraction_status = "completed"
        job.extracted_at = datetime.now(timezone.utc)
    else:
        if job.description_source != "ai_inferred" or not job.description:
            job.description_source = "unknown" if not job.description else job.description_source
            job.extraction_status = ext_status

    job.extraction_metadata = meta


def _contains_term(text_lower: str, term: str) -> bool:
    return compatibility_engine.contains_term(text_lower, term)


def _compute_real_analysis(
    job: Job,
    profile: Optional[Profile],
    documents: List[Document],
    resume_ctx: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Delegate to the single authoritative universal deterministic compatibility engine."""
    return compatibility_engine.compute_compatibility(
        job,
        profile,
        documents,
        resume_ctx=resume_ctx,
        ai_cfg=settings.get_ai_config_status(),
    )


def _get_owned_job(db: Session, job_id: int, user_id: int) -> Job:
    job = db.query(Job).filter(Job.id == job_id, Job.user_id == user_id).first()
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/", response_model=list[JobOut])
@router.get("", response_model=list[JobOut], include_in_schema=False)
def list_jobs(
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
    search: Optional[str] = Query(None),
    source: Optional[str] = Query(None),
    extraction_status: Optional[str] = Query(None),
    analysis_status: Optional[str] = Query(None),
    sort: str = Query("newest", pattern="^(newest|oldest|deadline|company)$"),
    limit: Optional[int] = Query(None, ge=1, le=200),
    offset: int = Query(0, ge=0),
):
    query = db.query(Job).filter(Job.user_id == user.id)
    if search:
        term = f"%{search.strip()}%"
        query = query.filter(
            or_(
                Job.title.ilike(term),
                Job.company.ilike(term),
                Job.location.ilike(term),
                Job.url.ilike(term),
            )
        )
    if source:
        query = query.filter(Job.source.ilike(source.strip()))
    if extraction_status:
        query = query.filter(Job.extraction_status == extraction_status.strip())
    if analysis_status:
        query = query.filter(Job.analysis_status == analysis_status.strip())
    response.headers["X-Total-Count"] = str(query.count())
    if sort == "oldest":
        query = query.order_by(Job.created_at.asc(), Job.id.asc())
    elif sort == "deadline":
        query = query.order_by(Job.application_deadline.asc().nulls_last(), Job.id.asc())
    elif sort == "company":
        query = query.order_by(func.lower(Job.company).asc().nulls_last(), Job.id.asc())
    else:
        query = query.order_by(Job.created_at.desc(), Job.id.desc())
    if offset:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)
        response.headers["X-Limit"] = str(limit)
        response.headers["X-Offset"] = str(offset)
    return query.all()


def _apply_ai_inferred_job_and_fit(
    db: Session,
    job: Job,
    user: User,
    regenerate: bool = False,
    *,
    source_override: Optional[str] = None,
    existing_description_override: Optional[str] = None,
    applicant_questions_override: Optional[List[str]] = None,
    draft_only: bool = False,
) -> Dict[str, Any]:
    """Generate (or reuse cached) AI-inferred job description & personalized candidate fit from local Ollama."""
    ai_cfg = settings.get_ai_config_status()
    local = settings.LOCAL_AI_ENABLED
    if local:
        ai_cfg = {**ai_cfg, "model": settings.LOCAL_AI_MODEL}
    if not local:
        return {
            "status": "ai_disabled",
            "ai_provider": "ollama",
            "ai_model": settings.LOCAL_AI_MODEL,
            "cache_hit": False,
            "detail": (
                f"Local AI (Ollama) is currently disabled. Start the staging backend with "
                f"LOCAL_AI_ENABLED=true and model {settings.LOCAL_AI_MODEL}, or paste the job description manually."
            ),
        }

    ext_meta = job.extraction_metadata if isinstance(job.extraction_metadata, dict) else {}
    raw_questions = applicant_questions_override if applicant_questions_override is not None else (ext_meta.get("applicant_questions") or ext_meta.get("form_questions") or [])
    applicant_questions = [str(q).strip() for q in raw_questions if str(q).strip()][:20] if isinstance(raw_questions, list) else []
    eff_source = (source_override or job.source or "").strip() or None
    eff_existing_desc = (
        existing_description_override
        if existing_description_override is not None
        else (job.description if job.description_source != "ai_inferred" else None)
    )

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    documents = db.query(Document).filter(Document.user_id == user.id).all()
    resume_ctx = resume_extractor.extract_user_resume_context(documents)
    minimized_profile = groq_service.build_minimized_profile(
        profile,
        documents,
        resume_excerpt=resume_ctx["extracted_text"] or None,
    )

    cache_key = groq_service.compute_cache_key(
        "ollama-inferred-v3",
        ai_cfg["model"],
        (job.title or "").strip(),
        (job.company or "").strip(),
        (job.location or "").strip(),
        (job.source or "").strip(),
        applicant_questions,
        resume_ctx.get("file_hash") or "",
        minimized_profile,
    )

    if (
        not regenerate
        and job.inferred_cache_key == cache_key
        and job.description
        and job.description_source == "ai_inferred"
        and job.candidate_fit_summary
    ):
        return {
            "status": "generated",
            "ai_provider": "ollama",
            "ai_model": ai_cfg["model"],
            "cache_hit": True,
            "detail": "Loaded cached AI-inferred description and candidate fit.",
        }

    groq_service.check_user_rate_limit(user.id)
    with single_flight_lock.acquire_analysis_lock(db, user.id, job.id, "desc:" + cache_key) as acquired:
        if not acquired:
            return {
                "status": "ai_busy",
                "ai_provider": "ollama",
                "ai_model": ai_cfg["model"],
                "cache_hit": False,
                "detail": "AI description generation is already running for this job. Please wait a moment.",
            }
        db.refresh(job)
        if (
            not regenerate
            and job.inferred_cache_key == cache_key
            and job.description
            and job.description_source == "ai_inferred"
            and job.candidate_fit_summary
        ):
            return {
                "status": "generated",
                "ai_provider": "ollama",
                "ai_model": ai_cfg["model"],
                "cache_hit": True,
                "detail": "Loaded cached AI-inferred description and candidate fit.",
            }
        try:
            combined = local_ai_pipeline_service.infer_role(
                job.title or "",
                company=job.company,
                location=job.location,
                source=eff_source,
                existing_description=eff_existing_desc,
                applicant_questions=applicant_questions,
            )
        except local_ai_pipeline_service.LocalAIServiceError as exc:
            status_map = {
                "model_missing": "model_missing",
                "unavailable": "ollama_unavailable",
                "timeout": "ai_timeout",
                "busy": "ai_busy",
                "disabled": "ai_disabled",
            }
            return {
                "status": status_map.get(exc.status, "ai_error"),
                "ai_provider": "ollama",
                "ai_model": ai_cfg["model"],
                "cache_hit": False,
                "detail": exc.message,
            }

    formatted_desc = groq_service.format_inferred_job_description(
        combined.job_description,
        company=job.company,
        location=job.location,
    )
    inferred_disclaimer = (
        "AI-generated role description. These responsibilities and qualifications are inferred "
        "from the job title and have not been verified by the employer."
    )
    if draft_only:
        return {
            "status": "generated",
            "ai_provider": "ollama",
            "ai_model": ai_cfg["model"],
            "cache_hit": False,
            "separate_draft_description": formatted_desc,
            "disclaimer": inferred_disclaimer,
            "detail": inferred_disclaimer,
        }
    reqs_obj = JobAnalysisResult(
        job_title=combined.job_description.job_title,
        company_name=job.company,
        required_skills=combined.job_description.required_skills,
        preferred_skills=combined.job_description.preferred_skills,
        experience_requirements=combined.job_description.experience_requirements,
        education_requirements=combined.job_description.education_requirements,
        responsibilities=combined.job_description.responsibilities,
        technical_tools=combined.job_description.technical_tools,
        important_qualifications=combined.job_description.other_requirements,
    )
    job.description = formatted_desc
    job.description_source = "ai_inferred"
    job.extraction_status = "ai_inferred"
    job.extracted_requirements = reqs_obj.model_dump()
    job.inferred_cache_key = cache_key
    job.ai_cache_key = None
    job.ai_provider = "ollama" if local else "groq"
    job.ai_model = ai_cfg["model"]
    job.extracted_at = datetime.now(timezone.utc)

    # Refresh authoritative deterministic compatibility first so fit summary & analysis match 100%
    det = _compute_real_analysis(job, profile, documents, resume_ctx=resume_ctx)
    fit_dict = combined.candidate_fit.model_dump()
    fit_dict["matching_skills"] = det["matching_skills"]
    fit_dict["missing_skills"] = det["missing_skills"]
    fit_dict["missing_required_skills"] = det["missing_required_skills"]
    fit_dict["missing_preferred_skills"] = det["missing_preferred_skills"]
    fit_dict["match_score"] = det["match_score"]
    fit_dict["score_status"] = det["score_status"]
    fit_dict["data_sufficiency"] = det["data_sufficiency"]
    fit_dict["generated_at"] = datetime.now(timezone.utc).isoformat()
    fit_dict["based_on_source"] = "ai_inferred"
    fit_dict["resume_used"] = resume_ctx.get("original_name")
    fit_dict["resume_text_extracted"] = bool(resume_ctx.get("extracted_text"))
    job.candidate_fit_summary = fit_dict

    missing_req = det["missing_required_skills"]
    missing_pref = det["missing_preferred_skills"]
    gap_parts = []
    if missing_req:
        gap_parts.append(f"Missing required skills: {', '.join(missing_req)}.")
    if missing_pref:
        gap_parts.append(f"Preferred (optional) skill gaps: {', '.join(missing_pref)}.")
    det["extracted_requirements"] = job.extracted_requirements
    det["candidate_fit_summary"] = fit_dict
    det["ai_provider_status"] = "generated"
    det["ai_explanation"] = {
        "summary": combined.candidate_fit.fit_summary,
        "matching_skills_explanation": (
            "Matched verified skills: " + ", ".join(det["matching_skills"])
            if det["matching_skills"]
            else f"0 of {len(missing_req) + len(missing_pref)} role skills matched verified profile/resume evidence."
        ),
        "missing_skills_explanation": (
            " ".join(gap_parts)
            if gap_parts
            else "No missing required or preferred skills detected against inferred role expectations."
        ),
        "experience_observations": det["experience_alignment"]["summary"],
        "resume_recommendation_reasoning": (
            f"Resume context: {resume_ctx['extraction_note']}"
            + (f" ({resume_ctx['original_name']})" if resume_ctx.get("original_name") else "")
        ),
        "disclaimer": (
            "Compatibility score and fit analysis are based on an AI-inferred role description "
            "(not an employer posting) and may not reflect actual employer criteria."
        ),
    }
    job.analysis = det
    job.analysis_status = "completed"
    job.analyzed_at = datetime.now(timezone.utc)
    return {
        "status": "generated",
        "ai_provider": "ollama",
        "ai_model": ai_cfg["model"],
        "cache_hit": False,
        "detail": "Generated AI-inferred job description from available context. Review before saving.",
    }


@router.post("/validate-url")
def validate_job_url_route(
    payload: Dict[str, Any],
    user: User = Depends(get_current_user),
):
    """Validate any external job/application URL generically with full SSRF & redirect protection."""
    raw_url = str(payload.get("url") or "").strip()
    check_reach = bool(payload.get("check_reachability", True))
    return url_validator.validate_url(raw_url, check_reachability=check_reach)


@router.post("/", response_model=JobOut, status_code=201)
@router.post("", response_model=JobOut, status_code=201, include_in_schema=False)
def submit_job(data: JobCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    raw_url = (data.url or "").strip() or None
    normalized_url = None
    url_status = "unknown"
    url_validation = None
    extraction_status = "pending"
    description_source = None
    source = data.source

    if raw_url:
        normalized_url = normalize_job_url(raw_url)
        if not normalized_url:
            raise HTTPException(status_code=422, detail="Please enter a valid http:// or https:// job URL")
        url_validation = url_validator.validate_url(raw_url, check_reachability=not (not data.extract and not data.description))
        if not url_validation["save_allowed"]:
            raise HTTPException(status_code=422, detail=url_validation["message"])
        url_status = url_validation["status"]
        existing = (
            db.query(Job)
            .filter(Job.user_id == user.id, Job.normalized_url == normalized_url)
            .first()
        )
        if existing:
            raise HTTPException(status_code=409, detail="This job URL already exists in your workspace")
        if not source:
            source = infer_job_source(normalized_url)
    else:
        if not (data.title and data.title.strip()) and not (data.description and data.description.strip()):
            raise HTTPException(status_code=422, detail="Provide either a job URL or a job title and description")
        source = source or "Manual entry"

    title = data.title.strip() if data.title else None
    company = data.company.strip() if data.company else None
    location = data.location.strip() if data.location else None
    description = data.description.strip() if data.description else None
    url_info = job_extractor.classify_job_url(normalized_url) if normalized_url else None

    job = Job(
        user_id=user.id,
        url=raw_url,
        normalized_url=normalized_url,
        url_classification=url_info["url_classification"] if url_info else "manual_entry",
        company=company,
        title=title,
        source=source,
        location=location,
        description=description,
        description_source=(data.description_source or "user_provided") if description else None,
        url_status=url_status,
        extraction_status="completed" if description else "pending",
        analysis_status="pending",
        extracted_at=datetime.now(timezone.utc) if description else None,
        application_deadline=data.application_deadline,
    )

    if url_validation is not None:
        _merge_url_validation_metadata(job, url_validation)

    if not description and normalized_url and data.extract:
        extracted = _extract_job_metadata(normalized_url)
        _apply_universal_extraction_to_job(job, extracted, run_groq_classify=False)
        if url_validation is not None and extracted.get("url_status") != "valid":
            # Preserve exact validator state (valid/invalid/unreachable/unknown)
            _merge_url_validation_metadata(job, url_validation)

    try:
        db.add(job)
        db.commit()
        db.refresh(job)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="This job URL already exists in your workspace")

    # Priority 2: If automatic extraction/generation is enabled AND URL extraction didn't yield a JD AND job title exists, infer role details
    if data.extract and not job.description and job.title and len(job.title.strip()) >= 2:
        try:
            gen_res = _apply_ai_inferred_job_and_fit(db, job, user)
            if gen_res["status"] == "generated":
                db.commit()
                db.refresh(job)
        except groq_service.GroqServiceError:
            db.rollback()
            db.refresh(job)

    return job


@router.post("/batch", response_model=JobBatchResult, status_code=201)
def submit_jobs_batch(data: JobBatchCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if len(data.urls) > 25:
        raise HTTPException(status_code=422, detail="You can submit up to 25 job URLs at once")

    created: List[Job] = []
    duplicates: List[Dict[str, Any]] = []
    invalid: List[Dict[str, Any]] = []
    seen_in_batch = set()

    for raw in data.urls:
        raw_clean = (raw or "").strip()
        if not raw_clean:
            continue
        norm = normalize_job_url(raw_clean)
        if not norm:
            invalid.append({"url": raw_clean, "reason": "Invalid HTTP/HTTPS URL"})
            continue
        if norm in seen_in_batch:
            duplicates.append({"url": raw_clean, "normalized_url": norm, "reason": "Duplicate in submission"})
            continue
        seen_in_batch.add(norm)

        existing = db.query(Job).filter(Job.user_id == user.id, Job.normalized_url == norm).first()
        if existing:
            duplicates.append({"url": raw_clean, "normalized_url": norm, "existing_job_id": existing.id, "reason": "Already saved in workspace"})
            continue

        url_info = job_extractor.classify_job_url(norm)
        batch_val = url_validator.validate_url(raw_clean, check_reachability=bool(data.extract))
        if not batch_val["save_allowed"]:
            invalid.append({"url": raw_clean, "reason": batch_val["message"]})
            continue
        job = Job(
            user_id=user.id,
            url=raw_clean,
            normalized_url=norm,
            url_classification=url_info["url_classification"],
            source=url_info["platform"],
            url_status=batch_val["status"],
            extraction_status="pending",
            analysis_status="pending",
        )
        _merge_url_validation_metadata(job, batch_val)
        if data.extract and batch_val["status"] != "invalid":
            extracted = _extract_job_metadata(norm)
            _apply_universal_extraction_to_job(job, extracted, run_groq_classify=False)
            if extracted.get("url_status") != "valid":
                _merge_url_validation_metadata(job, batch_val)
        db.add(job)
        try:
            db.commit()
            db.refresh(job)
            created.append(job)
        except IntegrityError:
            db.rollback()
            duplicates.append({"url": raw_clean, "normalized_url": norm, "reason": "Already saved in workspace"})

    return JobBatchResult(created=created, duplicates=duplicates, invalid=invalid)


@router.get("/ai/status")
def get_ai_provider_status(check_embedding: bool = False, user: User = Depends(get_current_user)):
    """Authenticated diagnostic checking active AI configuration, reachability, and model availability."""
    if settings.LOCAL_AI_ENABLED:
        probe = local_ai_pipeline_service.check_ollama_availability(use_cache=False)
        ready = local_ai_pipeline_service.get_ollama_readiness_status()
        merged = dict(probe)
        merged["ready"] = ready["local_ai_ready"]
        merged["warmup_state"] = ready["local_ai_status"]
        merged["warmup_elapsed_ms"] = ready["warmup_elapsed_ms"]
        if check_embedding and probe.get("embedding_available"):
            try:
                vector = local_ai_pipeline_service.embed_local_text("Career profile and job requirements")
                merged["embedding_dimensions"] = len(vector)
                merged["embedding_status"] = "verified"
            except local_ai_pipeline_service.LocalAIServiceError as exc:
                merged["embedding_status"] = exc.status
        return merged
    return local_ai_pipeline_service.check_ollama_availability()


@router.get("/{job_id}", response_model=JobOut)
def get_job(job_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _get_owned_job(db, job_id, user.id)


@router.patch("/{job_id}", response_model=JobOut)
def update_job(job_id: int, updates: JobUpdate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    job = _get_owned_job(db, job_id, user.id)
    data = updates.model_dump(exclude_unset=True)

    previous_inputs = (job.title, job.company, job.location, job.url, job.description, job.description_source)
    if "url" in data:
        raw_url = (data["url"] or "").strip()
        if raw_url:
            norm = normalize_job_url(raw_url)
            if not norm:
                raise HTTPException(status_code=422, detail="Please enter a valid http:// or https:// job URL")
            conflict = (
                db.query(Job)
                .filter(Job.user_id == user.id, Job.normalized_url == norm, Job.id != job.id)
                .first()
            )
            if conflict:
                raise HTTPException(status_code=409, detail="Another job in your workspace already uses this URL")
            url_val = url_validator.validate_url(raw_url, check_reachability=True)
            if not url_val["save_allowed"]:
                raise HTTPException(status_code=422, detail=url_val["message"])
            job.url = raw_url
            job.normalized_url = norm
            _merge_url_validation_metadata(job, url_val)
            if not data.get("source"):
                job.source = infer_job_source(norm)
        else:
            job.url = None
            job.normalized_url = None
            job.url_status = "unknown"

    for field in ("company", "title", "source", "location"):
        if field in data:
            new_val = (data[field] or "").strip() or None
            if field == "title" and new_val != job.title:
                job.ai_cache_key = None
                job.inferred_cache_key = None
            setattr(job, field, new_val)

    if "application_deadline" in data:
        job.application_deadline = data["application_deadline"]

    if "description" in data:
        desc = (data["description"] or "").strip() or None
        desc_changed = desc != job.description
        if desc_changed:
            job.ai_cache_key = None
        job.description = desc
        if desc:
            explicit_src = data.get("description_source")
            if explicit_src in ("employer_verified", "ai_inferred", "user_provided"):
                job.description_source = explicit_src
            elif desc_changed and not desc.startswith("[AI-INFERRED"):
                # Replacing an inferred description with employer/manual text promotes source cleanly
                job.description_source = "user_provided"
                job.inferred_cache_key = None
                job.extracted_requirements = None
            elif not job.description_source:
                job.description_source = "user_provided"
            job.extraction_status = "ai_inferred" if job.description_source == "ai_inferred" else "completed"
        else:
            job.description_source = None
            job.extraction_status = "failed" if job.url_status == "inaccessible" else "pending"

    if not (job.url or job.title or job.description):
        raise HTTPException(status_code=422, detail="Keep a job title, description or URL")
    inputs_changed = previous_inputs != (job.title, job.company, job.location, job.url, job.description, job.description_source)
    if inputs_changed or data.get("extracted_requirements") is not None:
        job.analysis = job.candidate_fit_summary = None
        job.analyzed_at = job.ai_cache_key = job.inferred_cache_key = None
        job.analysis_status = "pending"
        if job.description != previous_inputs[4]:
            job.extracted_requirements = job.extracted_at = None

    if "extracted_requirements" in data and data["extracted_requirements"] is not None:
        validated_reqs = JobAnalysisResult.model_validate(data["extracted_requirements"])
        job.extracted_requirements = validated_reqs.model_dump()
        job.extracted_at = datetime.now(timezone.utc)
        if isinstance(job.analysis, dict):
            updated_analysis = dict(job.analysis)
            updated_analysis["extracted_requirements"] = job.extracted_requirements
            job.analysis = updated_analysis

    try:
        db.commit()
        db.refresh(job)
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Duplicate job URL")
    return job


@router.post("/{job_id}/extract", response_model=JobOut)
def extract_job(job_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    job = _get_owned_job(db, job_id, user.id)
    if not job.normalized_url:
        raise HTTPException(status_code=422, detail="This job does not have a URL to extract from")

    extracted = _extract_job_metadata(job.normalized_url)
    _apply_universal_extraction_to_job(job, extracted, run_groq_classify=True)
    db.commit()
    db.refresh(job)
    return job


@router.post("/{job_id}/generate-description")
def generate_job_description_and_fit(
    job_id: int,
    payload: GenerateJobDescriptionRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Smart Priority 1 -> Priority 2 workflow: try universal URL extraction first; on failure/insufficient info, generate AI-inferred description + candidate fit."""
    job = _get_owned_job(db, job_id, user.id)

    # Guardrail: never silently overwrite authentic employer-provided description unless requesting a separate draft
    is_verified_existing = bool(job.description and job.description_source == "employer_verified")
    if is_verified_existing and not payload.draft_only:
        raise HTTPException(
            status_code=409,
            detail="This job already has an employer-verified description. Edit it manually if changes are needed, or request a separate AI draft.",
        )

    if not payload.draft_only:
        if payload.title is not None:
            cleaned_t = payload.title.strip() or None
            if cleaned_t != job.title:
                job.inferred_cache_key = None
                job.ai_cache_key = None
            job.title = cleaned_t
        if payload.company is not None:
            job.company = payload.company.strip() or None
        if payload.location is not None:
            job.location = payload.location.strip() or None
        if payload.source is not None:
            job.source = payload.source.strip() or job.source

    # Priority 1: attempt real universal URL extraction first when URL exists and not explicitly regenerating AI inference
    if not payload.draft_only and payload.try_extract_first and not payload.regenerate and job.normalized_url and job.description_source != "ai_inferred":
        extracted = _extract_job_metadata(job.normalized_url)
        _apply_universal_extraction_to_job(job, extracted, run_groq_classify=False)
        if job.description and job.description_source == "employer_verified":
            job.ai_cache_key = None
            db.commit()
            db.refresh(job)
            return {
                "job": JobOut.model_validate(job),
                "generation_status": "extracted",
                "description_source": "employer_verified",
                "cache_hit": False,
                "detail": "Extracted verified job description from URL.",
            }

    eff_title = (payload.title or job.title or "").strip() if payload.draft_only else (job.title or "").strip()
    # Priority 2: require ONLY job title before generating inferred role description (existing description is strictly optional!)
    if len(eff_title) < 2:
        if not payload.draft_only and job.extraction_status not in ("auth_required", "captcha_restricted", "unsupported_format", "redirect_failed", "network_timeout"):
            job.extraction_status = "title_required"
            db.commit()
            db.refresh(job)
        meta_err = (job.extraction_metadata or {}).get("error_reason") if isinstance(job.extraction_metadata, dict) else None
        return {
            "job": JobOut.model_validate(job),
            "generation_status": "title_required",
            "description_source": job.description_source,
            "cache_hit": False,
            "detail": (
                f"{meta_err} Enter a job title to generate an AI-inferred role description, or paste the official posting manually."
                if meta_err
                else "Enter a job title to generate an AI-inferred role description, or paste the official posting manually."
            ),
        }

    try:
        gen_res = _apply_ai_inferred_job_and_fit(
            db,
            job,
            user,
            regenerate=payload.regenerate,
            source_override=payload.source,
            existing_description_override=payload.existing_description,
            applicant_questions_override=payload.applicant_questions,
            draft_only=bool(payload.draft_only or is_verified_existing),
        )
        if payload.draft_only or is_verified_existing:
            return {
                "job": JobOut.model_validate(job),
                "generation_status": gen_res["status"],
                "ai_provider": gen_res.get("ai_provider", "ollama"),
                "ai_model": gen_res.get("ai_model", settings.LOCAL_AI_MODEL),
                "description_source": job.description_source,
                "separate_draft_description": gen_res.get("separate_draft_description"),
                "separate_draft_source": "ai_inferred",
                "disclaimer": gen_res.get("disclaimer"),
                "cache_hit": gen_res["cache_hit"],
                "detail": gen_res["detail"],
            }
        if job.description_source == "ai_inferred" and isinstance(job.extraction_metadata, dict):
            meta_copy = dict(job.extraction_metadata)
            meta_copy["source_classification"] = "ai_inferred"
            meta_copy["extraction_status"] = "ai_inferred"
            job.extraction_metadata = meta_copy
        db.commit()
        db.refresh(job)
        return {
            "job": JobOut.model_validate(job),
            "generation_status": gen_res["status"],
            "ai_provider": gen_res.get("ai_provider", "ollama"),
            "ai_model": gen_res.get("ai_model", settings.LOCAL_AI_MODEL),
            "description_source": job.description_source,
            "disclaimer": (
                "AI-generated role description. These responsibilities and qualifications are inferred "
                "from the job title and have not been verified by the employer."
            ),
            "cache_hit": gen_res["cache_hit"],
            "detail": gen_res["detail"],
        }
    except groq_service.GroqServiceError as exc:
        db.rollback()
        db.refresh(job)
        if exc.code == "rate_limit_local":
            raise HTTPException(status_code=429, detail=exc.message)
        return {
            "job": JobOut.model_validate(job),
            "generation_status": "ai_unavailable" if exc.code == "unconfigured" else "ai_error",
            "description_source": job.description_source,
            "cache_hit": False,
            "detail": exc.message,
        }


@router.post("/{job_id}/analyze", response_model=JobOut)
def analyze_job(job_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    job = _get_owned_job(db, job_id, user.id)
    if not (job.description and job.description.strip()):
        raise HTTPException(
            status_code=422,
            detail="Job description is required before analysis. Paste or extract the job description first.",
        )

    profile = db.query(Profile).filter(Profile.user_id == user.id).first()
    documents = db.query(Document).filter(Document.user_id == user.id).all()

    ai_cfg = settings.get_ai_config_status()
    resume_ctx = resume_extractor.extract_user_resume_context(
        documents, max_chars=8000, preserve_newlines=True
    )

    # Dedicated local Ollama branch (Stage 2.7): zero Groq fallback, compat-v3.1 stays authoritative scorer
    if settings.LOCAL_AI_ENABLED:
        resume_ctx_nl = resume_ctx
        analysis = _compute_real_analysis(job, profile, documents, resume_ctx=resume_ctx_nl)
        if isinstance(job.candidate_fit_summary, dict):
            synced_fit = dict(job.candidate_fit_summary)
            synced_fit["matching_skills"] = analysis["matching_skills"]
            synced_fit["missing_skills"] = analysis["missing_skills"]
            synced_fit["missing_required_skills"] = analysis["missing_required_skills"]
            synced_fit["missing_preferred_skills"] = analysis["missing_preferred_skills"]
            synced_fit["match_score"] = analysis["match_score"]
            synced_fit["score_status"] = analysis["score_status"]
            synced_fit["data_sufficiency"] = analysis["data_sufficiency"]
            job.candidate_fit_summary = synced_fit
            analysis["candidate_fit_summary"] = synced_fit

        local_cache_key = groq_service.compute_cache_key(
            compatibility_engine.ENGINE_VERSION,
            local_ai_pipeline_service.LOCAL_AI_PIPELINE_VERSION,
            settings.LOCAL_AI_MODEL,
            job.title or "",
            job.company or "",
            job.description or "",
            job.description_source or "",
            resume_ctx_nl.get("file_hash") or "",
            analysis.get("match_score"),
            analysis.get("matching_skills"),
            analysis.get("missing_skills"),
        )
        with single_flight_lock.acquire_analysis_lock(
            db, user.id, job.id, local_ai_pipeline_service.LOCAL_AI_PIPELINE_VERSION
        ) as lock_acquired:
            if not lock_acquired:
                # Non-blocking cross-process contention: recheck cache once, else return safe in_progress + deterministic score.
                db.refresh(job)
                existing_analysis = job.analysis if isinstance(job.analysis, dict) else {}
                if (
                    job.ai_cache_key == local_cache_key
                    and existing_analysis.get("ai_provider") == "ollama"
                    and existing_analysis.get("ai_provider_status") == "generated"
                    and isinstance(existing_analysis.get("local_ai_evidence"), dict)
                ):
                    analysis = _compute_real_analysis(job, profile, documents, resume_ctx=resume_ctx_nl)
                    analysis["ai_provider"] = "ollama"
                    analysis["ai_model"] = settings.LOCAL_AI_MODEL
                    analysis["ai_service_configured"] = True
                    analysis["ai_service_status"] = "available"
                    analysis["ai_provider_status"] = "generated"
                    analysis["ai_error"] = None
                    analysis["ai_cache_hit"] = True
                    analysis["local_ai_evidence"] = existing_analysis["local_ai_evidence"]
                    job.analysis = analysis
                    job.analysis_status = "completed"
                    job.analyzed_at = datetime.now(timezone.utc)
                    db.commit()
                    db.refresh(job)
                    return job

                analysis["ai_provider"] = "ollama"
                analysis["ai_model"] = settings.LOCAL_AI_MODEL
                analysis["ai_service_configured"] = True
                analysis["ai_service_status"] = "in_progress"
                analysis["ai_provider_status"] = "in_progress"
                analysis["ai_error"] = "Analysis is already in progress on another worker; deterministic compatibility results are shown."
                analysis["ai_cache_hit"] = False
                # Detach ORM object before attaching transient in_progress payload so we NEVER overwrite
                # the owning worker's completed DB row upon commit or session flush.
                db.expunge(job)
                job.analysis = analysis
                return job

            try:
                db.refresh(job)
                existing_analysis = job.analysis if isinstance(job.analysis, dict) else {}
                if (
                    job.ai_cache_key == local_cache_key
                    and existing_analysis.get("ai_provider") == "ollama"
                    and existing_analysis.get("ai_provider_status") == "generated"
                    and isinstance(existing_analysis.get("local_ai_evidence"), dict)
                ):
                    analysis = _compute_real_analysis(job, profile, documents, resume_ctx=resume_ctx_nl)
                    analysis["ai_provider"] = "ollama"
                    analysis["ai_model"] = settings.LOCAL_AI_MODEL
                    analysis["ai_service_configured"] = True
                    analysis["ai_service_status"] = "configured"
                    analysis["ai_provider_status"] = "generated"
                    analysis["ai_error"] = None
                    analysis["ai_cache_hit"] = True
                    analysis["local_ai_evidence"] = existing_analysis["local_ai_evidence"]
                    job.analysis = analysis
                    job.analysis_status = "completed"
                    job.analyzed_at = datetime.now(timezone.utc)
                    db.commit()
                    db.refresh(job)
                    return job

                local_res = local_ai_pipeline_service.run_local_ai_extraction(
                    resume_ctx_nl.get("extracted_text") or "",
                    job.description or "",
                )
                analysis["ai_provider"] = "ollama"
                analysis["ai_model"] = local_res.get("model") or settings.LOCAL_AI_MODEL
                analysis["ai_service_configured"] = True
                analysis["ai_service_status"] = "available" if local_res.get("status") == "generated" else local_res.get("status")
                analysis["ai_provider_status"] = local_res.get("status")
                analysis["ai_error"] = local_res.get("error")
                analysis["ai_cache_hit"] = False
                if local_res.get("status") == "generated" and isinstance(local_res.get("evidence"), dict):
                    analysis["local_ai_evidence"] = local_res["evidence"]
                    job.ai_provider = "ollama"
                    job.ai_model = analysis["ai_model"]
                    job.ai_cache_key = local_cache_key

                job.analysis = analysis
                job.analysis_status = "completed"
                job.analyzed_at = datetime.now(timezone.utc)
                db.commit()
                db.refresh(job)
                return job
            except Exception:
                db.rollback()
                raise

    # 1. Always preserve and run the single authoritative deterministic compatibility engine first
    analysis = _compute_real_analysis(job, profile, documents, resume_ctx=resume_ctx)
    if isinstance(job.candidate_fit_summary, dict):
        synced_fit = dict(job.candidate_fit_summary)
        synced_fit["matching_skills"] = analysis["matching_skills"]
        synced_fit["missing_skills"] = analysis["missing_skills"]
        synced_fit["missing_required_skills"] = analysis["missing_required_skills"]
        synced_fit["missing_preferred_skills"] = analysis["missing_preferred_skills"]
        synced_fit["match_score"] = analysis["match_score"]
        synced_fit["score_status"] = analysis["score_status"]
        synced_fit["data_sufficiency"] = analysis["data_sufficiency"]
        job.candidate_fit_summary = synced_fit
        analysis["candidate_fit_summary"] = synced_fit

    minimized_profile = groq_service.build_minimized_profile(
        profile,
        documents,
        resume_excerpt=resume_ctx["extracted_text"] or None,
    )
    def _make_cache_key(an_dict: Dict[str, Any]) -> str:
        return groq_service.compute_cache_key(
            compatibility_engine.ENGINE_VERSION,
            groq_service.PROMPT_VERSION,
            ai_cfg["model"],
            job.title or "",
            job.company or "",
            job.description or "",
            job.description_source or "",
            resume_ctx.get("file_hash") or "",
            minimized_profile,
            an_dict.get("match_score"),
            an_dict.get("matching_skills"),
            an_dict.get("missing_skills"),
        )

    cache_key = _make_cache_key(analysis)

    existing_analysis = job.analysis if isinstance(job.analysis, dict) else {}
    if (
        ai_cfg["configured"]
        and job.ai_cache_key == cache_key
        and existing_analysis.get("ai_provider_status") == "generated"
        and existing_analysis.get("ai_explanation")
    ):
        analysis["extracted_requirements"] = job.extracted_requirements or existing_analysis.get("extracted_requirements")
        analysis["ai_explanation"] = existing_analysis["ai_explanation"]
        analysis["ai_provider_status"] = "generated"
        analysis["ai_provider"] = job.ai_provider or "groq"
        analysis["ai_model"] = job.ai_model or ai_cfg["model"]
        analysis["ai_error"] = None
        analysis["ai_cache_hit"] = True
    elif ai_cfg["configured"]:
        # Cross-process advisory lock (PG) / process-local lock (SQLite) covers cache check, inference, AND db.commit()
        with single_flight_lock.acquire_analysis_lock(
            db, user.id, job.id, groq_service.PROMPT_VERSION
        ) as lock_acquired:
            if not lock_acquired:
                db.refresh(job)
                existing_analysis = job.analysis if isinstance(job.analysis, dict) else {}
                if (
                    job.ai_cache_key == cache_key
                    and existing_analysis.get("ai_provider_status") == "generated"
                    and existing_analysis.get("ai_explanation")
                ):
                    analysis["extracted_requirements"] = job.extracted_requirements or existing_analysis.get("extracted_requirements")
                    analysis["ai_explanation"] = existing_analysis["ai_explanation"]
                    analysis["ai_provider_status"] = "generated"
                    analysis["ai_provider"] = job.ai_provider or "groq"
                    analysis["ai_model"] = job.ai_model or ai_cfg["model"]
                    analysis["ai_error"] = None
                    analysis["ai_cache_hit"] = True
                else:
                    analysis["ai_provider_status"] = "in_progress"
                    analysis["ai_provider"] = "groq"
                    analysis["ai_model"] = ai_cfg["model"]
                    analysis["ai_error"] = "Analysis is already in progress on another worker; deterministic compatibility results are shown."
                    analysis["ai_cache_hit"] = False
                db.expunge(job)
                job.analysis = analysis
                return job
            try:
                db.refresh(job)
                analysis = _compute_real_analysis(job, profile, documents, resume_ctx=resume_ctx)
                cache_key = _make_cache_key(analysis)
                existing_analysis = job.analysis if isinstance(job.analysis, dict) else {}
                if (
                    job.ai_cache_key == cache_key
                    and existing_analysis.get("ai_provider_status") == "generated"
                    and existing_analysis.get("ai_explanation")
                ):
                    analysis["extracted_requirements"] = job.extracted_requirements or existing_analysis.get("extracted_requirements")
                    analysis["ai_explanation"] = existing_analysis["ai_explanation"]
                    analysis["ai_provider_status"] = "generated"
                    analysis["ai_provider"] = job.ai_provider or "groq"
                    analysis["ai_model"] = job.ai_model or ai_cfg["model"]
                    analysis["ai_error"] = None
                    analysis["ai_cache_hit"] = True
                else:
                    try:
                        groq_service.check_user_rate_limit(user.id)
                        if isinstance(job.extracted_requirements, dict) and job.extracted_requirements:
                            extracted = JobAnalysisResult.model_validate(job.extracted_requirements)
                        else:
                            extracted = groq_service.analyze_job_description(job.title, job.company, job.description)

                        desc_src = job.description_source or "user_provided"
                        extracted = groq_service.verify_grounded_requirements(extracted, job.description, desc_src)
                        extracted_dict = extracted.model_dump()
                        has_verified_grounded = any(
                            g.get("provenance") == "employer_verified"
                            for g in (extracted_dict.get("grounded_requirements") or [])
                        )

                        if has_verified_grounded and desc_src != "ai_inferred":
                            job.extracted_requirements = extracted_dict
                            analysis = _compute_real_analysis(job, profile, documents, resume_ctx=resume_ctx)
                            if isinstance(job.candidate_fit_summary, dict):
                                synced_fit = dict(job.candidate_fit_summary)
                                synced_fit["matching_skills"] = analysis["matching_skills"]
                                synced_fit["missing_skills"] = analysis["missing_skills"]
                                synced_fit["missing_required_skills"] = analysis["missing_required_skills"]
                                synced_fit["missing_preferred_skills"] = analysis["missing_preferred_skills"]
                                synced_fit["match_score"] = analysis["match_score"]
                                job.candidate_fit_summary = synced_fit
                                analysis["candidate_fit_summary"] = synced_fit

                        explanation = groq_service.generate_match_explanation(
                            analysis,
                            extracted,
                            minimized_profile,
                            {"title": job.title, "company": job.company, "location": job.location},
                        )
                        if job.description_source == "ai_inferred" and "ai-inferred" not in explanation.disclaimer.lower():
                            explanation.disclaimer = (
                                "Compatibility estimate and AI explanation are based on an AI-inferred role description "
                                "(not an official employer posting) and may not reflect actual employer criteria."
                            )
                        explanation_dict = explanation.model_dump()
                        req_gaps = analysis.get("missing_required_skills") or []
                        pref_gaps = analysis.get("missing_preferred_skills") or []
                        if req_gaps and any(p in explanation_dict["missing_skills_explanation"].lower() for p in ("no missing", "no skill gap", "0 gap", "no gaps")):
                            explanation_dict["missing_skills_explanation"] = (
                                f"Missing required skills ({len(req_gaps)}): {', '.join(req_gaps)}. "
                                + (f"Missing preferred skills ({len(pref_gaps)}): {', '.join(pref_gaps)}." if pref_gaps else "")
                            ).strip()
                        if not analysis.get("matching_skills") and "0 matched" not in explanation_dict["matching_skills_explanation"].lower():
                            explanation_dict["matching_skills_explanation"] = (
                                f"0 verified profile/resume skills matched the evaluated job requirements. "
                                f"{explanation_dict['matching_skills_explanation']}"
                            ).strip()

                        analysis["extracted_requirements"] = extracted_dict
                        analysis["ai_explanation"] = explanation_dict
                        analysis["ai_provider_status"] = "generated"
                        analysis["ai_provider"] = "groq"
                        analysis["ai_model"] = ai_cfg["model"]
                        analysis["ai_error"] = None
                        analysis["ai_cache_hit"] = False

                        job.extracted_requirements = extracted_dict
                        job.extracted_at = datetime.now(timezone.utc)
                        job.ai_provider = "groq"
                        job.ai_model = ai_cfg["model"]
                        job.ai_cache_key = _make_cache_key(analysis)
                        if not job.title and extracted.job_title:
                            job.title = extracted.job_title[:255]
                        if not job.company and extracted.company_name:
                            job.company = extracted.company_name[:255]
                    except groq_service.GroqServiceError as exc:
                        if exc.code == "rate_limit_local":
                            raise HTTPException(status_code=429, detail=exc.message)
                        analysis["ai_provider_status"] = "fallback"
                        analysis["ai_provider"] = "groq"
                        analysis["ai_model"] = ai_cfg["model"]
                        analysis["ai_error"] = exc.message
                        analysis["ai_explanation"] = None
                        analysis["extracted_requirements"] = job.extracted_requirements

                job.analysis = analysis
                job.analysis_status = "completed"
                job.analyzed_at = datetime.now(timezone.utc)
                db.commit()
                db.refresh(job)
                return job
            except Exception:
                db.rollback()
                raise

    job.analysis = analysis
    job.analysis_status = "completed"
    job.analyzed_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(job)
    return job


@router.delete("/{job_id}")
def delete_job(job_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    job = _get_owned_job(db, job_id, user.id)
    db.query(Application).filter(Application.job_id == job.id, Application.user_id == user.id).update(
        {Application.job_id: None}, synchronize_session=False
    )
    db.delete(job)
    db.commit()
    return {"detail": "Job deleted", "id": job_id}