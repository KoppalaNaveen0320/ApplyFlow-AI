"""Stage 2.6 Reliability Suite: DB Failure/Rollback, Recovery, Duplicate Safety, & AI Fault Tolerance."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

_TMP_DIR = tempfile.mkdtemp(prefix="applyflow_stage26_rel_")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP_DIR) / 'bootstrap_rel.db'}")
os.environ["UPLOAD_DIR"] = str(Path(_TMP_DIR) / "uploads")
os.environ["JWT_SECRET"] = "stage26-rel-test-secret"

BACKEND_DIR = Path(__file__).resolve().parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from app import app  # noqa: E402
from config import settings  # noqa: E402
from models.database import Base, get_db  # noqa: E402
from test_local_ai_pipeline import (  # noqa: E402
    PipelineError,
    run_stage251_local_ai_job_matching_pipeline,
)


class Stage26ReliabilityTests(unittest.TestCase):
    """Verify DB failure handling, transaction rollbacks, concurrency, recovery, and AI resilience."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = Path(tempfile.mkdtemp(prefix="applyflow_s26_rel_"))
        cls.upload_dir = cls.tmp_dir / "uploads"
        cls.upload_dir.mkdir(parents=True, exist_ok=True)
        cls.db_url = f"sqlite:///{cls.tmp_dir / 'stage26_rel.db'}"
        cls.engine = create_engine(cls.db_url, connect_args={"check_same_thread": False})
        cls.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=cls.engine)
        Base.metadata.create_all(bind=cls.engine)

        def _override_get_db():
            db = cls.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        cls._default_db_override = staticmethod(_override_get_db)
        cls._orig_overrides = dict(app.dependency_overrides)
        cls._orig_upload_dir = settings.UPLOAD_DIR
        app.dependency_overrides[get_db] = _override_get_db
        settings.UPLOAD_DIR = str(cls.upload_dir)

        cls.client = TestClient(app, raise_server_exceptions=False)
        reg = cls.client.post(
            "/auth/register/",
            json={"email": "rel.tester@example.com", "full_name": "Rel Tester", "password": "StrongPass123!"},
        )
        assert reg.status_code == 201, reg.text
        cls.headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    @classmethod
    def tearDownClass(cls) -> None:
        app.dependency_overrides = cls._orig_overrides
        settings.UPLOAD_DIR = cls._orig_upload_dir
        cls.engine.dispose()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)
        shutil.rmtree(_TMP_DIR, ignore_errors=True)

    def test_01_db_operational_error_returns_503_and_recovers_cleanly(self) -> None:
        def _broken_db():
            raise OperationalError("SELECT 1", {}, Exception("PostgreSQL connection refused"))

        app.dependency_overrides[get_db] = _broken_db
        try:
            res = self.client.get("/jobs/", headers=self.headers)
            self.assertEqual(res.status_code, 503)
            self.assertIn("Database connection failed", res.json().get("detail", ""))
        finally:
            app.dependency_overrides[get_db] = Stage26ReliabilityTests._default_db_override

        ok_res = self.client.get("/jobs/", headers=self.headers)
        self.assertEqual(ok_res.status_code, 200)

    def test_02_upload_rollback_cleans_orphan_file_on_db_commit_failure(self) -> None:
        before_files = {p for p in self.upload_dir.rglob("*") if p.is_file()}
        with patch.object(Session, "commit", side_effect=OperationalError("COMMIT", {}, Exception("Disk/DB error"))):
            res = self.client.post(
                "/documents/upload",
                headers=self.headers,
                files={"file": ("rollback_test.txt", b"Resume rollback test content", "text/plain")},
            )
            self.assertEqual(res.status_code, 503)

        after_files = {p for p in self.upload_dir.rglob("*") if p.is_file()}
        self.assertEqual(len(after_files - before_files), 0, msg="Failed upload transaction left orphan file behind")

    def test_03_duplicate_job_submission_and_invalid_payloads_never_corrupt_state(self) -> None:
        url1 = "https://jobs.example.com/roles/backend-1?utm_source=linkedin"
        url2 = "https://www.jobs.example.com/roles/backend-1/?utm_medium=email"

        with patch(
            "routes.jobs._extract_job_metadata",
            return_value={
                "url_status": "accessible",
                "extraction_status": "extracted",
                "title": "Backend Engineer",
                "company": "Acme",
                "location": "Remote",
                "description": "Python FastAPI",
            },
        ):
            r1 = self.client.post("/jobs/", headers=self.headers, json={"url": url1})
            r2 = self.client.post("/jobs/", headers=self.headers, json={"url": url2})
        self.assertEqual(r1.status_code, 201)
        self.assertEqual(r2.status_code, 409)  # Duplicate normalized URL safely rejected
        jobs_list = self.client.get("/jobs/", headers=self.headers).json()
        self.assertEqual(sum(1 for j in jobs_list if j.get("id") == r1.json()["id"]), 1)

        bad = self.client.post("/jobs/", headers=self.headers, json={"url": "not-a-valid-url-at-all"})
        self.assertEqual(bad.status_code, 422)

    def test_04_concurrent_api_requests_succeed_without_race_errors(self) -> None:
        def _worker(i: int):
            r_me = self.client.get("/auth/me/", headers=self.headers)
            r_job = self.client.post(
                "/jobs/",
                headers=self.headers,
                json={"title": f"Concurrent Role {i}", "company": "ParallelCo", "description": "Python SQL Docker"},
            )
            return r_me.status_code, r_job.status_code

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_worker, range(8)))
        for st_me, st_job in results:
            self.assertEqual(st_me, 200)
            self.assertEqual(st_job, 201)

    def test_05_ollama_unavailable_timeout_and_malformed_json_do_not_fabricate_results(self) -> None:
        resume = "Experience: Built REST APIs with Python and FastAPI."
        jd = "Backend Dev\nRequired: Python, FastAPI."

        res_unavail = run_stage251_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=lambda u, p, t: (_ for _ in ()).throw(PipelineError("ERROR_OLLAMA_UNAVAILABLE", "Connection refused")),
        )
        self.assertEqual(res_unavail["pipeline_status"], "ERROR_OLLAMA_UNAVAILABLE")
        self.assertEqual(res_unavail["skill_matching"], {})

        res_timeout = run_stage251_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=lambda u, p, t: (_ for _ in ()).throw(PipelineError("ERROR_OLLAMA_TIMEOUT", "Timed out")),
        )
        self.assertEqual(res_timeout["pipeline_status"], "ERROR_OLLAMA_TIMEOUT")
        self.assertEqual(res_timeout["skill_matching"], {})

        res_bad_json = run_stage251_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=lambda u, p, t: {"response": "{bad json: missing quote"},
        )
        self.assertEqual(res_bad_json["pipeline_status"], "ERROR_INVALID_LLM_JSON")
        self.assertEqual(res_bad_json["skill_matching"], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
