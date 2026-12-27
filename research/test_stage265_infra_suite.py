"""Stage 2.6.5 Infrastructure, Migration, Fail-Closed, Multi-Worker PG & Config Hygiene Suite.

Targets ONLY `stage261_isolated_workspace/backend/` and ephemeral isolated PostgreSQL
databases (`applyflow_s265_mig_test`, `applyflow_s265_mw_test`). NEVER connects to or
modifies production PostgreSQL `applyflow`, production `backend/`, `frontend/`, or `.env`.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from alembic.script import ScriptDirectory
from dotenv import dotenv_values
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import InterfaceError, OperationalError, ProgrammingError
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

ROOT_DIR = Path(__file__).resolve().parent
ISO_DIR = ROOT_DIR / "stage261_isolated_workspace"
ISO_BACKEND = ISO_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(ISO_DIR) not in sys.path:
    sys.path.insert(0, str(ISO_DIR))

from stage261_isolated_workspace.test_loader import load_isolated_backend_modules  # noqa: E402

RESULTS_OUT = Path(
    r"C:\Users\koppa\.gemini\antigravity\brain\4ef7f5cb-8838-474c-9996-4dee5a2a1017\scratch\stage265_infra_results.json"
)
S265_RESULTS: dict = {
    "migration_pg": {},
    "fail_closed_behavior": {},
    "postgres_multi_worker": {},
    "config_hygiene": {},
}


def _get_pg_base_url():
    vals = dotenv_values(ROOT_DIR / "backend" / ".env")
    raw = vals.get("DATABASE_URL", "")
    if not raw or not str(raw).startswith("postgresql"):
        return None
    return make_url(raw)


def _create_isolated_pg_db(base_url, db_name: str) -> str:
    if db_name == "applyflow" or not db_name.startswith("applyflow_s265_"):
        raise RuntimeError(f"Refusing to create/drop non-isolated DB name: {db_name}")
    admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :db AND pid <> pg_backend_pid()"),
                {"db": db_name},
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
            conn.execute(text(f"CREATE DATABASE {db_name}"))
    finally:
        admin.dispose()
    return base_url.set(database=db_name).render_as_string(hide_password=False)


def _drop_isolated_pg_db(base_url, db_name: str) -> None:
    if db_name == "applyflow" or not db_name.startswith("applyflow_s265_"):
        raise RuntimeError(f"Refusing to drop non-isolated DB name: {db_name}")
    admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            conn.execute(
                text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :db AND pid <> pg_backend_pid()"),
                {"db": db_name},
            )
            conn.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
    finally:
        admin.dispose()


def _run_alembic_subprocess(db_url: str, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["JWT_SECRET"] = "stage265-alembic-test-secret-32chars!"
    env["ENVIRONMENT"] = "development"
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=str(ISO_BACKEND),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


class TestStage265AlembicMigrationLifecycle(unittest.TestCase):
    """Verify 20240101000007_add_auth_rate_limits upgrade, schema, ops, downgrade, re-upgrade on PG."""

    def test_01_revision_ordering_and_single_head(self) -> None:
        cfg = AlembicConfig(str(ISO_BACKEND / "alembic.ini"))
        cfg.set_main_option("script_location", str(ISO_BACKEND / "alembic"))
        script = ScriptDirectory.from_config(cfg)
        heads = script.get_heads()
        self.assertEqual(heads, ["20240101000007"])
        rev = script.get_revision("20240101000007")
        self.assertIsNotNone(rev)
        self.assertEqual(rev.down_revision, "20240101000006")
        S265_RESULTS["migration_pg"]["heads"] = heads
        S265_RESULTS["migration_pg"]["down_revision"] = rev.down_revision

    def test_02_pg_upgrade_schema_ops_downgrade_reupgrade(self) -> None:
        base_url = _get_pg_base_url()
        self.assertIsNotNone(base_url, "PostgreSQL DATABASE_URL required for migration test")
        db_name = "applyflow_s265_mig_test"
        db_url = _create_isolated_pg_db(base_url, db_name)
        eng = None
        try:
            # 1. Upgrade empty PostgreSQL DB to head
            up1 = _run_alembic_subprocess(db_url, "upgrade", "head")
            self.assertEqual(up1.returncode, 0, msg=f"alembic upgrade head failed:\n{up1.stdout}\n{up1.stderr}")

            # 2. Verify schema, PK, columns, nullability, and unique index
            eng = create_engine(db_url, pool_pre_ping=True)
            insp = inspect(eng)
            tables = set(insp.get_table_names())
            self.assertIn("auth_rate_limits", tables)
            for core_tbl in ("users", "profiles", "documents", "jobs", "applications"):
                self.assertIn(core_tbl, tables)

            cols = {c["name"]: c for c in insp.get_columns("auth_rate_limits")}
            self.assertEqual(set(cols.keys()), {"bucket_key", "attempt_count", "window_started_at", "updated_at"})
            self.assertFalse(cols["bucket_key"]["nullable"])
            self.assertFalse(cols["attempt_count"]["nullable"])
            self.assertFalse(cols["window_started_at"]["nullable"])
            self.assertIn("TIMESTAMP", str(cols["window_started_at"]["type"]).upper())
            self.assertTrue(getattr(cols["window_started_at"]["type"], "timezone", False))

            pk = insp.get_pk_constraint("auth_rate_limits")
            self.assertEqual(pk["constrained_columns"], ["bucket_key"])

            indexes = {ix["name"]: ix for ix in insp.get_indexes("auth_rate_limits")}
            self.assertIn("ix_auth_rate_limits_bucket_key", indexes)
            self.assertEqual(indexes["ix_auth_rate_limits_bucket_key"]["column_names"], ["bucket_key"])
            self.assertTrue(indexes["ix_auth_rate_limits_bucket_key"]["unique"])

            # 3. Run real rate-limit ops against migrated PG table
            _, db_mod, _ = load_isolated_backend_modules(
                db_url=db_url,
                upload_dir=tempfile.mkdtemp(prefix="s265_mig_up_"),
                jwt_secret="stage265-mig-ops-secret-at-least-32!",
            )
            from security.rate_limit import (  # noqa: E402
                check_login_rate_limits,
                clear_login_failures,
                record_login_failure,
            )

            req = Request({"type": "http", "headers": [], "client": ("198.51.100.42", 55000)})
            with db_mod.SessionLocal() as db:
                check_login_rate_limits(db, req, "miguser@example.com")
                record_login_failure(db, "miguser@example.com", req)
                clear_login_failures(db, "miguser@example.com", req)
            db_mod.engine.dispose()

            # 4. Downgrade to 20240101000006 and verify cleanup without touching core tables
            dn = _run_alembic_subprocess(db_url, "downgrade", "20240101000006")
            self.assertEqual(dn.returncode, 0, msg=f"alembic downgrade failed:\n{dn.stdout}\n{dn.stderr}")
            insp_after_dn = inspect(eng)
            tables_after_dn = set(insp_after_dn.get_table_names())
            self.assertNotIn("auth_rate_limits", tables_after_dn)
            for core_tbl in ("users", "profiles", "documents", "jobs", "applications"):
                self.assertIn(core_tbl, tables_after_dn)

            # 5. Upgrade again to verify repeatability
            up2 = _run_alembic_subprocess(db_url, "upgrade", "head")
            self.assertEqual(up2.returncode, 0, msg=f"second upgrade head failed:\n{up2.stdout}\n{up2.stderr}")
            self.assertIn("auth_rate_limits", set(inspect(eng).get_table_names()))

            S265_RESULTS["migration_pg"].update(
                {
                    "upgrade_1_ok": True,
                    "columns_verified": sorted(cols.keys()),
                    "pk_verified": pk["constrained_columns"],
                    "unique_index_verified": "ix_auth_rate_limits_bucket_key",
                    "rate_limit_ops_ok": True,
                    "downgrade_ok": True,
                    "core_tables_preserved": True,
                    "upgrade_2_repeatable_ok": True,
                }
            )
        finally:
            if eng is not None:
                eng.dispose()
            _drop_isolated_pg_db(base_url, db_name)


class TestStage265FailClosedRateLimitBehavior(unittest.TestCase):
    """Verify rate_limit.py fails closed (HTTP 503 + Retry-After) with zero secret/email leakage."""

    def setUp(self) -> None:
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="applyflow_s265_fc_"))
        self.cfg_mod, self.db_mod, self.app_mod = load_isolated_backend_modules(
            db_url=f"sqlite:///{self.tmp_dir / 's265_fc.db'}",
            upload_dir=str(self.tmp_dir / "uploads"),
            jwt_secret="stage265-failclosed-secret-32chars!",
        )
        s = self.cfg_mod.settings
        s.AUTH_RATE_LIMIT_ENABLED = True
        s.AUTH_LOGIN_IP_LIMIT = 5
        s.AUTH_LOGIN_ACCOUNT_LIMIT = 3
        s.AUTH_REGISTER_IP_LIMIT = 4
        s.AUTH_RATE_LIMIT_UNAVAILABLE_RETRY_SECONDS = 5
        self.db_mod.Base.metadata.create_all(bind=self.db_mod.engine)
        self.client = TestClient(self.app_mod.app, raise_server_exceptions=False)

    def tearDown(self) -> None:
        self.db_mod.engine.dispose()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_01_missing_table_and_db_outage_fail_closed_503_then_recover(self) -> None:
        from models.rate_limit import AuthRateLimitBucket  # noqa: E402
        from security import rate_limit  # noqa: E402

        # Register valid user first while table exists
        reg_ok = self.client.post(
            "/auth/register/",
            json={"email": "fc_user@example.com", "full_name": "FC User", "password": "StrongPassword123!"},
        )
        self.assertEqual(reg_ok.status_code, 201)

        captured: list[str] = []

        class _Cap(logging.Handler):
            def emit(self, record):
                captured.append(self.format(record))

        rl_logger = logging.getLogger("applyflow.security.rate_limit")
        h = _Cap()
        rl_logger.addHandler(h)
        try:
            # Scenario A: Missing auth_rate_limits table (OperationalError / ProgrammingError)
            AuthRateLimitBucket.__table__.drop(bind=self.db_mod.engine)
            login_missing = self.client.post(
                "/auth/login/",
                json={"email": "fc_user@example.com", "password": "StrongPassword123!"},
            )
            self.assertEqual(login_missing.status_code, 503)
            self.assertIn("Retry-After", login_missing.headers)

            reg_missing = self.client.post(
                "/auth/register/",
                json={"email": "fc_new@example.com", "full_name": "FC New", "password": "StrongPassword123!"},
            )
            self.assertEqual(reg_missing.status_code, 503)
            self.assertIn("Retry-After", reg_missing.headers)

            # Restore table -> verify immediate recovery
            AuthRateLimitBucket.__table__.create(bind=self.db_mod.engine)
            login_recovered = self.client.post(
                "/auth/login/",
                json={"email": "fc_user@example.com", "password": "StrongPassword123!"},
            )
            self.assertEqual(login_recovered.status_code, 200)

            # Scenario B: ProgrammingError inside _atomic_upsert_increment
            with patch.object(
                rate_limit,
                "_atomic_upsert_increment",
                side_effect=ProgrammingError("stmt", {}, Exception("simulated missing relation")),
            ):
                resp_prog = self.client.post(
                    "/auth/login/",
                    json={"email": "fc_user@example.com", "password": "StrongPassword123!"},
                )
                self.assertEqual(resp_prog.status_code, 503)
                self.assertIn("Retry-After", resp_prog.headers)

            # Scenario C: InterfaceError during _is_bucket_limited lookup
            from security.rate_limit import _is_bucket_limited  # noqa: E402
            with self.db_mod.SessionLocal() as db:
                with patch.object(db, "query", side_effect=InterfaceError("stmt", {}, Exception("conn lost"))):
                    with self.assertRaises(HTTPException) as ctx_lookup:
                        _is_bucket_limited(db, "login:acct_ip:test", 3, 300, datetime.now(timezone.utc))
                    self.assertEqual(ctx_lookup.exception.status_code, 503)

            # Scenario D: Error during record_login_failure and clear_login_failures
            from security.rate_limit import clear_login_failures, record_login_failure  # noqa: E402
            with self.db_mod.SessionLocal() as db:
                with patch.object(
                    rate_limit,
                    "_atomic_upsert_increment",
                    side_effect=OperationalError("stmt", {}, Exception("db down")),
                ):
                    with self.assertRaises(HTTPException) as ctx_rec:
                        record_login_failure(db, "fc_user@example.com")
                    self.assertEqual(ctx_rec.exception.status_code, 503)

                with patch.object(db, "query", side_effect=OperationalError("stmt", {}, Exception("db down"))):
                    with self.assertRaises(HTTPException) as ctx_clr:
                        clear_login_failures(db, "fc_user@example.com")
                    self.assertEqual(ctx_clr.exception.status_code, 503)
        finally:
            rl_logger.removeHandler(h)

        joined = "\n".join(captured)
        self.assertNotIn("StrongPassword123!", joined)
        self.assertNotIn("fc_user@example.com", joined)
        self.assertNotIn("fc_new@example.com", joined)

        S265_RESULTS["fail_closed_behavior"] = {
            "missing_table_login_status": login_missing.status_code,
            "missing_table_register_status": reg_missing.status_code,
            "recovery_login_status": login_recovered.status_code,
            "programming_error_status": resp_prog.status_code,
            "lookup_error_status": ctx_lookup.exception.status_code,
            "record_failure_error_status": ctx_rec.exception.status_code,
            "clear_failure_error_status": ctx_clr.exception.status_code,
            "logs_pii_free": True,
        }


class TestStage265PostgresMultiWorkerIntegration(unittest.TestCase):
    """Verify two independent workers against an Alembic-migrated isolated PostgreSQL database."""

    def test_01_two_independent_workers_login_register_expiry_recovery_rollback(self) -> None:
        base_url = _get_pg_base_url()
        self.assertIsNotNone(base_url, "PostgreSQL DATABASE_URL required for multi-worker test")
        db_name = "applyflow_s265_mw_test"
        db_url = _create_isolated_pg_db(base_url, db_name)
        worker1_eng = None
        worker2_eng = None
        try:
            up = _run_alembic_subprocess(db_url, "upgrade", "head")
            self.assertEqual(up.returncode, 0, msg=f"alembic upgrade failed:\n{up.stdout}\n{up.stderr}")

            # Ensure isolated settings module is loaded with PG URL
            cfg_mod, db_mod, _ = load_isolated_backend_modules(
                db_url=db_url,
                upload_dir=tempfile.mkdtemp(prefix="s265_mw_up_"),
                jwt_secret="stage265-mw-secret-at-least-32chars!",
            )
            cfg_mod.settings.AUTH_RATE_LIMIT_ENABLED = True
            cfg_mod.settings.AUTH_LOGIN_IP_LIMIT = 5
            cfg_mod.settings.AUTH_LOGIN_IP_WINDOW_SECONDS = 300
            cfg_mod.settings.AUTH_LOGIN_ACCOUNT_LIMIT = 3
            cfg_mod.settings.AUTH_LOGIN_ACCOUNT_WINDOW_SECONDS = 300
            cfg_mod.settings.AUTH_REGISTER_IP_LIMIT = 4
            cfg_mod.settings.AUTH_REGISTER_IP_WINDOW_SECONDS = 3600

            from models.rate_limit import AuthRateLimitBucket  # noqa: E402
            from security.rate_limit import (  # noqa: E402
                _atomic_upsert_increment,
                check_login_rate_limits,
                check_registration_rate_limits,
            )

            # Two completely independent SQLAlchemy engines/connection pools simulating Worker 1 & Worker 2
            worker1_eng = create_engine(db_url, pool_size=8, max_overflow=8, pool_pre_ping=True)
            worker2_eng = create_engine(db_url, pool_size=8, max_overflow=8, pool_pre_ping=True)
            W1Session = sessionmaker(bind=worker1_eng, autoflush=False, autocommit=False)
            W2Session = sessionmaker(bind=worker2_eng, autoflush=False, autocommit=False)

            req_login = Request({"type": "http", "headers": [], "client": ("198.51.100.77", 40000)})

            # 1. Concurrent login burst across 2 independent workers (first-time bucket creation + updates)
            def _login_hit(idx: int) -> int:
                Sess = W1Session if idx % 2 == 0 else W2Session
                with Sess() as db:
                    try:
                        check_login_rate_limits(db, req_login, f"mw_user_{idx}@example.com")
                        return 200
                    except HTTPException as exc:
                        return exc.status_code

            with ThreadPoolExecutor(max_workers=12) as pool:
                login_codes = list(pool.map(_login_hit, range(16)))
            self.assertEqual(login_codes.count(200), 5, msg=f"PG login leak across 2 workers: {login_codes}")
            self.assertEqual(login_codes.count(429), 11)
            self.assertEqual(login_codes.count(500), 0)
            self.assertEqual(login_codes.count(503), 0)

            # 2. Concurrent registration burst across 2 independent workers
            req_reg = Request({"type": "http", "headers": [], "client": ("203.0.113.88", 41000)})

            def _reg_hit(idx: int) -> int:
                Sess = W1Session if idx % 2 == 0 else W2Session
                with Sess() as db:
                    try:
                        check_registration_rate_limits(db, req_reg, f"mw_reg_{idx}@example.com")
                        return 201
                    except HTTPException as exc:
                        return exc.status_code

            with ThreadPoolExecutor(max_workers=10) as pool:
                reg_codes = list(pool.map(_reg_hit, range(12)))
            self.assertEqual(reg_codes.count(201), 4, msg=f"PG register leak across 2 workers: {reg_codes}")
            self.assertEqual(reg_codes.count(429), 8)
            self.assertEqual(reg_codes.count(500), 0)
            self.assertEqual(reg_codes.count(503), 0)

            # 3. Expired rate-limit window resets cleanly to count=1
            with W1Session() as db:
                row = db.query(AuthRateLimitBucket).filter_by(bucket_key="login:ip:198.51.100.77").one()
                row.window_started_at = datetime.now(timezone.utc) - timedelta(seconds=301)
                db.commit()
            with W2Session() as db:
                check_login_rate_limits(db, req_login, "after_expiry@example.com")
                row2 = db.query(AuthRateLimitBucket).filter_by(bucket_key="login:ip:198.51.100.77").one()
                self.assertEqual(row2.attempt_count, 1)

            # 4. Transaction rollback behavior: uncommitted increment does not persist
            with W1Session() as db:
                db.execute(
                    text("UPDATE auth_rate_limits SET attempt_count = 999 WHERE bucket_key = 'login:ip:198.51.100.77'")
                )
                db.rollback()
            with W2Session() as db:
                persisted = db.query(AuthRateLimitBucket).filter_by(bucket_key="login:ip:198.51.100.77").one().attempt_count
                self.assertEqual(persisted, 1)

            # 5. Simulated DB connection drop / restart recovery (terminate worker1/2 backends)
            admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
            try:
                with admin.connect() as conn:
                    conn.execute(
                        text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :db AND pid <> pg_backend_pid()"),
                        {"db": db_name},
                    )
            finally:
                admin.dispose()

            # pool_pre_ping=True recovers seamlessly across both workers
            with W1Session() as db:
                cnt, _ = _atomic_upsert_increment(db, "login:ip:198.51.100.77", 300, datetime.now(timezone.utc))
                self.assertEqual(cnt, 2)
            with W2Session() as db:
                cnt2, _ = _atomic_upsert_increment(db, "login:ip:198.51.100.77", 300, datetime.now(timezone.utc))
                self.assertEqual(cnt2, 3)

            S265_RESULTS["postgres_multi_worker"] = {
                "pg_db": db_name,
                "workers": 2,
                "login_16_concurrent": {"allowed": 5, "blocked_429": 11, "errors": 0},
                "register_12_concurrent": {"allowed": 4, "blocked_429": 8, "errors": 0},
                "window_expiry_reset_to_1": True,
                "transaction_rollback_preserved": True,
                "connection_drop_recovery_ok": True,
            }
            db_mod.engine.dispose()
        finally:
            if worker1_eng is not None:
                worker1_eng.dispose()
            if worker2_eng is not None:
                worker2_eng.dispose()
            _drop_isolated_pg_db(base_url, db_name)


class TestStage265ConfigHygieneAndValidation(unittest.TestCase):
    """Verify .env.example, docker-compose.yml placeholders, and tightened production CORS/JWT rules."""

    def test_01_env_example_and_docker_compose_hygiene(self) -> None:
        env_txt = (ISO_BACKEND / ".env.example").read_text(encoding="utf-8")
        compose_txt = (ISO_BACKEND / "docker-compose.yml").read_text(encoding="utf-8")
        self.assertIn("DEBUG=false", env_txt)
        self.assertNotIn("DEBUG=True", env_txt)
        self.assertIn("TRUSTED_PROXY_IPS=", env_txt)
        self.assertIn("AUTH_RATE_LIMIT_ENABLED=true", env_txt)
        self.assertIn("AUTH_RATE_LIMIT_UNAVAILABLE_RETRY_SECONDS=", env_txt)
        self.assertIn("UPLOAD_CHUNK_BYTES=", env_txt)
        self.assertIn("REPLACE_WITH_MIN_32_CHAR_RANDOM_SECRET", env_txt)
        self.assertIn("REPLACE_WITH_MIN_32_CHAR_RANDOM_SECRET", compose_txt)
        self.assertNotIn("dev-secret-change-in-production", compose_txt)

    def test_02_production_rejects_placeholders_empty_wildcard_localhost_cors(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="s265_cfg_"))
        keys = ("ENVIRONMENT", "DEBUG", "JWT_SECRET", "SECRET_KEY", "ALLOWED_ORIGINS")
        bak = {k: os.environ.get(k) for k in keys}
        try:
            cfg_mod, db_mod, app_mod = load_isolated_backend_modules(
                db_url=f"sqlite:///{tmp / 'cfg.db'}",
                upload_dir=str(tmp / "uploads"),
                jwt_secret="",
            )
            os.environ["ENVIRONMENT"] = "production"
            os.environ["DEBUG"] = "false"
            os.environ["ALLOWED_ORIGINS"] = "https://app.applyflow.example"

            # Every placeholder (even >= 32 chars!) must be rejected in production and by jwt.py
            from security.jwt import create_access_token  # noqa: E402
            for bad_secret in (
                "",
                "short",
                "dev-secret-change-me",
                "dev-secret-change-in-production",
                "your-super-secret-jwt-key-change-this",
                "REPLACE_WITH_MIN_32_CHAR_RANDOM_SECRET",
            ):
                os.environ["JWT_SECRET"] = bad_secret
                with self.assertRaises(RuntimeError, msg=f"Should reject JWT_SECRET={bad_secret!r}"):
                    app_mod.validate_startup_configuration()
                if bad_secret != "short":
                    with self.assertRaises(RuntimeError, msg=f"jwt.py should reject {bad_secret!r}"):
                        create_access_token({"sub": "1"})

            # Strong secret + invalid CORS variants must all fail in production
            os.environ["JWT_SECRET"] = "k9P#mX2$qL7@vN4!wR8^zT1&bF6*yH3%cD5"
            for bad_cors in ("", "*", "http://localhost:5173", "http://127.0.0.1:3000", "not-a-valid-origin"):
                os.environ["ALLOWED_ORIGINS"] = bad_cors
                with self.assertRaises(RuntimeError, msg=f"Should reject ALLOWED_ORIGINS={bad_cors!r}"):
                    app_mod.validate_startup_configuration()

            # Valid production configuration passes
            os.environ["ALLOWED_ORIGINS"] = "https://app.applyflow.example"
            res = app_mod.validate_startup_configuration()
            self.assertTrue(res["config_valid"])

            S265_RESULTS["config_hygiene"] = {
                "env_example_debug_false": True,
                "compose_placeholder_rejected": True,
                "placeholder_prefix_rejected": True,
                "empty_cors_rejected": True,
                "wildcard_cors_rejected": True,
                "localhost_cors_rejected": True,
                "malformed_cors_rejected": True,
                "valid_prod_config_accepted": True,
            }
            db_mod.engine.dispose()
        finally:
            for k, v in bak.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            shutil.rmtree(tmp, ignore_errors=True)


def tearDownModule() -> None:
    RESULTS_OUT.write_text(json.dumps(S265_RESULTS, indent=2), encoding="utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
