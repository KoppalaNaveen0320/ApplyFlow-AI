# ApplyFlow AI — API Documentation

**Base URL:** `http://localhost:8000`  
**Authentication:** Bearer JWT (`Authorization: Bearer <token>`)

---

## 0. Health & Service Status

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | Public | Returns `{status, database, ai_provider, ai_configured, ai_model_configured, ai_model, ai_status}`. Never runs costly LLM calls and never exposes `GROQ_API_KEY`. Default model configuration uses `GROQ_MODEL=openai/gpt-oss-120b` via `backend/.env`. |

---

## 1. Authentication & Account Settings (`/auth`)

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `POST` | `/auth/register/` | Public | Register a new user. Normalizes email (`strip().lower()`), validates password (>= 8 chars), returns `409` on duplicate email, hashes password with bcrypt. |
| `POST` | `/auth/login/` | Public | Authenticate with email/password, returns JWT `access_token` and `user`. |
| `GET` | `/auth/me/` | Bearer | Retrieve current authenticated user and preferences. |
| `PATCH` | `/auth/me/` | Bearer | Update `full_name`, `email` (unique check -> `409`), `timezone`, `preferred_language`, `notification_preferences`. |
| `POST` | `/auth/change-password` | Bearer | Verify `current_password` and update password hash. |
| `POST` | `/auth/logout` | Bearer | Stateless logout acknowledgment. |
| `DELETE` | `/auth/me` | Bearer | Permanently delete account after verifying `password` and `confirmation == "DELETE"`. |

---

## 2. Career Profile (`/profile`)

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/profile/` | Bearer | Retrieve user's profile with all nested sections and computed `completeness` (0–100). |
| `POST` | `/profile/` | Bearer | Create profile (`409` if already exists; enforced by `UNIQUE(user_id)`). |
| `PATCH` | `/profile/` | Bearer | Update scalar profile fields (`headline`, `summary`, `phone`, `address`, `target_role`, `work_style`, `target_locations`, `experience_level`, `work_authorization`, `notice_period`, `onboarding_completed`) or replace nested collections cleanly. |
| `POST` / `PATCH` / `DELETE` | `/profile/educations/` & `/{edu_id}` | Bearer | Add, edit, or delete education entries owned by the user. |
| `POST` / `PATCH` / `DELETE` | `/profile/experiences/` & `/{exp_id}` | Bearer | Add, edit, or delete work experience entries. |
| `POST` / `PATCH` / `DELETE` | `/profile/skills/` & `/{skill_id}` | Bearer | Add (duplicate name -> `409`), edit, or delete skills. |
| `POST` / `PATCH` / `DELETE` | `/profile/projects/` & `/{project_id}` | Bearer | Add, edit, or delete projects. |
| `POST` / `PATCH` / `DELETE` | `/profile/certifications/` & `/{cert_id}` | Bearer | Add, edit, or delete certifications. |
| `POST` / `PATCH` / `DELETE` | `/profile/languages/` & `/{lang_id}` | Bearer | Add, edit, or delete languages. |
| `POST` / `PATCH` / `DELETE` | `/profile/links/` & `/{link_id}` | Bearer | Add, edit, or delete social links. |

---

## 3. Document Studio (`/documents`)

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/documents/` | Bearer | List user's documents (optional `?category=resume|cover_letter|certificate|supporting`). |
| `POST` | `/documents/upload` | Bearer | Multipart file upload (`file`, `category`, `is_default`, optional `Idempotency-Key` header). Validates extension (`.pdf`, `.docx`, `.doc`, `.txt`, `.png`, `.jpg`, `.jpeg`), MIME type, non-empty size, and <= 10 MB limit. |
| `GET` | `/documents/{doc_id}` | Bearer | Get single document metadata. |
| `GET` | `/documents/{doc_id}/download` | Bearer | Download file (`Content-Disposition: attachment`). |
| `GET` | `/documents/{doc_id}/preview` | Bearer | Inline preview for PDF, TXT, PNG, JPG (`415` for DOCX/DOC). |
| `PATCH` | `/documents/{doc_id}` | Bearer | Rename `original_name`, change `category`, or update `is_default`. |
| `POST` | `/documents/{doc_id}/default` | Bearer | Atomically set document as default within its category. |
| `DELETE` | `/documents/{doc_id}` | Bearer | Delete DB record and stored file from disk. |

---

