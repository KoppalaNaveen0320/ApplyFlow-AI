# ApplyFlow AI — Browser-Based End-to-End Validation Report

**Date:** 2026-12-15  
**Browser Tool:** Playwright (Chromium / Chrome channel, headless)  
**Servers Tested:**
- FastAPI Backend: `uvicorn app:app --host 127.0.0.1 --port 8000`
- Static HTML Frontend: `ThreadingHTTPServer` serving `frontend/` at `http://127.0.0.1:5173`

**Database Safety:** Validation used two isolated temporary accounts (`e2e_user_a_<ts>@example.com` and `e2e_user_b_<ts>@example.com`), both deleted via `DELETE /auth/me` during cleanup. Existing database records in [applyflow.db](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/applyflow.db) remained untouched (`users: 13`, `profiles: 1`, `documents: 0`, `jobs: 0`, `applications: 0`).

---

## 1. Workflow Execution Summary (Final Re-run After Fixes)

| # | Workflow Tested | Status | Verified Behavior |
|---|---|---|---|
| 1 | Registration (valid & validation) | **PASS** | Password mismatch shows inline alert; valid registration creates user, stores JWT, redirects to `pages/onboarding.html`. |
| 2 | Duplicate registration rejection | **PASS** | Submitting normalized duplicate email returns `409 Conflict` and displays `"Email already registered"` in `#register-alert`. |
| 3 | Logout & Login (invalid + valid) | **PASS** | Logout clears token and redirects to `pages/login.html`; wrong password shows `401` error; valid credentials redirect to `pages/onboarding.html`. |
| 4 | Onboarding persistence & completion | **PASS** | Saved headline/summary, personal goals, education, skills (`Python, FastAPI, SQL`), experience, and uploaded `e2e_resume.pdf`; confirmed target role & address persisted after reload; completed onboarding -> `pages/overview.html`. |
| 5 | Career Profile CRUD + refresh | **PASS** | Added project, reloaded to confirm DB persistence, edited project, added language (`Spanish`), deleted project, reloaded to confirm removal. |
| 6 | Document Studio (upload, preview, download, rename, delete) | **PASS** | Verified PDF inline preview modal (`iframe`), real browser download (`e2e_resume.pdf`), uploaded `.txt` cover letter, renamed (`renamed_cover.txt`), and deleted. |
| 7 | Job Workspace (manual, duplicate, extraction failure) | **PASS** | Created manual job (`Backend Engineer`), submitted unreachable URL + normalized duplicate (`?utm_source=linkedin`) verifying `1 saved · 1 duplicate` & `Needs description` state, entered manual description fallback, deleted temporary job, verified persistence on reload. |
| 8 | AI Job Intelligence (actual profile & job data) | **PASS** | Computed real compatibility (`76%`) matching `Python`, `FastAPI`, `SQL`, identifying `docker` & `kubernetes` gaps, recommending `e2e_resume.pdf`, displaying deterministic/unconfigured-LLM notice, and returning identical score on `Reanalyze job`. |
| 9 | Application Review & explicit approval | **PASS** | Verified `#consent` is unchecked by default, blocked unapproved queue attempt, drafted answer from profile, saved draft & confirmed persistence on reload, checked consent and approved -> `pages/applications.html?tab=active-queue`. |
| 10 | Applications status changes & event history | **PASS** | Paused queued app -> `Requires action` (`kpi-action: 1`), resumed to queue (`kpi-action: 0`), verified submission via confirmation modal -> `Submitted` tab (`kpi-submitted: 1`), inspected event timeline (`approved`, `status_submitted`). |
| 11 | Overview & Analytics real DB metrics | **PASS** | Verified `index.html`, `pages/overview.html`, and `pages/analytics.html` display `1` submitted application, `100%` submission success rate, and real activity row (`Acme Labs`). |
| 12 | User data isolation | **PASS** | User B registered independently and saw `0` applications, `0` jobs, and `0` resumes across `applications.html`, `job-workspace.html`, and `document-studio.html`; User B deleted cleanly. |
| 13 | Settings updates, export & account deletion | **PASS** | Updated full name & timezone (persisted on reload + topbar avatar updated to `UC`), saved notification preferences, changed password, downloaded `applyflow-export.json`, deleted account with password + `DELETE`, and verified deleted account login returns `401`. |

**Total:** 13 / 13 workflows passed.

---

