"""Security-hardened configuration for Stage 2.6.1+ isolated workspace."""
import os
from typing import Any, Dict, List
from urllib.parse import urlparse
from dotenv import load_dotenv

load_dotenv()

_INSECURE_SECRET_PLACEHOLDERS = {
    "",
    "dev-secret-change-me",
    "dev-secret-change-in-production",
    "change-me",
    "changeme",
    "secret",
    "applyflow-onboarding-secret-key",
    "your-jwt-secret",
    "your-super-secret-jwt-key-change-this",
    "replace_with_min_32_char_random_secret",
    "replace-with-min-32-char-random-secret",
}

_INSECURE_SECRET_PREFIXES = (
    "replace_with_",
    "replace-with-",
    "your-super-secret-",
    "your-jwt-secret",
    "changeme",
    "change-me",
)

_LOCALHOST_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def is_insecure_secret(value: str) -> bool:
    """Return True if a secret value is empty, a known placeholder, or uses a placeholder prefix."""
    cleaned = (value or "").strip().lower()
    if not cleaned or cleaned in _INSECURE_SECRET_PLACEHOLDERS:
        return True
    return any(cleaned.startswith(prefix) for prefix in _INSECURE_SECRET_PREFIXES)


class Settings:
    # Database
    @property
    def DATABASE_URL(self) -> str:
        return os.getenv("DATABASE_URL", "sqlite:///./applyflow.db")

    # Environment & DEBUG (disabled by default; never permitted True in production)
    @property
    def ENVIRONMENT(self) -> str:
        return os.getenv("ENVIRONMENT", "development").strip().lower() or "development"

    @property
    def DEBUG(self) -> bool:
        raw = os.getenv("DEBUG", "false").strip().lower()
        return raw in ("1", "true", "yes")

    # JWT
    @property
    def JWT_SECRET(self) -> str:
        return os.getenv("JWT_SECRET", "").strip()

    @property
    def JWT_EXPIRE_MINUTES(self) -> int:
        return int(os.getenv("JWT_EXPIRE_MINUTES", "60"))

    @property
    def SECRET_KEY(self) -> str:
        return os.getenv("SECRET_KEY", "").strip()

    @property
    def ALLOWED_ORIGINS(self) -> List[str]:
        raw = os.getenv("ALLOWED_ORIGINS")
        if raw is None:
            raw = (
                "http://localhost:5173,http://127.0.0.1:5173,"
                "http://localhost:3000,http://127.0.0.1:3000,"
                "http://localhost:8080,http://127.0.0.1:8080,"
                "http://localhost:5500,http://127.0.0.1:5500"
            )
        return [origin.strip() for origin in raw.split(",") if origin.strip()]

    # File uploads
    UPLOAD_DIR = os.getenv("UPLOAD_DIR", "uploads")
    MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
    UPLOAD_CHUNK_BYTES = int(os.getenv("UPLOAD_CHUNK_BYTES", str(64 * 1024)))

    # Password hashing rounds
    BCRYPT_ROUNDS = int(os.getenv("BCRYPT_ROUNDS", "12"))

    # Authentication rate limiting (M-2 + Stage 2.6.3 trusted proxy + Stage 2.6.5 fail-closed hardening)
    @property
    def AUTH_RATE_LIMIT_ENABLED(self) -> bool:
        if self.ENVIRONMENT == "production":
            return True
        return os.getenv("AUTH_RATE_LIMIT_ENABLED", "true").strip().lower() in ("1", "true", "yes")

    @property
    def AUTOMATION_ALLOW_LOOPBACK_FOR_TEST(self) -> bool:
        if self.ENVIRONMENT == "production":
            return False
        return os.getenv("AUTOMATION_ALLOW_LOOPBACK_FOR_TEST", "false").strip().lower() in ("1", "true", "yes")
    AUTH_LOGIN_IP_LIMIT = int(os.getenv("AUTH_LOGIN_IP_LIMIT", "20"))
    AUTH_LOGIN_IP_WINDOW_SECONDS = int(os.getenv("AUTH_LOGIN_IP_WINDOW_SECONDS", "300"))
    AUTH_LOGIN_ACCOUNT_LIMIT = int(os.getenv("AUTH_LOGIN_ACCOUNT_LIMIT", "5"))
    AUTH_LOGIN_ACCOUNT_WINDOW_SECONDS = int(os.getenv("AUTH_LOGIN_ACCOUNT_WINDOW_SECONDS", "300"))
    AUTH_LOGIN_BACKOFF_BASE_SECONDS = int(os.getenv("AUTH_LOGIN_BACKOFF_BASE_SECONDS", "15"))
    AUTH_REGISTER_IP_LIMIT = int(os.getenv("AUTH_REGISTER_IP_LIMIT", "10"))
    AUTH_REGISTER_IP_WINDOW_SECONDS = int(os.getenv("AUTH_REGISTER_IP_WINDOW_SECONDS", "3600"))
    AUTH_REGISTER_ACCOUNT_LIMIT = int(os.getenv("AUTH_REGISTER_ACCOUNT_LIMIT", "3"))
    AUTH_REGISTER_ACCOUNT_WINDOW_SECONDS = int(os.getenv("AUTH_REGISTER_ACCOUNT_WINDOW_SECONDS", "3600"))
    AUTH_RATE_LIMIT_UNAVAILABLE_RETRY_SECONDS = int(os.getenv("AUTH_RATE_LIMIT_UNAVAILABLE_RETRY_SECONDS", "5"))

    @property
    def TRUSTED_PROXY_IPS(self) -> List[str]:
        """Comma-separated list of explicitly trusted reverse-proxy IPs or CIDRs for X-Forwarded-For."""
        raw = os.getenv("TRUSTED_PROXY_IPS", "").strip()
        if not raw:
            return []
        return [entry.strip() for entry in raw.split(",") if entry.strip()]

    # AI Provider (Groq)
    @property
    def AI_PROVIDER(self) -> str:
        return os.getenv("AI_PROVIDER", "").strip().lower()

    @property
    def GROQ_API_KEY(self) -> str:
        return os.getenv("GROQ_API_KEY", "").strip()

    @property
    def GROQ_MODEL(self) -> str:
        return os.getenv("GROQ_MODEL", "").strip()

    @property
    def GROQ_BASE_URL(self) -> str:
        return os.getenv("GROQ_BASE_URL", "https://api.groq.com/openai/v1").strip()

    @property
    def GROQ_TIMEOUT_SECONDS(self) -> float:
        raw = os.getenv("GROQ_TIMEOUT_SECONDS", "30").strip()
        try:
            val = float(raw)
            return val if val > 0 else 0.0
        except ValueError:
            return 0.0

    # Local AI Pipeline (Ollama qwen2.5:3b ONLY — default disabled, zero Groq fallback)
    @property
    def LOCAL_AI_ENABLED(self) -> bool:
        raw = os.getenv("LOCAL_AI_ENABLED", "false").strip().lower()
        return raw in ("1", "true", "yes")

    @property
    def LOCAL_AI_PROVIDER(self) -> str:
        return os.getenv("LOCAL_AI_PROVIDER", "ollama").strip().lower() or "ollama"

    @property
    def LOCAL_AI_OLLAMA_BASE_URL(self) -> str:
        return os.getenv("LOCAL_AI_OLLAMA_BASE_URL", "http://127.0.0.1:11434").strip()

    @property
    def LOCAL_AI_ALLOWED_HOSTS(self) -> List[str]:
        raw = os.getenv("LOCAL_AI_ALLOWED_HOSTS", "127.0.0.1,localhost,::1").strip()
        return [entry.strip().lower() for entry in raw.split(",") if entry.strip()]

    @property
    def LOCAL_AI_MODEL(self) -> str:
        return os.getenv("LOCAL_AI_MODEL", "qwen2.5:3b").strip()

    @property
    def LOCAL_AI_CONNECT_TIMEOUT_SECONDS(self) -> float:
        raw = os.getenv("LOCAL_AI_CONNECT_TIMEOUT_SECONDS", "3.0").strip()
        try:
            val = float(raw)
            return val if val > 0 else 3.0
        except ValueError:
            return 3.0

    @property
    def LOCAL_AI_REQUEST_TIMEOUT_SECONDS(self) -> float:
        raw = os.getenv("LOCAL_AI_REQUEST_TIMEOUT_SECONDS", "90.0").strip()
        try:
            val = float(raw)
            return val if val > 0 else 90.0
        except ValueError:
            return 90.0

    @property
    def LOCAL_AI_MAX_CONCURRENT_REQUESTS(self) -> int:
        raw = os.getenv("LOCAL_AI_MAX_CONCURRENT_REQUESTS", "2").strip()
        try:
            val = int(raw)
            return val if val > 0 else 2
        except ValueError:
            return 2

    @property
    def LOCAL_AI_WARMUP_ON_STARTUP(self) -> bool:
        """Automatically run bounded pre-warm only when LOCAL_AI_ENABLED=true."""
        raw = os.getenv("LOCAL_AI_WARMUP_ON_STARTUP", "true").strip().lower()
        return raw in ("1", "true", "yes")

    @property
    def LOCAL_AI_WARMUP_TIMEOUT_SECONDS(self) -> float:
        raw = os.getenv("LOCAL_AI_WARMUP_TIMEOUT_SECONDS", "30.0").strip()
        try:
            val = float(raw)
            return val if val > 0 else 30.0
        except ValueError:
            return 30.0

    def validate_security_config(self, strict: bool = False) -> Dict[str, Any]:
        """Validate security configuration without logging or returning raw secret strings."""
        issues: List[str] = []
        jwt_sec = self.JWT_SECRET
        sec_key = self.SECRET_KEY
        origins = self.ALLOWED_ORIGINS

        if is_insecure_secret(jwt_sec):
            issues.append("JWT_SECRET is missing or uses an insecure placeholder.")
        elif len(jwt_sec) < 32 and self.ENVIRONMENT == "production":
            issues.append("JWT_SECRET must be at least 32 characters in production.")

        if self.ENVIRONMENT == "production":
            if self.DEBUG:
                issues.append("DEBUG must be disabled (False) in production.")
            if not origins:
                issues.append("ALLOWED_ORIGINS must specify at least one explicit origin in production.")
            elif "*" in origins:
                issues.append("Wildcard CORS origin '*' is not permitted in production.")
            else:
                for origin in origins:
                    parsed = urlparse(origin)
                    if parsed.scheme not in ("http", "https") or not parsed.hostname:
                        issues.append("ALLOWED_ORIGINS contains a malformed origin URL in production.")
                        break
                    if parsed.hostname.lower() in _LOCALHOST_HOSTS:
                        issues.append("Localhost CORS origin is not permitted in production.")
                        break
            if sec_key and is_insecure_secret(sec_key):
                issues.append("SECRET_KEY uses an insecure placeholder in production.")
            if os.getenv("AUTH_RATE_LIMIT_ENABLED", "true").strip().lower() in ("0", "false", "no"):
                issues.append("AUTH_RATE_LIMIT_ENABLED must not be disabled in production.")
            if os.getenv("AUTOMATION_ALLOW_LOOPBACK_FOR_TEST", "false").strip().lower() in ("1", "true", "yes"):
                issues.append("AUTOMATION_ALLOW_LOOPBACK_FOR_TEST must be disabled in production.")

        if strict and issues:
            raise RuntimeError("Invalid security configuration: " + "; ".join(issues))

        return {
            "environment": self.ENVIRONMENT,
            "debug_enabled": self.DEBUG,
            "jwt_configured": not is_insecure_secret(jwt_sec),
            "rate_limiting_enabled": self.AUTH_RATE_LIMIT_ENABLED,
            "config_valid": len(issues) == 0,
            "issue_count": len(issues),
            "issues": issues,
        }

    def get_ai_config_status(self) -> dict:
        if self.LOCAL_AI_ENABLED:
            return {
                "provider": "ollama",
                "model": self.LOCAL_AI_MODEL,
                "configured": True,
                "model_configured": True,
                "credentials_configured": True,
                "status": "local_only",
                "reason": f"Local Ollama ({self.LOCAL_AI_MODEL}) is enabled.",
            }
        provider = self.AI_PROVIDER
        api_key = self.GROQ_API_KEY
        model = self.GROQ_MODEL
        timeout = self.GROQ_TIMEOUT_SECONDS

        if not provider and not api_key and not model:
            return {
                "provider": "ollama",
                "configured": False,
                "credentials_configured": False,
                "model_configured": True,
                "model": self.LOCAL_AI_MODEL,
                "status": "disabled",
                "reason": f"Local AI (Ollama) is disabled. Start staging with LOCAL_AI_ENABLED=true and model {self.LOCAL_AI_MODEL}, or paste the job description manually.",
            }

        if provider != "groq":
            return {
                "provider": provider or None,
                "configured": False,
                "credentials_configured": False,
                "model_configured": bool(model),
                "model": model or None,
                "status": "invalid_config",
                "reason": f"Unsupported or missing AI_PROVIDER '{provider}'. Expected 'groq'.",
            }

        key_valid = bool(api_key) and not api_key.lower().startswith("your-") and len(api_key) >= 8
        model_valid = bool(model)
        timeout_valid = timeout > 0

        if not key_valid:
            return {
                "provider": "groq",
                "configured": False,
                "credentials_configured": False,
                "model_configured": model_valid,
                "model": model or None,
                "status": "unconfigured",
                "reason": "GROQ_API_KEY is missing or invalid.",
            }

        if not model_valid:
            return {
                "provider": "groq",
                "configured": False,
                "credentials_configured": True,
                "model_configured": False,
                "model": None,
                "status": "invalid_config",
                "reason": "GROQ_MODEL is not configured.",
            }

        if not timeout_valid:
            return {
                "provider": "groq",
                "configured": False,
                "credentials_configured": True,
                "model_configured": True,
                "model": model,
                "status": "invalid_config",
                "reason": "GROQ_TIMEOUT_SECONDS must be a positive number.",
            }

        return {
            "provider": "groq",
            "configured": True,
            "credentials_configured": True,
            "model_configured": True,
            "model": model,
            "status": "configured",
            "reason": "Groq provider configuration is valid.",
        }


settings = Settings()
