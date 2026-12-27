# ApplyFlow AI — Groq AI Provider Integration Audit

**Audit Date:** 2026-12-15  
**Scope:** Backend configuration, deterministic matching engine, schemas, models, and frontend AI Job Intelligence & Application Review flows prior to integrating Groq.

---

## 1. Existing Backend Audit

### Configuration & Health ([backend/config.py](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/config.py), [backend/app.py](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/app.py))
- `Settings` loads `.env` via `python-dotenv` (`load_dotenv()`).
- Currently defines unused placeholder attributes `GEMINI_API_KEY` and `OPENAI_API_KEY`, with no `AI_PROVIDER`, `GROQ_API_KEY`, `GROQ_MODEL`, or `GROQ_TIMEOUT_SECONDS`.
- `GET /health` in `app.py` checks `bool(settings.GEMINI_API_KEY or settings.OPENAI_API_KEY)` and returns `"ai_configured": False`. There is no configuration validation beyond non-empty check and no separate provider connectivity diagnostic.
- `backend/.env.example` contains database, JWT, app, and bcrypt variables only; no AI provider variables are documented.
- `backend/requirements.txt` contains `fastapi`, `uvicorn`, `sqlalchemy`, `alembic`, `python-jose`, `passlib`, `python-multipart`, `psycopg2-binary`, `python-dotenv`, `pydantic`, and `httpx` — no LLM SDK is currently installed.

### Deterministic Matching Engine ([backend/routes/jobs.py](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/routes/jobs.py#L240-L386))
- Implemented in `_compute_real_analysis(job: Job, profile: Optional[Profile], documents: List[Document])`:
  - **Skills Match (`skills_match`, weight 45%):** Case-insensitive boundary matching (`_contains_term`) of `profile.skills` against `job.title + " " + job.description` -> `matching_skills`; scans `COMMON_COMPETENCIES` present in the job description and absent from `profile.skills` -> `missing_skills`. Score = `round((len(matching) / (len(matching) + len(missing))) * 100)` (or `50` if profile has skills and no tracked keywords found, else `0`).
  - **Experience Match (`experience_match`, weight 30%):** Evaluates `profile.experiences` title/company/description overlap against job title tokens and `matching_skills` -> `relevant_experience`. Score = `0` (no experience), `min(100, 60 + 20 * len(relevant_experience))`, or `35` (non-overlapping experience).
  - **Education Alignment (`education_match`, weight 15%):** Checks degree keywords in job description against `profile.educations` -> `education_requirements` (`mentioned_in_job`, `summary`).
  - **Role Alignment (`role_alignment`, weight 10%):** Evaluates `profile.target_role`, `profile.headline`, `profile.target_locations`, and `profile.work_style` against `job.title` and `job.location`.
  - **Overall Score:** `match_score = round(skills_match * 0.45 + experience_match * 0.30 + education_match * 0.15 + role_alignment * 0.10)`.
  - **Resume Recommendation:** Ranks user's uploaded `Document` rows (`category == "resume"`) by title token hits and `is_default` flag.
- Persists `job.analysis` (JSON), `job.analysis_status = "completed"`, and `job.analyzed_at` via `POST /jobs/{job_id}/analyze`.

### Database Models & Schemas ([backend/models/job.py](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/models/job.py), [backend/models/application.py](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/models/application.py))
- `Job` stores `analysis (JSON)`, `analysis_status`, `analyzed_at`, `extraction_status`, `url_status`, `description`. It does not yet store `ai_provider`, `ai_model`, `ai_cache_key`, `extracted_requirements`, or `extracted_at`.
- `Application` stores `answers (JSON)`, `consent_confirmed`, `approved_at`, `selected_resume_id`, `status`, and `ApplicationEvent` history. No AI answer generation endpoint exists yet.

---

## 2. Existing Frontend Audit

### AI Job Intelligence ([frontend/pages/ai-job-intelligence.html](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/pages/ai-job-intelligence.html), [frontend/js/pages/ai-job-intelligence.js](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/js/pages/ai-job-intelligence.js))
- Calls `GET /jobs/` and `POST /jobs/{job_id}/analyze` via `window.ApplyFlow.api`.
- Renders compatibility ring, 4 breakdown bars, match explanation card, matching vs missing skills, recommended resume card, and experience/education check.
- Currently displays a single `explanation` string and shows an info banner when `a.ai_service_configured` is false. Needs clear separation between **Deterministic Compatibility Estimate**, **Extracted Job Requirements (Required vs Preferred)**, and **Groq AI Explanation** + fallback/error state.

### Application Review ([frontend/pages/application-review.html](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/pages/application-review.html), [frontend/js/pages/application-review.js](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/js/pages/application-review.js))
- Loads `profile`, `documents?category=resume`, `jobs`, and `applications`.
- Section 4 has `#review-answer` textarea and `#review-prefill-btn` ("Draft from profile"), which currently constructs a local template string without calling an AI endpoint.
- Approval remains strictly gated behind unchecked-by-default `#consent` and `POST /applications/{id}/approve`.

---

## 3. Target Groq Architecture Plan

1. **Configuration:** Add `AI_PROVIDER=groq`, `GROQ_API_KEY`, `GROQ_MODEL`, `GROQ_BASE_URL=https://api.groq.com/openai/v1`, and `GROQ_TIMEOUT_SECONDS=30` to `backend/config.py` and `backend/.env.example`. Ensure `.gitignore` ignores `.env`.
2. **Modular Service:** Create `backend/services/groq_service.py` using the official `groq` Python SDK, strict Pydantic output schemas (`backend/schemas/ai.py`), prompt-injection isolation, minimized candidate payloads, single controlled retry on invalid JSON, and deterministic fallback on all failure modes.
3. **Database Caching:** Safe Alembic migration `20240101000004` adding `ai_provider`, `ai_model`, `ai_cache_key`, `extracted_requirements`, `extracted_at`, `updated_at` on `jobs` and `ai_answer_cache_key` / provider metadata on `applications` without touching existing rows.
4. **Endpoints:**
   - Enhanced `/health` (safe config status without secrets or costly LLM calls) + authenticated `GET /jobs/ai/status` (connectivity + model check via `client.models.retrieve`).
   - Enhanced `POST /jobs/{job_id}/analyze` preserving deterministic matching 100% and layering Groq requirement extraction & match explanation with caching + fallback.
   - New `POST /applications/generate-answer` generating verified draft answers with missing-information warnings.
5. **Frontend:** Update `ai-job-intelligence.html`/`.js` and `application-review.html`/`.js` using existing Fresh Horizon tokens and components.