## 2. Desktop (1440×900) & Mobile (390×844) Coverage

All 12 HTML pages + `index.html` (26 viewport checks total) rendered with CSS applied and **0 horizontal overflow** (`overflow_px: 0` across all 26 checks after fixes):

- `index.html`, `pages/overview.html`, `pages/career-profile.html`, `pages/document-studio.html`, `pages/job-workspace.html`, `pages/ai-job-intelligence.html`, `pages/application-review.html`, `pages/applications.html`, `pages/analytics.html`, `pages/settings.html`, `pages/onboarding.html`, `pages/login.html`, `pages/registration.html`.

---

## 3. Console Errors & Network/API Checks

- **Uncaught JS Page Errors:** `0`
- **Unexpected HTTP Errors (4xx/5xx):** `0` (in final run; initial run exposed one `409` bug listed below, now fixed)
- **Expected Negative-Test HTTP Responses:**
  - `POST /auth/register/` -> `409` during duplicate registration test
  - `POST /auth/login/` -> `401` during invalid password & post-deletion login tests
- **Offline Sandbox Network Failures (`net::ERR_NAME_NOT_RESOLVED`):**
  - `https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap` (59 requests across page loads) failed because the validation sandbox blocks outbound internet access; system fallback fonts rendered without affecting layout or functionality.
- **Local Assets:** All local CSS, JS, SVG icons, and `favicon.png` requests returned `200 OK`.

---

## 4. Bugs Found & Fixed During Browser Validation

1. **Blocked `Verify submitted` Transition from `queued` State (Workflows 10 & 11 Failed on Initial Run)**
   - **Root Cause:** [applications.py](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/routes/applications.py) `ALLOWED_TRANSITIONS["queued"]` omitted `"submitted"`, while the `Active queue` detail panel in [applications.js](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/js/pages/applications.js) exposed `"Verify submitted"` for `queued` items, causing `POST /applications/{id}/transition` to return `409 Conflict`.
   - **Fix:** Added `"submitted"` to `ALLOWED_TRANSITIONS["queued"]` (still requiring `submission_verified=True`) in [applications.py](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/backend/routes/applications.py), and added a `"Mark processing"` action button for `queued` items in [applications.js](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/js/pages/applications.js).
   - **Verification:** Re-ran both backend `unittest` suite (5/5 passed) and Playwright E2E suite (Workflows 10 & 11 passed).

2. **Mobile Horizontal Overflow on `career-profile.html` (68px) & `ai-job-intelligence.html` (9px)**
   - **Root Cause:**
     - In [career-profile.js](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/js/pages/career-profile.js), `.card-heading > div:first-child` placed `<h2>` and `<p>` as direct flex siblings without an inner `<div>`, and section 08's two action buttons did not wrap on narrow screens.
     - In [responsive.css](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/css/responsive.css), `@media (max-width: 640px)` did not wrap `.page-header__actions` or `.card-heading`, causing the job selector + buttons on `ai-job-intelligence.html` to overflow horizontally by 9px.
     - Failure screenshots captured during initial run: `overflow_mobile_career-profile.png`, `overflow_mobile_ai-job-intelligence.png` (and `fail_applications.png`, `fail_overview_analytics.png` from Bug #1) in the conversation scratch screenshots folder.
   - **Fix:** Wrapped headings/subtitles inside inner `<div>` in [career-profile.js](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/js/pages/career-profile.js) and [ai-job-intelligence.html](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/pages/ai-job-intelligence.html), and added `flex-wrap: wrap` + `max-width: 100%` rules in [responsive.css](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/css/responsive.css).
   - **Verification:** Re-ran Playwright across all 13 pages at 1440×900 and 390×844 — `0` overflows across all 26 checks.

---

## 5. Remaining Issues / External Dependencies

- **Google Fonts CDN in Offline Environments:** [typography.css](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/frontend/css/typography.css) imports `Inter` from `fonts.googleapis.com`, which logs `ERR_NAME_NOT_RESOLVED` when running completely offline. Functional behavior and layout are unaffected via system font fallbacks; bundling local `.woff2` files into `frontend/assets/fonts/` can eliminate offline console noise if desired.
- **External Generative AI & ATS Portal Automation:** External LLM keys (`GEMINI_API_KEY` / `OPENAI_API_KEY`) and automated external browser submission workers remain unconfigured/out of scope and are surfaced accurately in the UI.