## 4. Job Workspace & Intelligence (`/jobs`)

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/jobs/ai/status` | Bearer | Performs safe live provider diagnostic (`models.retrieve`) and returns `{ai_provider, ai_configured, ai_model_configured, ai_model, provider_reachable, model_available, ai_operational, ai_status, detail}`. Never exposes `GROQ_API_KEY`. |
| `GET` | `/jobs/` | Bearer | List user's saved jobs with optional `?search=`, `?source=`, `?extraction_status=`, `?analysis_status=`. |
| `POST` | `/jobs/` | Bearer | Add single job URL or manual entry. Normalizes URL, rejects duplicates (`409`), and safely extracts accessible public metadata (stops cleanly on auth/CAPTCHA walls). |
| `POST` | `/jobs/batch` | Bearer | Submit up to 25 job URLs, returning `{created, duplicates, invalid}`. |
| `GET` | `/jobs/{job_id}` | Bearer | Get single job details. |
| `PATCH` | `/jobs/{job_id}` | Bearer | Edit job fields, manually enter/update `description`, or manually correct `extracted_requirements`. |
| `POST` | `/jobs/{job_id}/extract` | Bearer | Re-attempt safe public metadata extraction. |
| `POST` | `/jobs/{job_id}/analyze` | Bearer | Computes deterministic compatibility analysis first (`match_score`, `skills_match`, `experience_match`, `education_match`, `role_alignment`, `matching_skills`, `missing_skills`, `recommended_resume`). When Groq is configured, layers validated structured `extracted_requirements` and `ai_explanation` with deterministic `ai_cache_key` caching (`24h`/hash-invalidated) and falls back cleanly on any provider error without modifying deterministic scores. Requires `description` (`422` if missing). |
| `DELETE` | `/jobs/{job_id}` | Bearer | Delete job (preserves unlinked application history). |

---

## 5. Applications, Review, Overview & Analytics (`/applications`)

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/applications/` | Bearer | List applications with `?status=`, `?search=`, `?company=`, `?sort=`. |
| `GET` | `/applications/queue` | Bearer | List `queued`, `processing`, `requires_action` records. |
| `GET` | `/applications/overview` | Bearer | Dashboard KPIs, profile completeness, recent activity, and 7-day momentum from real DB records. |
| `GET` | `/applications/analytics` | Bearer | Aggregated analytics (`?days=7|30|90|0`): status counts, trends, success/interview rates, job source distribution. |
| `POST` | `/applications/` | Bearer | Create application draft (`409` on duplicate `(user_id, job_id)` unless `allow_new_attempt=true` after `failed`/`rejected`). |
| `GET` | `/applications/{app_id}` | Bearer | Get application details and `events` timeline. |
| `PATCH` | `/applications/{app_id}` | Bearer | Save draft fields (`selected_resume_id`, `answers`, etc.). |
| `POST` | `/applications/generate-answer` | Bearer | Generate an AI-assisted draft answer grounded strictly in the authenticated user's verified Career Profile and saved job description. Supports optional `application_id`, `question`, `regenerate`, rate limiting, deterministic cache keys, and missing-information warnings; never invents history or auto-submits. Returns `{ai_provider, ai_model, ai_provider_status, ai_cache_hit, draft_answer, used_facts, missing_information, detail}`. |
| `POST` | `/applications/{app_id}/approve` | Bearer | Explicit approval (`consent_confirmed: true` + valid `selected_resume_id` required). Transitions `draft`/`requires_action` -> `queued` and records `approved` event. |
| `POST` | `/applications/{app_id}/transition` | Bearer | Validated state-machine transition. Marking `submitted` requires `submission_verified: true`. Supports `idempotency_key` on events. |
| `GET` | `/applications/{app_id}/events` | Bearer | List execution events for an application. |
| `DELETE` | `/applications/{app_id}` | Bearer | Delete non-submitted application. |

---

## 6. Database Models & Duplicate Prevention

- **Users (`users`):** Unique index on normalized `email`.
- **Profiles (`profiles` + 7 child tables):** Unique index `ix_profiles_user_id_unique` on `user_id`; child items edited in place via ID; duplicate skill names blocked (`409`).
- **Documents (`documents`):** `idempotency_key` prevents duplicate records from repeated upload clicks while allowing intentional separate versions.
- **Jobs (`jobs`):** Partial unique index `ix_jobs_user_normalized_url` on `(user_id, normalized_url)` prevents duplicate URLs per user. Stores `extracted_requirements` (JSON), `ai_provider`, `ai_model`, `ai_cache_key`, `extracted_at`, and `updated_at`.
- **Applications (`applications`):** Partial unique index `ix_applications_user_job_attempt` on `(user_id, job_id, attempt_number)` prevents accidental duplicate applications for the same job. Stores `ai_answer_cache_key`, `ai_provider`, `ai_model`.
- **Application Events (`application_events`):** Partial unique index `ix_app_events_app_idempotency` on `(application_id, idempotency_key)` prevents duplicate retry events.
