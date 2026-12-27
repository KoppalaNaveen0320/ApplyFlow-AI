"""Cross-process single-flight coordination for job analysis (Stage 2.7.2).

Uses PostgreSQL **session-level** advisory locks (`pg_try_advisory_lock`) keyed by a
deterministic signed 64-bit SHA-256 hash of `(user_id, job_id, version)` when running
against PostgreSQL, and falls back to a process-local `threading.Lock` on SQLite.

IMPORTANT — Unsupported Pooling Modes:
Session-level advisory locks MUST NOT be used through transaction-pooling PgBouncer
(or any proxy that reassigns backend server connections between transactions), because
the unlock call could run on a different backend session or a crashed client's lock
could be held by a pooled connection. Use direct PostgreSQL connections or session
pooling mode only.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import logging
import threading
from typing import Dict, Iterator, Tuple

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

logger = logging.getLogger("applyflow.services.single_flight")

_LOCAL_LOCKS_GUARD = threading.Lock()
_LOCAL_LOCKS: Dict[Tuple[int, int, str], threading.Lock] = {}


def compute_advisory_lock_key(user_id: int, job_id: int, version: str) -> int:
    """Return a deterministic signed 64-bit integer key for PostgreSQL advisory locking."""
    raw = f"applyflow:job_analyze:{int(user_id)}:{int(job_id)}:{str(version)}".encode("utf-8")
    digest = hashlib.sha256(raw).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


def get_local_analyze_lock(user_id: int, job_id: int, version: str) -> threading.Lock:
    """Return process-local lock for SQLite / single-process fallback."""
    key = (int(user_id), int(job_id), str(version))
    with _LOCAL_LOCKS_GUARD:
        lk = _LOCAL_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _LOCAL_LOCKS[key] = lk
        return lk


@contextmanager
def acquire_analysis_lock(
    db: Session,
    user_id: int,
    job_id: int,
    version: str,
) -> Iterator[bool]:
    """Acquire a non-blocking cross-process lock on PostgreSQL, or blocking local lock on SQLite.

    Yields:
        True if this caller holds the exclusive lock and may execute inference + commit.
        False if another worker process currently holds the PostgreSQL advisory lock.

    On PostgreSQL:
    - Checks out a **dedicated** DB connection kept open for the entire critical section
      so `pg_try_advisory_lock` and `pg_advisory_unlock` always execute on the exact same
      backend session, independent of `db.commit()` / `db.rollback()`.
    - Releases the advisory lock in `finally`; if the connection died mid-operation,
      invalidates the connection so PostgreSQL automatically releases the session lock
      and the dead socket never returns to the pool.
    """
    dialect = db.bind.dialect.name if db.bind is not None else ""
    if dialect != "postgresql":
        lk = get_local_analyze_lock(user_id, job_id, version)
        with lk:
            yield True
        return

    lock_id = compute_advisory_lock_key(user_id, job_id, version)
    engine = db.get_bind()
    lock_conn = None
    acquired = False
    conn_broken = False
    try:
        lock_conn = engine.connect()
        # Use autocommit on lock_conn so we never sit idle-in-transaction during LLM inference.
        lock_conn = lock_conn.execution_options(isolation_level="AUTOCOMMIT")
        acquired = bool(
            lock_conn.execute(text("SELECT pg_try_advisory_lock(:lock_id)"), {"lock_id": lock_id}).scalar()
        )
        if not acquired:
            yield False
            return

        yield True
    except SQLAlchemyError as exc:
        conn_broken = True
        logger.warning("Advisory lock DB error (err_type=%s)", type(exc).__name__)
        raise
    finally:
        if lock_conn is not None:
            if acquired:
                try:
                    lock_conn.execute(text("SELECT pg_advisory_unlock(:lock_id)"), {"lock_id": lock_id})
                except SQLAlchemyError as exc:
                    conn_broken = True
                    logger.warning("Advisory unlock failed on closing session (err_type=%s)", type(exc).__name__)
            if conn_broken:
                try:
                    lock_conn.invalidate()
                except Exception:
                    pass
            try:
                lock_conn.close()
            except Exception:
                pass
