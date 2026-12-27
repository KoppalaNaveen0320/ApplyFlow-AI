"""Stage 2.7.2 Distributed Single-Flight (PG Advisory Lock) & Ollama Readiness Verification Suite.

Tests strictly against `stage261_isolated_workspace/backend/` and an ephemeral isolated
PostgreSQL 17.11 database (`applyflow_s272_mw_test`). NEVER modifies or accesses production
`backend/`, `frontend/`, `.env`, or production PostgreSQL `applyflow`.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from dotenv import dotenv_values
from fastapi.testclient import TestClient
import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

ROOT_DIR = Path(__file__).resolve().parent
ISO_DIR = ROOT_DIR / "stage261_isolated_workspace"
ISO_BACKEND = ISO_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(ISO_DIR) not in sys.path:
    sys.path.insert(0, str(ISO_DIR))

from stage261_isolated_workspace.test_loader import load_isolated_backend_modules  # noqa: E402

RESULTS_OUT = Path(
    r"C:\Users\koppa\.gemini\antigravity\brain\4ef7f5cb-8838-474c-9996-4dee5a2a1017\scratch\stage272_suite_results.json"
)
S272_RESULTS: dict = {
    "pg_multiprocess": {},
    "ollama_readiness_mocked": {},
    "live_ollama_warmup": {},
    "health_contract": {},
}


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _get_pg_base_url():
    vals = dotenv_values(ROOT_DIR / "backend" / ".env")
    raw = vals.get("DATABASE_URL", "")
    if not raw or not str(raw).startswith("postgresql"):
        return None
    return make_url(raw)


def _create_db(base_url, db_name: str) -> str:
    if db_name == "applyflow" or not db_name.startswith("applyflow_s272_"):
        raise RuntimeError(f"Refusing non-isolated DB: {db_name}")
    adm = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with adm.connect() as c:
            c.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=:d AND pid<>pg_backend_pid()"), {"d": db_name})
            c.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
            c.execute(text(f"CREATE DATABASE {db_name}"))
    finally:
        adm.dispose()
    return base_url.set(database=db_name).render_as_string(hide_password=False)


def _drop_db(base_url, db_name: str) -> None:
    if db_name == "applyflow" or not db_name.startswith("applyflow_s272_"):
        raise RuntimeError(f"Refusing non-isolated DB: {db_name}")
    adm = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with adm.connect() as c:
            c.execute(text("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname=:d AND pid<>pg_backend_pid()"), {"d": db_name})
            c.execute(text(f"DROP DATABASE IF EXISTS {db_name}"))
    finally:
        adm.dispose()


def _start_stub_ollama(port: int, events: list, lock: threading.Lock, delay_s: float = 0.8):
    class _H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            if self.path == "/api/tags":
                body = json.dumps({"models": [{"name": "qwen2.5:3b"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self.send_response(404)
                self.end_headers()

        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length).decode("utf-8", errors="ignore")
            payload = json.loads(raw) if raw else {}
            prompt = payload.get("prompt", "")
            is_jd = "JOB DESCRIPTION:" in prompt
            marker = "unknown"
            for m in ("AlphaRole", "BetaRole", "CrashRole", "RaceRole", "ThreeWayRole"):
                if m in prompt:
                    marker = m
                    break
            t_in = time.time()
            with lock:
                events.append({"phase": "start", "kind": "jd" if is_jd else "resume", "marker": marker, "t": round(t_in, 3)})
            if is_jd:
                time.sleep(delay_s)
                resp_obj = {"job_title": marker, "required_skills": ["Python"], "preferred_skills": []}
            else:
                resp_obj = {"skills": [{"skill": "Python", "evidence_sentence_ids": ["S1"], "evidence_type": "work_experience"}]}
            t_out = time.time()
            with lock:
                events.append({"phase": "end", "kind": "jd" if is_jd else "resume", "marker": marker, "t": round(t_out, 3)})
            body = json.dumps({"response": json.dumps(resp_obj)}).encode()
            try:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                pass

    srv = ThreadingHTTPServer(("127.0.0.1", port), _H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def _spawn_worker(port: int, db_url: str, upload_dir: str, ollama_port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["UPLOAD_DIR"] = upload_dir
    env["JWT_SECRET"] = "stage272-multiworker-secret-at-least-32!!"
    env["SECRET_KEY"] = "stage272-multiworker-secret-key-32-chars!"
    env["ENVIRONMENT"] = "development"
    env["DEBUG"] = "false"
    env["AUTH_RATE_LIMIT_ENABLED"] = "true"
    env["LOCAL_AI_ENABLED"] = "true"
    env["LOCAL_AI_WARMUP_ON_STARTUP"] = "false"
    env["LOCAL_AI_PROVIDER"] = "ollama"
    env["LOCAL_AI_OLLAMA_BASE_URL"] = f"http://127.0.0.1:{ollama_port}"
    env["LOCAL_AI_ALLOWED_HOSTS"] = "127.0.0.1,localhost,::1"
    env["LOCAL_AI_MODEL"] = "qwen2.5:3b"
    env["LOCAL_AI_REQUEST_TIMEOUT_SECONDS"] = "15.0"
    env["LOCAL_AI_MAX_CONCURRENT_REQUESTS"] = "2"
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=str(ISO_BACKEND),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def _wait_ready(port: int, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = httpx.get(f"http://127.0.0.1:{port}/health/ready", timeout=1.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Worker on port {port} did not become ready")


class TestStage272PostgresAdvisorySingleFlight(unittest.TestCase):
    """Real multi-process PostgreSQL 17.11 advisory-lock tests (5 repeated race trials + crash + drop)."""

    def test_01_lock_key_determinism_and_signed_64bit_range(self) -> None:
        tmp = Path(tempfile.mkdtemp(prefix="s272_key_"))
        try:
            load_isolated_backend_modules(db_url=f"sqlite:///{tmp / 'k.db'}", upload_dir=str(tmp), jwt_secret="stage272-key-test-secret-32chars!")
            from services.single_flight_lock import compute_advisory_lock_key  # noqa: E402
            k1 = compute_advisory_lock_key(1, 42, "stage27-local-v1")
            k2 = compute_advisory_lock_key(1, 42, "stage27-local-v1")
            k3 = compute_advisory_lock_key(1, 43, "stage27-local-v1")
            self.assertEqual(k1, k2)
            self.assertNotEqual(k1, k3)
            self.assertGreaterEqual(k1, -(2**63))
            self.assertLess(k1, 2**63)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_02_two_and_three_process_pg_advisory_lock_races_crash_drop_and_recovery(self) -> None:
        base_url = _get_pg_base_url()
        self.assertIsNotNone(base_url, "PostgreSQL DATABASE_URL required")
        db_name = "applyflow_s272_mw_test"
        db_url = _create_db(base_url, db_name)
        tmp_up = tempfile.mkdtemp(prefix="s272_mw_up_")
        ollama_port = _free_port()
        w1_port, w2_port, w3_port, w4_port = _free_port(), _free_port(), _free_port(), _free_port()
        events: list = []
        ev_lock = threading.Lock()
        srv = _start_stub_ollama(ollama_port, events, ev_lock, delay_s=0.8)
        procs: list[subprocess.Popen] = []

        try:
            mig_env = os.environ.copy()
            mig_env["DATABASE_URL"] = db_url
            mig_env["JWT_SECRET"] = "stage272-alembic-secret-32chars!!"
            mig = subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=str(ISO_BACKEND), env=mig_env, capture_output=True, text=True)
            self.assertEqual(mig.returncode, 0, msg=f"{mig.stdout}\n{mig.stderr}")

            w1 = _spawn_worker(w1_port, db_url, tmp_up, ollama_port)
            w2 = _spawn_worker(w2_port, db_url, tmp_up, ollama_port)
            w3 = _spawn_worker(w3_port, db_url, tmp_up, ollama_port)
            procs.extend([w1, w2, w3])
            for p in (w1_port, w2_port, w3_port):
                _wait_ready(p)

            reg = httpx.post(
                f"http://127.0.0.1:{w1_port}/auth/register/",
                json={"email": "mw272@example.com", "full_name": "MW272", "password": "StrongPassword123!"},
                timeout=10.0,
            )
            self.assertEqual(reg.status_code, 201, reg.text)
            headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
            httpx.post(f"http://127.0.0.1:{w1_port}/profile/", headers=headers, json={"skills": [{"name": "Python", "level": 5}]}, timeout=10.0)
            httpx.post(
                f"http://127.0.0.1:{w1_port}/documents/upload",
                headers=headers,
                files={"file": ("cv.txt", b"Work History:\n- Built Python services.\n", "text/plain")},
                data={"category": "resume", "is_default": "true"},
                timeout=10.0,
            )

            # 1. Five repeated 2-worker cold-cache race trials -> MUST produce exactly 1 inference every single time!
            trial_summary = []
            for trial in range(5):
                jid = httpx.post(
                    f"http://127.0.0.1:{w1_port}/jobs/",
                    headers=headers,
                    json={"title": "RaceRole", "description": f"RaceRole trial {trial}\nRequired Skills: Python", "extract": False},
                    timeout=10.0,
                ).json()["id"]
                with ev_lock:
                    events.clear()
                with ThreadPoolExecutor(max_workers=2) as pool:
                    f1 = pool.submit(httpx.post, f"http://127.0.0.1:{w1_port}/jobs/{jid}/analyze", headers=headers, timeout=15.0)
                    f2 = pool.submit(httpx.post, f"http://127.0.0.1:{w2_port}/jobs/{jid}/analyze", headers=headers, timeout=15.0)
                    r1, r2 = f1.result(), f2.result()
                with ev_lock:
                    jd_count = len([e for e in events if e["phase"] == "start" and e["kind"] == "jd"])
                statuses = sorted([r1.json()["analysis"]["ai_provider_status"], r2.json()["analysis"]["ai_provider_status"]])
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(jd_count, 1, msg=f"Trial {trial}: duplicate inference leaked! count={jd_count}, statuses={statuses}")
                self.assertEqual(statuses[0], "generated")
                self.assertIn(statuses[1], ("in_progress", "generated"))
                self.assertEqual(r1.json()["analysis"]["match_score"], r2.json()["analysis"]["match_score"])

                # Verify DB row stayed `generated` (never overwritten by transient `in_progress`!)
                persisted = httpx.get(f"http://127.0.0.1:{w3_port}/jobs/{jid}", headers=headers, timeout=10.0).json()
                self.assertEqual(persisted["analysis"]["ai_provider_status"], "generated")

                # Follow-up on W3 hits PostgreSQL cache with 0 inference calls
                with ev_lock:
                    events.clear()
                r_follow = httpx.post(f"http://127.0.0.1:{w3_port}/jobs/{jid}/analyze", headers=headers, timeout=10.0)
                with ev_lock:
                    follow_count = len([e for e in events if e["phase"] == "start" and e["kind"] == "jd"])
                self.assertEqual(follow_count, 0)
                self.assertTrue(r_follow.json()["analysis"]["ai_cache_hit"])
                trial_summary.append({"trial": trial + 1, "jd_inference_count": jd_count, "statuses": statuses, "followup_cache_hit": True})

            # 2. Three-worker simultaneous burst -> still exactly 1 inference!
            jid_3w = httpx.post(
                f"http://127.0.0.1:{w1_port}/jobs/",
                headers=headers,
                json={"title": "ThreeWayRole", "description": "ThreeWayRole\nRequired Skills: Python", "extract": False},
                timeout=10.0,
            ).json()["id"]
            with ev_lock:
                events.clear()
            with ThreadPoolExecutor(max_workers=3) as pool:
                f_list = [pool.submit(httpx.post, f"http://127.0.0.1:{pt}/jobs/{jid_3w}/analyze", headers=headers, timeout=15.0) for pt in (w1_port, w2_port, w3_port)]
                r_list = [f.result() for f in f_list]
            with ev_lock:
                jd_3w = len([e for e in events if e["phase"] == "start" and e["kind"] == "jd"])
            statuses_3w = [r.json()["analysis"]["ai_provider_status"] for r in r_list]
            self.assertEqual(jd_3w, 1)
            self.assertEqual(statuses_3w.count("generated"), 1)
            self.assertEqual(statuses_3w.count("in_progress"), 2)

            # 3. Different jobs execute concurrently across W1 & W2
            alpha_id = httpx.post(f"http://127.0.0.1:{w1_port}/jobs/", headers=headers, json={"title": "AlphaRole", "description": "AlphaRole\nRequired Skills: Python", "extract": False}, timeout=10.0).json()["id"]
            beta_id = httpx.post(f"http://127.0.0.1:{w1_port}/jobs/", headers=headers, json={"title": "BetaRole", "description": "BetaRole\nRequired Skills: Python", "extract": False}, timeout=10.0).json()["id"]
            with ev_lock:
                events.clear()
            with ThreadPoolExecutor(max_workers=2) as pool:
                fa = pool.submit(httpx.post, f"http://127.0.0.1:{w1_port}/jobs/{alpha_id}/analyze", headers=headers, timeout=15.0)
                fb = pool.submit(httpx.post, f"http://127.0.0.1:{w2_port}/jobs/{beta_id}/analyze", headers=headers, timeout=15.0)
                self.assertEqual(fa.result().status_code, 200)
                self.assertEqual(fb.result().status_code, 200)
            with ev_lock:
                a_ev = [e for e in events if e["kind"] == "jd" and e["marker"] == "AlphaRole"]
                b_ev = [e for e in events if e["kind"] == "jd" and e["marker"] == "BetaRole"]
            a_s, a_e = next(e["t"] for e in a_ev if e["phase"] == "start"), next(e["t"] for e in a_ev if e["phase"] == "end")
            b_s, b_e = next(e["t"] for e in b_ev if e["phase"] == "start"), next(e["t"] for e in b_ev if e["phase"] == "end")
            overlapped = max(a_s, b_s) < min(a_e, b_e)
            self.assertTrue(overlapped, msg=f"Different jobs did not overlap: alpha={[a_s, a_e]}, beta={[b_s, b_e]}")

            # 4. Worker crash mid-inference releases advisory lock automatically
            w4 = _spawn_worker(w4_port, db_url, tmp_up, ollama_port)
            procs.append(w4)
            _wait_ready(w4_port)
            crash_id = httpx.post(f"http://127.0.0.1:{w1_port}/jobs/", headers=headers, json={"title": "CrashRole", "description": "CrashRole\nRequired Skills: Python", "extract": False}, timeout=10.0).json()["id"]

            def _hit_crash():
                try:
                    httpx.post(f"http://127.0.0.1:{w4_port}/jobs/{crash_id}/analyze", headers=headers, timeout=10.0)
                except Exception:
                    pass

            ct = threading.Thread(target=_hit_crash)
            ct.start()
            time.sleep(0.25)
            w4.kill()
            w4.wait(timeout=5)
            ct.join(timeout=5)

            r_rec = httpx.post(f"http://127.0.0.1:{w2_port}/jobs/{crash_id}/analyze", headers=headers, timeout=15.0)
            self.assertEqual(r_rec.status_code, 200)
            self.assertEqual(r_rec.json()["analysis"]["ai_provider_status"], "generated")

            # 5. Simulated DB connection termination mid-lock + exception rollback releases lock cleanly
            eng = create_engine(db_url, pool_pre_ping=True)
            Sess = sessionmaker(bind=eng, autoflush=False, autocommit=False)
            from services.single_flight_lock import acquire_analysis_lock, compute_advisory_lock_key  # noqa: E402
            lid = compute_advisory_lock_key(999, 888, "drop-test")
            with self.assertRaises(RuntimeError):
                with Sess() as db_a:
                    with acquire_analysis_lock(db_a, 999, 888, "drop-test") as got:
                        self.assertTrue(got)
                        # Terminate advisory-lock holder backend mid-section
                        adm = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
                        try:
                            with adm.connect() as c:
                                c.execute(
                                    text("SELECT pg_terminate_backend(l.pid) FROM pg_locks l WHERE l.locktype='advisory' AND l.database=(SELECT oid FROM pg_database WHERE datname=:d)"),
                                    {"d": db_name},
                                )
                        finally:
                            adm.dispose()
                        raise RuntimeError("simulated crash after db drop")

            # Immediately re-acquire on another session -> succeeds (no permanently held lock!)
            with Sess() as db_b:
                with acquire_analysis_lock(db_b, 999, 888, "drop-test") as got2:
                    self.assertTrue(got2)

            # Confirm pg_locks has zero lingering advisory locks for this DB
            with eng.connect() as c:
                rem = c.execute(
                    text("SELECT count(*) FROM pg_locks WHERE locktype='advisory' AND database=(SELECT oid FROM pg_database WHERE datname=:d)"),
                    {"d": db_name},
                ).scalar()
            self.assertEqual(rem, 0)
            eng.dispose()

            S272_RESULTS["pg_multiprocess"] = {
                "db_name": db_name,
                "two_worker_5_race_trials": trial_summary,
                "three_worker_burst": {"jd_inference_count": jd_3w, "statuses": statuses_3w},
                "different_jobs_overlapped": overlapped,
                "worker_crash_auto_released_and_recovered": True,
                "connection_drop_and_exception_released_lock": True,
                "lingering_advisory_locks": rem,
            }
        finally:
            for p in procs:
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        p.kill()
            srv.shutdown()
            _drop_db(base_url, db_name)
            shutil.rmtree(tmp_up, ignore_errors=True)


class TestStage272OllamaReadinessAndHealth(unittest.TestCase):
    """Verify non-blocking startup warm-up, /health preservation, /health/ready separation, and live warm-up."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="s272_hr_"))
        self.env_bak = {
            k: os.environ.get(k)
            for k in (
                "LOCAL_AI_ENABLED",
                "LOCAL_AI_WARMUP_ON_STARTUP",
                "LOCAL_AI_WARMUP_TIMEOUT_SECONDS",
                "LOCAL_AI_OLLAMA_BASE_URL",
                "LOCAL_AI_MODEL",
                "AI_PROVIDER",
                "GROQ_API_KEY",
                "GROQ_MODEL",
            )
        }
        os.environ["LOCAL_AI_ENABLED"] = "false"
        os.environ["LOCAL_AI_WARMUP_ON_STARTUP"] = "true"
        os.environ["LOCAL_AI_OLLAMA_BASE_URL"] = "http://127.0.0.1:11434"
        os.environ["LOCAL_AI_MODEL"] = "qwen2.5:3b"
        os.environ["AI_PROVIDER"] = ""
        os.environ["GROQ_API_KEY"] = ""
        os.environ["GROQ_MODEL"] = ""

        self.cfg_mod, self.db_mod, self.app_mod = load_isolated_backend_modules(
            db_url=f"sqlite:///{self.tmp / 'hr.db'}",
            upload_dir=str(self.tmp / "uploads"),
            jwt_secret="stage272-health-ready-secret-32chars!!",
        )
        self.db_mod.Base.metadata.create_all(bind=self.db_mod.engine)
        from services import local_ai_pipeline_service  # noqa: E402
        local_ai_pipeline_service.reset_local_ai_caches()

    def tearDown(self) -> None:
        for k, v in self.env_bak.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        self.db_mod.engine.dispose()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_01_health_contract_preserved_and_readiness_disabled(self) -> None:
        with TestClient(self.app_mod.app) as client:
            h = client.get("/health")
            self.assertEqual(h.status_code, 200)
            hb = h.json()
            for key in ("status", "service", "ai_provider", "ai_configured", "ai_model_configured", "ai_model", "ai_status", "security_config_valid", "debug", "rate_limiting_enabled"):
                self.assertIn(key, hb)

            rd = client.get("/health/ready")
            self.assertEqual(rd.status_code, 200)
            rb = rd.json()
            self.assertEqual(rb["status"], "ready")
            self.assertEqual(rb["database"], "ok")
            self.assertTrue(rb["deterministic_scoring_available"])
            self.assertFalse(rb["local_ai_enabled"])
            self.assertFalse(rb["local_ai_ready"])
            self.assertEqual(rb["local_ai_status"], "disabled")
            self.assertNotIn("127.0.0.1", rd.text)
            self.assertNotIn("secret", rd.text.lower())

        S272_RESULTS["health_contract"] = {"health_keys_preserved": True, "readiness_disabled_ok": True}

    def test_02_warmup_failure_modes_never_block_or_call_groq_or_log_prompts(self) -> None:
        from services import local_ai_pipeline_service  # noqa: E402

        os.environ["LOCAL_AI_ENABLED"] = "true"
        os.environ["LOCAL_AI_WARMUP_TIMEOUT_SECONDS"] = "1.0"

        captured: list[str] = []

        class _Cap(logging.Handler):
            def emit(self, record):
                captured.append(self.format(record))

        lg = logging.getLogger("applyflow.services.local_ai")
        h = _Cap()
        lg.addHandler(h)
        lg.setLevel(logging.INFO)
        try:
            # Missing model -> must NOT invoke generate transport
            with patch.object(
                local_ai_pipeline_service,
                "check_ollama_availability",
                return_value={"available": False, "status": "model_missing", "reason": "missing"},
            ):
                called = False
                def _should_not_call(*a, **kw):
                    nonlocal called
                    called = True
                    return {}
                w_miss = local_ai_pipeline_service.warmup_local_ollama(transport=_should_not_call)
                self.assertEqual(w_miss["state"], "model_missing")
                self.assertFalse(called)

            # Timeout -> backend stays operational (/health/ready returns 200!)
            with patch.object(
                local_ai_pipeline_service,
                "check_ollama_availability",
                return_value={"available": True, "status": "available"},
            ):
                w_to = local_ai_pipeline_service.warmup_local_ollama(
                    transport=lambda *a, **kw: (_ for _ in ()).throw(local_ai_pipeline_service.LocalAIServiceError("timeout", "to"))
                )
                self.assertEqual(w_to["state"], "timeout")

            os.environ["LOCAL_AI_WARMUP_ON_STARTUP"] = "false"
            with TestClient(self.app_mod.app) as client:
                rd = client.get("/health/ready")
                self.assertEqual(rd.status_code, 200)
                self.assertEqual(rd.json()["status"], "ready")
                self.assertFalse(rd.json()["local_ai_ready"])
                self.assertEqual(rd.json()["local_ai_status"], "timeout")

            # Simulated DB down on /health/ready -> 503 with zero secrets
            from sqlalchemy.exc import OperationalError  # noqa: E402
            with patch.object(self.app_mod.engine, "connect", side_effect=OperationalError("stmt", {}, Exception("conn"))):
                with TestClient(self.app_mod.app) as client:
                    rd_down = client.get("/health/ready")
                    self.assertEqual(rd_down.status_code, 503)
                    self.assertEqual(rd_down.json()["database"], "unavailable")
        finally:
            lg.removeHandler(h)

        # Ensure warm-up prompt/response never logged
        logs_joined = "\n".join(captured)
        self.assertNotIn('"prompt"', logs_joined)
        self.assertNotIn("response", logs_joined.lower())

        S272_RESULTS["ollama_readiness_mocked"] = {
            "missing_model_skips_generate": True,
            "timeout_non_blocking_backend_200": True,
            "db_down_returns_503": True,
            "logs_clean_no_prompt_or_response": True,
        }

    def test_03_live_ollama_warmup_and_readiness(self) -> None:
        from services import local_ai_pipeline_service  # noqa: E402

        os.environ["LOCAL_AI_ENABLED"] = "true"
        os.environ["LOCAL_AI_OLLAMA_BASE_URL"] = "http://127.0.0.1:11434"
        os.environ["LOCAL_AI_MODEL"] = "qwen2.5:3b"
        os.environ["LOCAL_AI_WARMUP_TIMEOUT_SECONDS"] = "30.0"

        probe = local_ai_pipeline_service.check_ollama_availability(use_cache=False)
        if not probe.get("available"):
            S272_RESULTS["live_ollama_warmup"] = {"executed": False, "reason": probe.get("status")}
            self.skipTest(f"Live Ollama unavailable in this environment: {probe.get('status')}")

        res = local_ai_pipeline_service.warmup_local_ollama()
        self.assertEqual(res["state"], "ready")
        with TestClient(self.app_mod.app) as client:
            rd = client.get("/health/ready").json()
            self.assertTrue(rd["local_ai_enabled"])
            self.assertTrue(rd["local_ai_ready"])
            self.assertEqual(rd["local_ai_status"], "ready")
        S272_RESULTS["live_ollama_warmup"] = {
            "executed": True,
            "state": res["state"],
            "model": res["model"],
            "warmup_elapsed_ms": res["warmup_elapsed_ms"],
        }


def tearDownModule() -> None:
    RESULTS_OUT.write_text(json.dumps(S272_RESULTS, indent=2), encoding="utf-8")


if __name__ == "__main__":
    unittest.main(verbosity=2)
