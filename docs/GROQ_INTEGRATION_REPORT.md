# ApplyFlow AI — Groq AI Integration Report

**Date:** 2026-12-15  
**Scope:** Real LLM intelligence layer powered by Groq (`groq==1.7.0`) layered cleanly atop ApplyFlow AI's preserved deterministic job-candidate matching engine.

---

## 1. Groq Integration Architecture

ApplyFlow AI preserves a clean separation between **deterministic compatibility scoring** and **additive LLM intelligence**:

```text
User Request (Frontend HTML/JS -> FastAPI)
   │
   ├─► GET /health
   │      └─ Reads backend configuration only (no external LLM calls, no secrets)
   │
   ├─► GET /jobs/ai/status (Authenticated)
   │      └─ Runs safe Groq connectivity check via client.models.retrieve(GROQ_MODEL)
   │
   ├─► POST /jobs/{job_id}/analyze (Authenticated, owner-scoped)
   │      ├─ 1. Runs _compute_real_analysis() -> deterministic match_score & skill gaps
   │      ├─ 2. Computes deterministic cache key (job description + profile + prompt version + model)
   │      ├─ 3. Extracts & validates JobAnalysisResult via groq_service (or uses DB cache)
   │      ├─ 4. Generates & validates MatchExplanationResult from minimized profile + deterministic results
   │      └─ 5. On any provider error -> returns deterministic scores with ai_provider_status="fallback"
   │
   └─► POST /applications/generate-answer (Authenticated, owner-scoped)
          ├─ 1. Enforces per-user rate limit & verifies job/application ownership
          ├─ 2. Sanitizes untrusted inputs & builds PII-minimized verified profile context
          └─ 3. Calls groq_service.generate_application_answer() -> ApplicationAnswerResult draft
```

