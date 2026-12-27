"""ApplyFlow AI — Security-Hardened FastAPI application factory (Isolated Stage 2.6.1 Workspace)."""
from contextlib import asynccontextmanager
import threading
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException
from config import settings
from models.database import engine
from routes import auth, profile, documents, jobs, applications
from services import local_ai_pipeline_service


def validate_startup_configuration() -> dict:
    """Validate critical security configuration on startup; fail closed in production."""
    return settings.validate_security_config(strict=(settings.ENVIRONMENT == "production"))


@asynccontextmanager
async def lifespan(_app: FastAPI):
    validate_startup_configuration()
    # Non-blocking bounded pre-warm ONLY when LOCAL_AI_ENABLED=true and LOCAL_AI_WARMUP_ON_STARTUP=true.
    if settings.LOCAL_AI_ENABLED and settings.LOCAL_AI_WARMUP_ON_STARTUP:
        t = threading.Thread(
            target=local_ai_pipeline_service.warmup_local_ollama,
            name="ollama-startup-warmup",
            daemon=True,
        )
        t.start()
    yield


app = FastAPI(title="ApplyFlow AI", version="1.0.0", lifespan=lifespan)

allow_all = "*" in settings.ALLOWED_ORIGINS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"] if allow_all else settings.ALLOWED_ORIGINS,
    allow_credentials=not allow_all,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/auth", tags=["Authentication"])
app.include_router(profile.router, prefix="/profile", tags=["Career Profile"])
app.include_router(documents.router, prefix="/documents", tags=["Document Studio"])
app.include_router(jobs.router, prefix="/jobs", tags=["Job Workspace"])
app.include_router(applications.router, prefix="/applications", tags=["Applications & Automation"])


@app.get("/health")
def health():
    ai_cfg = settings.get_ai_config_status()
    sec_cfg = settings.validate_security_config(strict=False)
    return {
        "status": "ok",
        "service": "ApplyFlow AI",
        "ai_provider": ai_cfg["provider"],
        "ai_configured": ai_cfg["configured"],
        "ai_model_configured": ai_cfg["model_configured"],
        "ai_model": ai_cfg["model"],
        "ai_status": ai_cfg["status"],
        "security_config_valid": sec_cfg["config_valid"],
        "debug": sec_cfg["debug_enabled"],
        "rate_limiting_enabled": sec_cfg["rate_limiting_enabled"],
    }


@app.get("/health/ready")
def readiness():
    """Minimal safe readiness probe separating backend/DB availability from optional local AI readiness."""
    db_ok = True
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except SQLAlchemyError:
        db_ok = False

    ai_ready = local_ai_pipeline_service.get_ollama_readiness_status()
    payload = {
        "status": "ready" if db_ok else "not_ready",
        "database": "ok" if db_ok else "unavailable",
        "deterministic_scoring_available": db_ok,
        "local_ai_enabled": ai_ready["local_ai_enabled"],
        "local_ai_ready": ai_ready["local_ai_ready"],
        "local_ai_status": ai_ready["local_ai_status"],
    }
    return JSONResponse(status_code=200 if db_ok else 503, content=payload)


@app.exception_handler(StarletteHTTPException)
def http_exception_handler(request: Request, exc: StarletteHTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=exc.headers,
    )


@app.exception_handler(OperationalError)
def db_operational_error_handler(request: Request, exc: OperationalError):
    return JSONResponse(
        status_code=503,
        content={"detail": "Database connection failed. Ensure PostgreSQL is running and DATABASE_URL is properly configured."},
    )


@app.exception_handler(Exception)
def unhandled_exception_handler(request: Request, exc: Exception):
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
    )
