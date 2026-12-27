# ApplyFlow AI - Backend API

Job application automation platform backend built with FastAPI.

## Tech Stack
- Python 3.12
- FastAPI
- PostgreSQL + SQLAlchemy 2.x
- Pydantic v2
- JWT Authentication
- bcrypt password hashing

## Quick Start (Local)

```bash
cd backend
python -m venv venv
source venv/bin/activate  # Windows: venv\Scripts\activate
pip install -r requirements.txt

# Set environment variables (copy .env.example)
cp .env.example .env
# Edit .env with your settings

# Run migrations
alembic upgrade head

# Start server
uvicorn app:app --reload --port 8000
```

API available at http://localhost:8000

## Docker

```bash
docker-compose up --build
```

## API Endpoints

| Prefix | Routes | Description |
|--------|--------|-------------|
| `/auth` | POST /register, POST /login, GET /me | Authentication |
| `/profile` | GET, POST, PATCH | Career profile management |
| `/documents` | GET, POST | Document upload/storage |
| `/jobs` | GET, POST | Job posting management |
| `/applications` | GET, POST, GET /queue | Application tracking & automation |
| `/health` | GET | Health check |

## Alembic Migrations

```bash
alembic revision --autogenerate -m "migration name"
alembic upgrade head
```

🤖 Generated with [Claude Code](https://claude.com/claude-code)