All Groq requests pass exclusively through the FastAPI backend ([`backend/services/groq_service.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/services/groq_service.py)). No API keys or provider credentials appear in frontend code or API responses.

---

## 2. Required Environment Variables

Configured via backend environment / [`backend/.env.example`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/.env.example):

```env
AI_PROVIDER=groq
GROQ_API_KEY=
GROQ_MODEL=openai/gpt-oss-120b
GROQ_TIMEOUT_SECONDS=30
```

- `GROQ_BASE_URL` defaults to `https://api.groq.com/openai/v1` in [`backend/config.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/config.py).
- `.env` and `backend/.env` are excluded from git in [`.gitignore`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/.gitignore).

---

## 3. Model Configuration

- Configured dynamically through `GROQ_MODEL` (default example in `.env.example`: `openai/gpt-oss-120b`).
- Verified against Groq's documented models (`https://console.groq.com/docs/models`): `openai/gpt-oss-120b` is an active Groq production model supporting 131,072 context tokens, up to 65,536 completion tokens, and structured JSON output via `response_format={"type": "json_object"}`.
- `groq_service.py` uses `max_completion_tokens` (2048 for extraction/explanations, 1500 for draft answers) so internal reasoning tokens from `openai/gpt-oss-120b` do not prematurely exhaust completion budget before JSON output is emitted, and falls back cleanly if an empty or truncated completion occurs.
- If `AI_PROVIDER=groq` and `GROQ_API_KEY` is present while `GROQ_MODEL` is empty/unset, configuration validation reports `ai_configured: false`, `ai_model_configured: false`, and `ai_status: "invalid_config"` rather than silently substituting an unconfigured model.

---

## 4. How to Configure `GROQ_API_KEY` Locally & Start the App

1. Copy the template to `backend/.env` (never commit `.env`):
   ```powershell
   Copy-Item backend\.env.example backend\.env
   ```
2. Set your key inside `backend/.env`:
   ```env
   AI_PROVIDER=groq
   GROQ_API_KEY=gsk_your_actual_groq_key_here
   GROQ_MODEL=openai/gpt-oss-120b
   GROQ_TIMEOUT_SECONDS=30
   ```
3. Install dependencies and verify migrations (already applied on `backend/applyflow.db` at revision `20240101000004`):
   ```powershell
   pip install -r backend\requirements.txt
   Set-Location backend
   python -m alembic upgrade head
   ```
4. Start the FastAPI backend (`http://127.0.0.1:8000`) and static HTML frontend (`http://127.0.0.1:5173`):
   ```powershell
   # Terminal 1 (Backend)
   Set-Location backend
   python -m uvicorn app:app --host 127.0.0.1 --port 8000

   # Terminal 2 (Frontend)
   python -m http.server 5173 --bind 127.0.0.1 --directory frontend
   ```

---

## 5. Implemented AI Features

1. **Strict Schema Validation ([`backend/schemas/ai.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/schemas/ai.py)):**
   - Pydantic v2 models (`extra="forbid"`): `JobAnalysisResult`, `SkillExtractionResult`, `MatchExplanationResult`, `ApplicationAnswerResult`, and `GenerateAnswerRequest`.
2. **Modular Groq SDK Service ([`backend/services/groq_service.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/services/groq_service.py)):**
   - `test_connectivity()` via `client.models.retrieve(...)`.
   - `analyze_job_description()`, `extract_job_requirements()`, `generate_match_explanation()`, `explain_missing_skills()`, `explain_resume_recommendation()`, and `generate_application_answer()`.
   - Prompt-injection delimiter neutralization (`sanitize_untrusted_text`), minimized non-PII profile projection (`build_minimized_profile` excludes passwords, tokens, email, phone, and street address), input clamping, per-user rate limiting, and at most **one** repair retry on invalid JSON.
3. **Health & Diagnostic Endpoints:**
   - Updated `GET /health` ([`backend/app.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/app.py)) returning safe status fields without running LLM calls or exposing secrets.
   - Added `GET /jobs/ai/status` ([`backend/routes/jobs.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/routes/jobs.py)) for live provider & model availability checks.
4. **Job Description Intelligence & Match Explanation ([`backend/routes/jobs.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/routes/jobs.py)):**
   - Extracts required vs. preferred skills, technical tools, experience/education requirements, and responsibilities without inventing fields absent from the job description.
   - Supports manual correction of `extracted_requirements` via `PATCH /jobs/{job_id}`.
5. **Grounded Application Answer Drafting ([`backend/routes/applications.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/routes/applications.py)):**
   - `POST /applications/generate-answer` drafts tailored answers grounded only in verified profile fields, identifies `missing_information`, marks content as an assistive draft, never fabricates experience, and never auto-submits.
6. **Frontend Integration:**
   - [`frontend/pages/ai-job-intelligence.html`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/pages/ai-job-intelligence.html) & [`frontend/js/pages/ai-job-intelligence.js`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/js/pages/ai-job-intelligence.js): cleanly separates `DETERMINISTIC COMPATIBILITY ESTIMATE` from `Groq AI Explanation`, shows extracted required vs. preferred skills, and renders clear `Groq AI`, `Deterministic fallback`, and `Deterministic only` badges/states.
   - [`frontend/pages/application-review.html`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/pages/application-review.html) & [`frontend/js/pages/application-review.js`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/js/pages/application-review.js): connects `Generate AI answer` / `Regenerate AI answer`, displays `AI-assisted draft` or `AI unavailable`, renders missing-profile warnings, and persists user edits via `Save draft`.

---

## 6. Deterministic Matching Preservation

- `_compute_real_analysis()` in [`backend/routes/jobs.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/routes/jobs.py) computes `match_score`, `skills_match`, `experience_match`, `education_match`, `role_alignment`, `matching_skills`, `missing_skills`, and `recommended_resume` **before** any call to Groq.
- Groq outputs (`JobAnalysisResult`, `MatchExplanationResult`) cannot modify scores or skill arrays; scores returned when Groq is configured (`generated`), rate-limited/timed-out (`fallback`), or unconfigured (`unavailable`) remain mathematically identical for identical profile/job inputs.

---

## 7. Fallback & Failure Behavior

Handled gracefully without failing pages or losing deterministic results:

- **Unconfigured (`GROQ_API_KEY` empty):** Returns `ai_provider_status: "unavailable"`; Job Intelligence shows deterministic scores and informational notice; Application Review keeps manual writing and deterministic `Draft from profile`.
- **Invalid config (`GROQ_MODEL` empty or unsupported `AI_PROVIDER`):** `/health` reports `ai_configured: false` / `ai_status: "invalid_config"`.
- **Auth failure, timeout, rate limit, network error, unavailable model, or malformed JSON after 1 retry:** Caught cleanly; Job Intelligence persists deterministic scores with `ai_provider_status: "fallback"` and non-blocking banner; Application Review returns `ai_provider_status: "unavailable"` with clear fallback guidance.

---

## 8. Database Changes

- Applied safe additive Alembic migration [`20240101000004_groq_ai_caching.py`](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/alembic/versions/20240101000004_groq_ai_caching.py) without deleting or resetting `backend/applyflow.db`:
  - `jobs`: added `extracted_requirements` (JSON), `ai_provider`, `ai_model`, `ai_cache_key`, `extracted_at`, `updated_at`.
  - `applications`: added `ai_answer_cache_key`, `ai_provider`, `ai_model`.
- Cache keys hash job description, minimized profile version, prompt version, and configured `GROQ_MODEL` so profile edits, job description updates, or model changes automatically invalidate cached AI results.
- Verified existing records intact after migration and test runs (`users: 13`, `profiles: 2`, `alembic_version: 20240101000004`).

---

## 9. Tests Executed and Actual Results

1. **JavaScript Syntax Checks (`node --check`):**
   - `frontend/js/pages/ai-job-intelligence.js`: Passed (exit code `0`)
   - `frontend/js/pages/application-review.js`: Passed (exit code `0`)
2. **Backend Unit & Integration Tests (`python -m unittest discover -s tests -v` in `backend/`):**
   - Executed 10 tests (`5` in `test_api_integration.py` + `5` in `test_groq_integration.py` with mocked `Groq` client): **10/10 passed in 8.865s (`OK`)**.
3. **Full Browser E2E Regression Suite (`e2e_playwright_validate.py` via Chromium/Chrome):**
   - Executed all **13 core workflows** across desktop (`1440x900`) and mobile (`390x844`) viewports: **13/13 passed**, `Page errors: 0`, `Unexpected HTTP errors: 0`, `Viewport overflows (>4px): []`. *(Note: offline sandbox blocks external Google Fonts CDN DNS lookups, accounting for external request failures logged in non-local requests.)*
4. **Groq UI States Playwright E2E Suite (`test_groq_ui_e2e.py` against isolated backend + temp SQLite DB with mocked Groq API responses on `/jobs/*/analyze` and `/applications/generate-answer`):**
   - `ai_intel_unconfigured`: Passed (`badge: "Deterministic only"`, `score: "63%"`)
   - `ai_intel_groq_generated`: Passed (`badge: "Groq AI"`, `score_preserved: "63%"`, verified structured explanation + extracted required/preferred skills)
   - `ai_intel_fallback`: Passed (`badge: "Deterministic fallback"`, `score_preserved: "63%"`)
   - `review_ai_unavailable`: Passed (`badge: "AI unavailable"`)
   - `review_ai_generate_edit_persist`: Passed (`badge: "AI-assisted draft"`, `persisted_after_reload: true`, missing profile details warning displayed, edited text persisted across page reload)
   - `page_errors: []`, `failed_local_requests: []`, `console_errors: []`.

---

## 10. Remaining Limitations

- **Live External Groq API Call Verification:** Because no real `GROQ_API_KEY` is configured in the environment during verification, live network inference against `https://api.groq.com/openai/v1` was not executed with real credentials; all LLM responses in automated backend and Playwright UI tests were exercised via deterministic mocks while real unconfigured fallback behavior ran against the live FastAPI backend. Once you set `GROQ_API_KEY` in `backend/.env` and restart uvicorn, `/health` will report `ai_configured: true` and `GET /jobs/ai/status` will validate live `openai/gpt-oss-120b` model connectivity.
- **`openai/gpt-oss-120b` Reasoning Token Budget & Latency:** `openai/gpt-oss-120b` is a reasoning model whose internal chain-of-thought tokens count toward `max_completion_tokens` and rate/TPM quotas (`131,072` context window / `65,536` max completion tokens). Very complex job descriptions may have slightly higher latency than non-reasoning models; `groq_service.py` sets generous `max_completion_tokens` caps (`2048` / `1500`) and detects truncated empty outputs so deterministic fallback triggers cleanly if a response hits the completion ceiling.
- **In-Memory Rate Limiter Scope:** Per-user AI endpoint rate limiting in `groq_service.py` is process-local (in-memory sliding window), which resets on server restart and does not coordinate across multi-worker deployments without a shared store such as Redis.
