# ApplyFlow AI

Full-stack job application workflow platform with a static HTML5/CSS3/Vanilla JavaScript frontend (Fresh Horizon design system) integrated with a FastAPI + SQLAlchemy + SQLite/PostgreSQL backend.

---

## Project Structure

```text
ApplyFlow-AI/
├── backend/
│   ├── alembic/
│   │   ├── env.py
│   │   └── versions/
│   │       ├── 20240101000000_initial.py
│   │       ├── 20240101000001_make_profile_user_nullable.py
│   │       ├── 20240101000002_add_job_analysis.py
│   │       └── 20240101000003_integration_enhancements.py
│   ├── models/
│   │   ├── application.py
│   │   ├── database.py
│   │   ├── document.py
│   │   ├── job.py
│   │   ├── profile.py
│   │   └── user.py
│   ├── routes/
│   │   ├── applications.py
│   │   ├── auth.py
│   │   ├── documents.py
│   │   ├── jobs.py
│   │   └── profile.py
│   ├── schemas/
│   │   ├── application.py
│   │   ├── auth.py
│   │   ├── document.py
│   │   ├── job.py
│   │   └── profile.py
│   ├── security/
│   │   ├── dependencies.py
│   │   ├── jwt.py
│   │   └── password.py
│   ├── tests/
│   │   └── test_api_integration.py
│   ├── app.py
│   ├── applyflow.db
│   ├── config.py
│   └── requirements.txt
├── docs/
│   ├── API_DOCUMENTATION.md
│   ├── IMPLEMENTATION_STATUS.md
│   └── INTEGRATION_AUDIT.md
├── frontend/
│   ├── index.html
│   ├── assets/
│   ├── css/
│   ├── js/
│   │   ├── api.js
│   │   ├── auth.js
│   │   ├── interactions.js
│   │   ├── main.js
│   │   ├── navigation.js
│   │   ├── state.js
│   │   ├── tabs.js
│   │   ├── utils.js
│   │   └── pages/
│   │       ├── ai-job-intelligence.js
│   │       ├── analytics.js
│   │       ├── application-review.js
│   │       ├── applications.js
│   │       ├── auth.js
│   │       ├── career-profile.js
│   │       ├── document-studio.js
│   │       ├── job-workspace.js
│   │       ├── onboarding.js
│   │       ├── overview.js
│   │       └── settings.js
│   └── pages/
│       └── (12 HTML pages)
└── README.md
```

---

## Startup Commands

### 1. Start the FastAPI Backend (Port 8000)

```powershell
cd backend
python -m uvicorn app:app --reload --port 8000
```

API docs available at `http://localhost:8000/docs` and health check at `http://localhost:8000/health`.

### 2. Start the Static HTML Frontend Server (Port 5173)

From the project root (recommended — prevents Windows port-reuse collisions and always serves `frontend/`):

```powershell
python serve_frontend.py
```

Or with Python's built-in module directly from the project root:

```powershell
python -m http.server 5173 --bind 127.0.0.1 --directory frontend
```

> **Windows Port Note:** On Windows, Python's built-in `http.server` allows socket reuse by default; if an older process is already bound to port `5173` from a different folder, requests can hit that older process and return HTTP `404`. `python serve_frontend.py` enforces exclusive port binding (`SO_EXCLUSIVEADDRUSE`) and will immediately alert you if port `5173` is already occupied. You can check active listeners with `Get-NetTCPConnection -LocalPort 5173 -State Listen`.

Open `http://127.0.0.1:5173/index.html` (or `http://127.0.0.1:5173/pages/login.html`).

> **API Base URL Configuration:** By default, `frontend/js/api.js` connects to `http://localhost:8000` (or `http://127.0.0.1:8000` when served from `127.0.0.1`). You can override it via `localStorage.setItem("applyflow_api_base", "http://localhost:8000")`.

---

## Running Tests

```powershell
python -m unittest discover -s backend/tests -v
```

---

## Database & Migrations

The development database is `backend/applyflow.db` (SQLite). A backup was preserved at `backend/applyflow.db.bak` before applying Alembic migration `20240101000003`.

To apply migrations:

```powershell
cd backend
alembic upgrade head
```

---

## Documentation

- [INTEGRATION_AUDIT.md](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/docs/INTEGRATION_AUDIT.md) — Initial audit and checklist
- [API_DOCUMENTATION.md](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/docs/API_DOCUMENTATION.md) — Backend endpoints, models, security, and duplicate prevention
- [IMPLEMENTATION_STATUS.md](file:///c:/Users/koppa/OneDrive/Documents/Projects/ApplyFlow-AI/docs/IMPLEMENTATION_STATUS.md) — Page-by-page integration status, test results, and remaining gaps
