"""Configurable shared DB-backed rate limiter for authentication routes.

Uses database-atomic dialect upserts (`INSERT ... ON CONFLICT DO UPDATE ... RETURNING`)
against `auth_rate_limits` for both PostgreSQL and SQLite so concurrent requests across
threads/workers cannot race past configured thresholds or crash with IntegrityError.

Trusted proxy policy:
- Arbitrary `X-Forwarded-For` headers are NEVER trusted.
- Forwarded client IPs are accepted ONLY when the immediate peer address (`request.client.host`)
  matches an entry in `settings.TRUSTED_PROXY_IPS` (exact host or IPv4/IPv6 CIDR).

Anti-DoS policy:
- Failed login attempts are tracked per source IP AND per `(account_hash, source_ip)` pair
  with progressive backoff, preventing unauthenticated attackers from locking out another user's
  account globally from distinct/spoofed IPs.
- Never logs or stores raw passwords, tokens, or raw email addresses.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import logging
import random
import time
from typing import Optional

from fastapi import HTTPException, Request, status
from sqlalchemy import case
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session

from config import settings
from models.rate_limit import AuthRateLimitBucket

logger = logging.getLogger("applyflow.security.rate_limit")


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(dt: Optional[datetime]) -> datetime:
    if dt is None:
        return _utc_now()
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _db_datetime(db: Session, dt: datetime) -> datetime:
    """Normalize datetime for consistent SQL comparison across SQLite and PostgreSQL."""
    utc_dt = _as_utc(dt)
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect == "sqlite":
        # SQLAlchemy SQLite DateTime stores naive UTC ISO strings; matching naive UTC avoids lexical skew.
        return utc_dt.replace(tzinfo=None)
    return utc_dt


def _is_trusted_proxy(peer_host: str) -> bool:
    trusted_entries = getattr(settings, "TRUSTED_PROXY_IPS", []) or []
    if not trusted_entries or not peer_host:
        return False

    peer_clean = peer_host.strip()
    if peer_clean in trusted_entries:
        return True

    try:
        peer_ip = ipaddress.ip_address(peer_clean)
    except ValueError:
        return False

    for entry in trusted_entries:
        try:
            if "/" in entry:
                if peer_ip in ipaddress.ip_network(entry, strict=False):
                    return True
            else:
                if peer_ip == ipaddress.ip_address(entry):
                    return True
        except ValueError:
            continue
    return False


def extract_client_ip(request: Optional[Request]) -> str:
    """Return verified client IP without trusting spoofable X-Forwarded-For headers."""
    if request is None:
        return "unknown"
    peer_host = str(request.client.host)[:64] if (request.client and request.client.host) else "unknown"
    if not _is_trusted_proxy(peer_host):
        return peer_host

    raw_xff = request.headers.get("x-forwarded-for") or ""
    hops = [h.strip() for h in raw_xff.split(",") if h.strip()]
    # Walk from right to left, skipping any configured trusted proxy hops to pick the true client.
    for hop in reversed(hops):
        if not _is_trusted_proxy(hop):
            return hop[:64]
    return peer_host


def _hash_identifier(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()[:32]


def _atomic_upsert_increment(
    db: Session,
    bucket_key: str,
    window_seconds: int,
    now: datetime,
) -> tuple[int, datetime]:
    """Atomically increment or reset an expired bucket and return `(attempt_count, window_started_at)`."""
    dialect = db.bind.dialect.name if db.bind is not None else ""
    now_db = _db_datetime(db, now)
    cutoff_db = _db_datetime(db, now - timedelta(seconds=window_seconds))

    if dialect in ("sqlite", "postgresql"):
        insert_fn = sqlite_insert if dialect == "sqlite" else pg_insert
        stmt = (
            insert_fn(AuthRateLimitBucket)
            .values(
                bucket_key=bucket_key,
                attempt_count=1,
                window_started_at=now_db,
                updated_at=now_db,
            )
            .on_conflict_do_update(
                index_elements=[AuthRateLimitBucket.bucket_key],
                set_={
                    "attempt_count": case(
                        (AuthRateLimitBucket.window_started_at <= cutoff_db, 1),
                        else_=AuthRateLimitBucket.attempt_count + 1,
                    ),
                    "window_started_at": case(
                        (AuthRateLimitBucket.window_started_at <= cutoff_db, now_db),
                        else_=AuthRateLimitBucket.window_started_at,
                    ),
                    "updated_at": now_db,
                },
            )
            .returning(AuthRateLimitBucket.attempt_count, AuthRateLimitBucket.window_started_at)
        )
        row = db.execute(stmt).one()
        db.commit()
        return int(row[0]), _as_utc(row[1])

    # Generic fallback for non-SQLite/PostgreSQL SQLAlchemy dialects
    bucket = (
        db.query(AuthRateLimitBucket)
        .filter(AuthRateLimitBucket.bucket_key == bucket_key)
        .with_for_update()
        .first()
    )
    window_delta = timedelta(seconds=window_seconds)
    if bucket is None:
        bucket = AuthRateLimitBucket(
            bucket_key=bucket_key,
            attempt_count=1,
            window_started_at=now_db,
            updated_at=now_db,
        )
        db.add(bucket)
        db.commit()
        return 1, _as_utc(bucket.window_started_at)

    started = _as_utc(bucket.window_started_at)
    if now - started >= window_delta:
        bucket.attempt_count = 1
        bucket.window_started_at = now_db
        bucket.updated_at = now_db
        db.commit()
        return 1, _as_utc(bucket.window_started_at)

    bucket.attempt_count += 1
    bucket.updated_at = now_db
    db.commit()
    return int(bucket.attempt_count), _as_utc(bucket.window_started_at)


def _compute_progressive_retry_after(
    attempt_count: int,
    limit: int,
    window_seconds: int,
    started_utc: datetime,
    now_utc: datetime,
) -> int:
    remaining = max(1, int((started_utc + timedelta(seconds=window_seconds) - now_utc).total_seconds()))
    base = max(1, int(getattr(settings, "AUTH_LOGIN_BACKOFF_BASE_SECONDS", 15)))
    excess = max(0, attempt_count - limit)
    progressive = min(remaining, base * (2 ** min(excess, 5)))
    return max(1, progressive)


def _raise_rate_limit_unavailable() -> None:
    """Fail closed with HTTP 503 whenever rate-limit persistence cannot be enforced."""
    retry_after = max(1, int(getattr(settings, "AUTH_RATE_LIMIT_UNAVAILABLE_RETRY_SECONDS", 5)))
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Authentication rate-limit service is temporarily unavailable. Please try again shortly.",
        headers={"Retry-After": str(retry_after)},
    )


def _check_and_increment_bucket(
    db: Session,
    bucket_key: str,
    limit: int,
    window_seconds: int,
    now: datetime,
    *,
    progressive: bool = False,
) -> Optional[int]:
    """Atomically increment counter and return Retry-After seconds if limit exceeded.

    Fails closed (HTTP 503) if database enforcement cannot complete — never bypasses
    throttling or reports successful enforcement on DB error.
    """
    if limit <= 0 or window_seconds <= 0:
        return None

    last_exc: Optional[Exception] = None
    for attempt in range(8):
        try:
            count, started_utc = _atomic_upsert_increment(db, bucket_key, window_seconds, now)
            if count > limit:
                if progressive:
                    return _compute_progressive_retry_after(count, limit, window_seconds, started_utc, _as_utc(now))
                remaining = (started_utc + timedelta(seconds=window_seconds) - _as_utc(now)).total_seconds()
                return max(1, int(remaining))
            return None
        except (OperationalError, IntegrityError) as exc:
            try:
                db.rollback()
            except SQLAlchemyError:
                pass
            last_exc = exc
            # Brief jittered backoff handles transient SQLite write-lock or PG serialization contention.
            time.sleep(0.005 * (attempt + 1) + random.uniform(0.0, 0.01))
        except SQLAlchemyError as exc:
            try:
                db.rollback()
            except SQLAlchemyError:
                pass
            logger.error("Auth rate-limit database error (%s); failing closed with 503", type(exc).__name__)
            _raise_rate_limit_unavailable()

    logger.error("Auth rate-limit contention retry exhausted (%s); failing closed with 503", type(last_exc).__name__)
    _raise_rate_limit_unavailable()


def _is_bucket_limited(
    db: Session,
    bucket_key: str,
    limit: int,
    window_seconds: int,
    now: datetime,
    *,
    progressive: bool = False,
) -> Optional[int]:
    if limit <= 0 or window_seconds <= 0:
        return None
    try:
        bucket = db.query(AuthRateLimitBucket).filter(AuthRateLimitBucket.bucket_key == bucket_key).first()
    except SQLAlchemyError as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        logger.error("Auth rate-limit lookup database error (%s); failing closed with 503", type(exc).__name__)
        _raise_rate_limit_unavailable()
    if bucket is None:
        return None
    started = _as_utc(bucket.window_started_at)
    now_utc = _as_utc(now)
    elapsed = now_utc - started
    if elapsed >= timedelta(seconds=window_seconds):
        return None
    if bucket.attempt_count >= limit:
        if progressive:
            return _compute_progressive_retry_after(
                int(bucket.attempt_count), limit, window_seconds, started, now_utc
            )
        return max(1, int((timedelta(seconds=window_seconds) - elapsed).total_seconds()))
    return None


def _account_ip_key(email: str, client_ip: str) -> str:
    return f"login:acct_ip:{_hash_identifier(f'{email}|{client_ip}')}"


def check_login_rate_limits(db: Session, request: Optional[Request], email: str) -> None:
    """Enforce atomic per-IP and per-(account, IP) throttling before password verification."""
    if not settings.AUTH_RATE_LIMIT_ENABLED:
        return
    now = _utc_now()
    client_ip = extract_client_ip(request)
    ip_key = f"login:ip:{client_ip}"
    acct_ip_key = _account_ip_key(email, client_ip)

    retry_ip = _check_and_increment_bucket(
        db, ip_key, settings.AUTH_LOGIN_IP_LIMIT, settings.AUTH_LOGIN_IP_WINDOW_SECONDS, now
    )
    if retry_ip is not None:
        logger.warning("Auth login IP rate limit exceeded (ip=%s retry_after=%ds)", client_ip, retry_ip)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts from this network. Please wait and try again.",
            headers={"Retry-After": str(retry_ip)},
        )

    retry_acct_ip = _is_bucket_limited(
        db,
        acct_ip_key,
        settings.AUTH_LOGIN_ACCOUNT_LIMIT,
        settings.AUTH_LOGIN_ACCOUNT_WINDOW_SECONDS,
        now,
        progressive=True,
    )
    if retry_acct_ip is not None:
        logger.warning(
            "Auth login (account, ip) rate limit active (ip=%s retry_after=%ds)", client_ip, retry_acct_ip
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many failed login attempts for this account from this network. Please wait and try again.",
            headers={"Retry-After": str(retry_acct_ip)},
        )


def record_login_failure(db: Session, email: str, request: Optional[Request] = None) -> None:
    """Atomically increment per-(account, source IP) failure counter after invalid credentials."""
    if not settings.AUTH_RATE_LIMIT_ENABLED:
        return
    client_ip = extract_client_ip(request)
    acct_ip_key = _account_ip_key(email, client_ip)
    _check_and_increment_bucket(
        db,
        acct_ip_key,
        settings.AUTH_LOGIN_ACCOUNT_LIMIT,
        settings.AUTH_LOGIN_ACCOUNT_WINDOW_SECONDS,
        _utc_now(),
        progressive=True,
    )


def clear_login_failures(db: Session, email: str, request: Optional[Request] = None) -> None:
    """Reset per-(account, source IP) failure counter after successful login.

    Fails closed (HTTP 503) on database errors so state inconsistency is never hidden.
    """
    client_ip = extract_client_ip(request)
    acct_ip_key = _account_ip_key(email, client_ip)
    try:
        db.query(AuthRateLimitBucket).filter(AuthRateLimitBucket.bucket_key == acct_ip_key).delete(
            synchronize_session=False
        )
        db.commit()
    except SQLAlchemyError as exc:
        try:
            db.rollback()
        except SQLAlchemyError:
            pass
        logger.error("Auth rate-limit reset database error (%s); failing closed with 503", type(exc).__name__)
        _raise_rate_limit_unavailable()


def check_registration_rate_limits(db: Session, request: Optional[Request], email: str) -> None:
    """Enforce atomic configurable per-IP and per-(account, IP) budgets on registration."""
    if not settings.AUTH_RATE_LIMIT_ENABLED:
        return
    now = _utc_now()
    client_ip = extract_client_ip(request)
    ip_key = f"register:ip:{client_ip}"
    acct_key = f"register:acct_ip:{_hash_identifier(f'{email}|{client_ip}')}"

    retry_ip = _check_and_increment_bucket(
        db, ip_key, settings.AUTH_REGISTER_IP_LIMIT, settings.AUTH_REGISTER_IP_WINDOW_SECONDS, now
    )
    if retry_ip is not None:
        logger.warning("Auth registration IP rate limit exceeded (ip=%s retry_after=%ds)", client_ip, retry_ip)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration attempts from this network. Please wait and try again.",
            headers={"Retry-After": str(retry_ip)},
        )

    retry_acct = _check_and_increment_bucket(
        db, acct_key, settings.AUTH_REGISTER_ACCOUNT_LIMIT, settings.AUTH_REGISTER_ACCOUNT_WINDOW_SECONDS, now
    )
    if retry_acct is not None:
        logger.warning("Auth registration account rate limit exceeded (retry_after=%ds)", retry_acct)
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many registration attempts for this email. Please wait and try again.",
            headers={"Retry-After": str(retry_acct)},
        )
