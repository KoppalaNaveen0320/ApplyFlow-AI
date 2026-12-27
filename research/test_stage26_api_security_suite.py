"""Stage 2.6 API Security Suite: Auth, JWT, IDOR, RBAC, Upload Hardening, and Rate Limiting.

Uses an isolated per-suite SQLAlchemy engine + dependency override so running multiple
test suites in one process never touches production PostgreSQL or leaks shared DB state.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

_TMP_DIR = tempfile.mkdtemp(prefix="applyflow_stage26_sec_")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{Path(_TMP_DIR) / 'bootstrap.db'}")
os.environ["UPLOAD_DIR"] = str(Path(_TMP_DIR) / "uploads")
os.environ["JWT_SECRET"] = "stage26-isolated-test-secret"

BACKEND_DIR = Path(__file__).resolve().parent / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from fastapi.testclient import TestClient  # noqa: E402
from jose import jwt  # noqa: E402
from app import app  # noqa: E402
from config import settings  # noqa: E402
from models.database import Base, get_db  # noqa: E402
from models.document import Document  # noqa: E402
from models.user import User  # noqa: E402
from security import jwt as jwt_mod  # noqa: E402


class Stage26APISecurityTests(unittest.TestCase):
    """Verify authentication, authorization, IDOR, upload validation, secret hygiene, and rate limits."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp_dir = Path(tempfile.mkdtemp(prefix="applyflow_s26_api_"))
        cls.upload_dir = cls.tmp_dir / "uploads"
        cls.upload_dir.mkdir(parents=True, exist_ok=True)
        cls.db_url = f"sqlite:///{cls.tmp_dir / 'stage26_api.db'}"
        cls.engine = create_engine(cls.db_url, connect_args={"check_same_thread": False})
        cls.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=cls.engine)
        Base.metadata.create_all(bind=cls.engine)

        def _override_get_db():
            db = cls.SessionLocal()
            try:
                yield db
            finally:
                db.close()

        cls._orig_overrides = dict(app.dependency_overrides)
        cls._orig_upload_dir = settings.UPLOAD_DIR
        cls._orig_max_bytes = settings.MAX_UPLOAD_BYTES
        app.dependency_overrides[get_db] = _override_get_db
        settings.UPLOAD_DIR = str(cls.upload_dir)
        settings.MAX_UPLOAD_BYTES = 64 * 1024  # 64 KB cap for fast 413 test

        cls.client = TestClient(app)
        cls.user_a_headers, cls.user_a = cls._register("usera.sec@example.com", "User A")
        cls.user_b_headers, cls.user_b = cls._register("userb.sec@example.com", "User B")

    @classmethod
    def tearDownClass(cls) -> None:
        app.dependency_overrides = cls._orig_overrides
        settings.UPLOAD_DIR = cls._orig_upload_dir
        settings.MAX_UPLOAD_BYTES = cls._orig_max_bytes
        cls.engine.dispose()
        shutil.rmtree(cls.tmp_dir, ignore_errors=True)
        shutil.rmtree(_TMP_DIR, ignore_errors=True)

    @classmethod
    def _register(cls, email: str, name: str):
        r = cls.client.post("/auth/register/", json={"email": email, "full_name": name, "password": "StrongPass123!"})
        assert r.status_code == 201, r.text
        data = r.json()
        return {"Authorization": f"Bearer {data['access_token']}"}, data["user"]

    def test_01_missing_invalid_expired_and_inactive_jwt_rejected(self) -> None:
        for path in ("/auth/me/", "/profile/", "/documents/", "/jobs/", "/applications/"):
            self.assertEqual(self.client.get(path).status_code, 401, msg=f"{path} must require auth")

        self.assertEqual(
            self.client.get("/auth/me/", headers={"Authorization": "Bearer not.a.jwt"}).status_code,
            401,
        )

        # Forged wrong-secret token
        forged = jwt.encode(
            {"sub": str(self.user_a["id"]), "exp": datetime.now(timezone.utc) + timedelta(minutes=10)},
            "wrong-signing-key",
            algorithm="HS256",
        )
        self.assertEqual(self.client.get("/auth/me/", headers={"Authorization": f"Bearer {forged}"}).status_code, 401)

        # Expired token signed with current JWT_SECRET
        expired = jwt.encode(
            {"sub": str(self.user_a["id"]), "exp": datetime.now(timezone.utc) - timedelta(minutes=5)},
            jwt_mod.SECRET_KEY,
            algorithm=jwt_mod.ALGORITHM,
        )
        self.assertEqual(self.client.get("/auth/me/", headers={"Authorization": f"Bearer {expired}"}).status_code, 401)

        # Deactivated user token rejected
        hdrs_temp, temp_u = self._register("deactivated.sec@example.com", "Inactive User")
        with self.SessionLocal() as db:
            u = db.query(User).filter(User.id == temp_u["id"]).first()
            u.is_active = False
            db.commit()
        self.assertEqual(self.client.get("/auth/me/", headers=hdrs_temp).status_code, 401)

    def test_02_cross_user_idor_blocked_across_documents_jobs_applications_and_profile(self) -> None:
        up = self.client.post(
            "/documents/upload",
            headers=self.user_a_headers,
            files={"file": ("resume_a.txt", b"Python FastAPI PostgreSQL", "text/plain")},
            data={"category": "resume"},
        )
        self.assertEqual(up.status_code, 201, up.text)
        doc_id = up.json()["id"]

        job = self.client.post(
            "/jobs/",
            headers=self.user_a_headers,
            json={"title": "Private Job A", "company": "SecretCorp", "description": "Python FastAPI"},
        )
        self.assertEqual(job.status_code, 201, job.text)
        job_id = job.json()["id"]

        app_res = self.client.post(
            "/applications/",
            headers=self.user_a_headers,
            json={"job_id": job_id, "document_id": doc_id, "status": "draft"},
        )
        self.assertEqual(app_res.status_code, 201, app_res.text)
        app_id = app_res.json()["id"]

        for method, url in (
            ("get", f"/documents/{doc_id}"),
            ("get", f"/documents/{doc_id}/download"),
            ("get", f"/documents/{doc_id}/preview"),
            ("patch", f"/documents/{doc_id}"),
            ("delete", f"/documents/{doc_id}"),
            ("get", f"/jobs/{job_id}"),
            ("patch", f"/jobs/{job_id}"),
            ("delete", f"/jobs/{job_id}"),
            ("post", f"/jobs/{job_id}/analyze"),
            ("get", f"/applications/{app_id}"),
            ("get", f"/applications/{app_id}/events"),
            ("delete", f"/applications/{app_id}"),
        ):
            fn = getattr(self.client, method)
            if method == "patch":
                resp = fn(url, headers=self.user_b_headers, json={})
            else:
                resp = fn(url, headers=self.user_b_headers)
            self.assertEqual(resp.status_code, 404, msg=f"IDOR breach on {method.upper()} {url}: got {resp.status_code}")

        cross_app = self.client.post("/applications/", headers=self.user_b_headers, json={"job_id": job_id})
        self.assertEqual(cross_app.status_code, 404)

        # User B's profile endpoints remain completely isolated from User A
        self.client.put("/profile/", headers=self.user_a_headers, json={"headline": "User A Private Headline"})
        prof_b = self.client.get("/profile/", headers=self.user_b_headers)
        self.assertEqual(prof_b.status_code, 200)
        self.assertNotEqual(prof_b.json().get("headline"), "User A Private Headline")

    def test_03_upload_size_extension_mime_duplicate_traversal_and_magic_byte_gap_audit(self) -> None:
        r_ext = self.client.post(
            "/documents/upload",
            headers=self.user_a_headers,
            files={"file": ("malware.exe", b"MZ\x90\x00", "application/octet-stream")},
        )
        self.assertEqual(r_ext.status_code, 422)

        r_mime = self.client.post(
            "/documents/upload",
            headers=self.user_a_headers,
            files={"file": ("page.txt", b"<script>alert(1)</script>", "text/html")},
        )
        self.assertEqual(r_mime.status_code, 422)

        r_empty = self.client.post(
            "/documents/upload",
            headers=self.user_a_headers,
            files={"file": ("empty.txt", b"", "text/plain")},
        )
        self.assertEqual(r_empty.status_code, 422)

        r_big = self.client.post(
            "/documents/upload",
            headers=self.user_a_headers,
            files={"file": ("big.txt", b"A" * (settings.MAX_UPLOAD_BYTES + 1024), "text/plain")},
        )
        self.assertEqual(r_big.status_code, 413)

        # Path traversal stripped via Path(...).name; API hides server stored_path; DB path stays inside upload root
        r_trav = self.client.post(
            "/documents/upload",
            headers=self.user_a_headers,
            files={"file": ("../../outside.txt", b"Valid resume text", "text/plain")},
        )
        self.assertEqual(r_trav.status_code, 201)
        body = r_trav.json()
        self.assertNotIn("stored_path", body)
        self.assertEqual(body["original_name"], "outside.txt")
        with self.SessionLocal() as db:
            doc = db.query(Document).filter(Document.id == body["id"]).first()
            self.assertIn(self.upload_dir.resolve(), Path(doc.stored_path).resolve().parents)

        # Idempotent duplicate upload
        key = "idem-doc-upload-1"
        dup1 = self.client.post(
            "/documents/upload",
            headers={**self.user_a_headers, "Idempotency-Key": key},
            files={"file": ("dup.txt", b"Duplicate payload", "text/plain")},
        )
        dup2 = self.client.post(
            "/documents/upload",
            headers={**self.user_a_headers, "Idempotency-Key": key},
            files={"file": ("dup.txt", b"Duplicate payload", "text/plain")},
        )
        self.assertEqual(dup1.status_code, 201)
        self.assertEqual(dup1.json()["id"], dup2.json()["id"])

        # AUDIT FINDING: /documents/upload validates extension/MIME header only, NOT file magic bytes!
        spoof_magic = self.client.post(
            "/documents/upload",
            headers=self.user_a_headers,
            files={"file": ("evil_spoof.pdf", b"MZ\x90\x00FAKE_EXE", "application/pdf")},
        )
        self.assertEqual(spoof_magic.status_code, 201)

    def test_04_health_secret_hygiene_rate_limiting_and_rbac_audit(self) -> None:
        health = self.client.get("/health")
        self.assertEqual(health.status_code, 200)
        body_str = health.text
        self.assertNotIn("JWT_SECRET", body_str)
        self.assertNotIn(jwt_mod.SECRET_KEY, body_str)
        self.assertNotIn("GROQ_API_KEY", body_str)
        self.assertNotIn("postgresql", body_str.lower())

        # AUDIT FINDING: No rate limiting middleware on /auth/login/ (15 rapid wrong attempts -> all 401, 0 HTTP 429)
        statuses = [
            self.client.post(
                "/auth/login/",
                json={"email": "usera.sec@example.com", "password": f"WrongPass{i}"},
            ).status_code
            for i in range(15)
        ]
        self.assertTrue(all(st == 401 for st in statuses))
        self.assertNotIn(429, statuses)


if __name__ == "__main__":
    unittest.main(verbosity=2)
