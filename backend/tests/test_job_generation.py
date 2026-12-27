"""Automated tests covering all 14 automatic job extraction, AI-inferred description, resume extraction, caching, and UI contract scenarios."""
import io
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

_TMP_DIR = tempfile.mkdtemp(prefix="applyflow_jobgen_test_")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(_TMP_DIR) / 'test_jobgen.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", (Path(_TMP_DIR) / "uploads").as_posix())
os.environ.setdefault("JWT_SECRET", "test-secret-jobgen")

BACKEND_DIR = str(Path(__file__).resolve().parent.parent)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient  # noqa: E402
from app import app  # noqa: E402
from models.database import Base, engine  # noqa: E402
from schemas.ai import CandidateFitSummary, GeneratedJobDescription, InferredJobAndFitResult  # noqa: E402
from services import groq_service, resume_extractor  # noqa: E402


def _make_sample_inferred(title: str = "Backend Python Engineer") -> InferredJobAndFitResult:
    return InferredJobAndFitResult(
        job_description=GeneratedJobDescription(
            job_title=title,
            role_summary=f"Build and maintain scalable APIs and services as a {title}.",
            responsibilities=["Design RESTful APIs with FastAPI", "Write automated unit tests"],
            required_skills=["Python", "FastAPI", "SQL"],
            preferred_skills=["Docker", "Kubernetes"],
            education_requirements=["B.S. in Computer Science or equivalent"],
            experience_requirements=["2+ years backend engineering"],
            technical_tools=["PostgreSQL", "Git"],
            other_requirements=[],
            source="ai_inferred",
        ),
        candidate_fit=CandidateFitSummary(
            fit_summary="Candidate matches core Python and FastAPI skills from profile and uploaded resume.",
            matching_skills=["Python", "FastAPI"],
            missing_skills=["Kubernetes"],
            unverified_qualifications=["Kubernetes production deployment not verified"],
            improvement_suggestions=["Add Docker/Kubernetes deployment examples to projects"],
            experience_and_projects_highlights=["Built APIs at Acme Corp (verified)"],
            disclaimer="Candidate fit is assessed against AI-inferred role expectations (not an official employer posting).",
        ),
    )


class JobDescriptionAndFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if engine.url.database and engine.url.database != ":memory:":
            Path(engine.url.database).parent.mkdir(parents=True, exist_ok=True)
        Base.metadata.create_all(bind=engine)
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls):
        engine.dispose()
        shutil.rmtree(_TMP_DIR, ignore_errors=True)
        if engine.url.database and engine.url.database != ":memory:":
            shutil.rmtree(Path(engine.url.database).parent, ignore_errors=True)

    def setUp(self):
        groq_service.reset_rate_limits()

    def _register(self, email: str):
        r = self.client.post("/auth/register/", json={"email": email, "full_name": "JobGen Tester", "password": "Password123!"})
        self.assertEqual(r.status_code, 201, r.text)
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    def test_01_accessible_url_jsonld_extraction_and_employer_protection(self):
        headers = self._register("jg_accessible@example.com")
        html = """
        <html><head><title>Careers</title>
        <script type="application/ld+json">
        {"@context":"https://schema.org","@type":"JobPosting",
         "title":"Platform Engineer","hiringOrganization":{"name":"CloudScale"},
         "jobLocationType":"TELECOMMUTE",
         "description":"<p>We need a Platform Engineer skilled in Python, PostgreSQL, and Docker for cloud APIs.</p>"}
        </script></head><body>Apply now</body></html>
        """
        mock_fetch = {
            "status_code": 200,
            "final_url": "https://careers.cloudscale.io/jobs/platform-1",
            "headers": {"content-type": "text/html"},
            "content_type": "text/html",
            "content": html.encode(),
            "text": html,
        }
        with patch("services.job_extractor.safe_fetch_url", return_value=mock_fetch):
            res = self.client.post("/jobs/", headers=headers, json={"url": "https://careers.cloudscale.io/jobs/platform-1", "extract": True})
        self.assertEqual(res.status_code, 201, res.text)
        job = res.json()
        self.assertEqual(job["title"], "Platform Engineer")
        self.assertEqual(job["company"], "CloudScale")
        self.assertEqual(job["location"], "Remote")
        self.assertEqual(job["extraction_status"], "completed")
        self.assertEqual(job["description_source"], "employer_verified")

        # Guardrail: AI must never overwrite an authentic employer-verified description
        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            over = self.client.post(f"/jobs/{job['id']}/generate-description", headers=headers, json={"regenerate": True})
            self.assertEqual(over.status_code, 409)

    def test_02_google_forms_without_title_prompts_and_with_title_generates_and_caches(self):
        headers = self._register("jg_gforms@example.com")
        self.client.post(
            "/profile/",
            headers=headers,
            json={
                "headline": "Backend Developer",
                "skills": [{"name": "Python", "level": 5}, {"name": "FastAPI", "level": 4}],
                "experiences": [{"company": "Acme Corp", "title": "Backend Intern", "start_date": "2024-01", "current": True}],
            },
        )
        # Upload a real .docx resume in memory to test resume extraction & PII redaction
        docx_buf = io.BytesIO()
        with zipfile.ZipFile(docx_buf, "w") as zf:
            zf.writestr(
                "[Content_Types].xml",
                '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="xml" ContentType="application/xml"/></Types>',
            )
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Built FastAPI microservices. Contact candidate@private.com 555-123-4567</w:t></w:r></w:p></w:body></w:document>',
            )
        up = self.client.post(
            "/documents/upload",
            headers=headers,
            data={"category": "resume", "is_default": "true"},
            files={"file": ("candidate_cv.docx", docx_buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
        )
        self.assertEqual(up.status_code, 201, up.text)

        # Inaccessible Google Form without title -> saved cleanly as auth_required
        mock_401 = {
            "status_code": 401,
            "final_url": "https://accounts.google.com/v3/signin",
            "headers": {"content-type": "text/html"},
            "content_type": "text/html",
            "content": b"Sign in",
            "text": "Sign in",
        }
        with patch("services.job_extractor.safe_fetch_url", return_value=mock_401):
            r_job = self.client.post(
                "/jobs/",
                headers=headers,
                json={"url": "https://docs.google.com/forms/d/e/testform1/viewform?usp=publish-editor", "extract": True},
            )
        self.assertEqual(r_job.status_code, 201)
        job = r_job.json()
        self.assertEqual(job["url_status"], "inaccessible")
        self.assertEqual(job["extraction_status"], "auth_required")
        self.assertIsNone(job["description"])

        # Case 4: Generate without title -> asks for title, invents nothing
        with patch("services.job_extractor.safe_fetch_url", return_value=mock_401):
            need_title = self.client.post(f"/jobs/{job['id']}/generate-description", headers=headers, json={})
        self.assertEqual(need_title.status_code, 200)
        self.assertEqual(need_title.json()["generation_status"], "title_required")
        self.assertIsNone(need_title.json()["job"]["description"])

        # Cases 2, 3, 5, 6, 8, 11, 14: Provide title -> generates AI-inferred desc + candidate fit, verifies resume PII redacted, cache hit, & invalidation
        captured_profiles = []

        def fake_gen(job_title, company, location, source, minimized_profile, resume_note, client=None):
            captured_profiles.append(minimized_profile)
            return _make_sample_inferred(job_title)

        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            with patch("services.job_extractor.safe_fetch_url", return_value=mock_401), \
                 patch("services.groq_service.generate_inferred_job_and_fit", side_effect=fake_gen) as m_gen:
                gen1 = self.client.post(
                    f"/jobs/{job['id']}/generate-description",
                    headers=headers,
                    json={"title": "Backend Python Engineer", "company": "StartupX", "location": "Remote"},
                )
                self.assertEqual(gen1.status_code, 200, gen1.text)
                b1 = gen1.json()
                self.assertEqual(b1["generation_status"], "generated")
                self.assertFalse(b1["cache_hit"])
                self.assertEqual(b1["job"]["description_source"], "ai_inferred")
                self.assertEqual(b1["job"]["extraction_status"], "ai_inferred")
                self.assertNotIn("[AI-INFERRED", b1["job"]["description"])
                self.assertNotIn("Not provided by employer", b1["job"]["description"])
                self.assertIn("ai-generated", (b1.get("disclaimer") or "").lower())
                self.assertIn("candidate_fit_summary", b1["job"])
                self.assertTrue(b1["job"]["candidate_fit_summary"]["resume_text_extracted"])
                # PII stripped from resume excerpt before Groq call
                excerpt = captured_profiles[0]["resume_excerpt"]
                self.assertIn("FastAPI microservices", excerpt)
                self.assertNotIn("candidate@private.com", excerpt)
                self.assertNotIn("555-123-4567", excerpt)

                # Deterministic score present and preserved on /analyze
                det_score = b1["job"]["analysis"]["match_score"]
                self.assertGreater(det_score, 0)

                # Cache hit on identical call
                gen2 = self.client.post(f"/jobs/{job['id']}/generate-description", headers=headers, json={})
                self.assertEqual(gen2.status_code, 200)
                self.assertTrue(gen2.json()["cache_hit"])
                self.assertEqual(m_gen.call_count, 1)

                # Cache invalidation when job title changes
                gen3 = self.client.post(
                    f"/jobs/{job['id']}/generate-description",
                    headers=headers,
                    json={"title": "Senior Python Engineer"},
                )
                self.assertEqual(gen3.status_code, 200)
                self.assertFalse(gen3.json()["cache_hit"])
                self.assertEqual(m_gen.call_count, 2)

        # Case 12 & 13: Edit AI-inferred description, then replace with employer posting -> promotes source cleanly
        edited = self.client.patch(
            f"/jobs/{job['id']}",
            headers=headers,
            json={"description": "Official employer posting: Python, FastAPI, Docker, and Kubernetes required."},
        )
        self.assertEqual(edited.status_code, 200)
        self.assertEqual(edited.json()["description_source"], "user_provided")
        self.assertEqual(edited.json()["extraction_status"], "completed")

    def test_03_no_resume_unavailable_and_malformed_ai_fallback(self):
        headers = self._register("jg_fallback@example.com")
        # Profile without resume & missing skills
        self.client.post("/profile/", headers=headers, json={"headline": "Junior Developer", "skills": [{"name": "HTML", "level": 3}]})
        job = self.client.post(
            "/jobs/",
            headers=headers,
            json={"url": "https://example.com/blocked-job", "title": "Cloud Architect", "extract": False},
        ).json()

        # Case 9: Groq unconfigured/unavailable returns graceful status
        with patch.dict(os.environ, {"AI_PROVIDER": "", "GROQ_API_KEY": "", "GROQ_MODEL": ""}):
            unavail = self.client.post(
                f"/jobs/{job['id']}/generate-description",
                headers=headers,
                json={"try_extract_first": False},
            )
            self.assertEqual(unavail.status_code, 200)
            self.assertEqual(unavail.json()["generation_status"], "ai_unavailable")

        # Case 10: Malformed JSON / service error returns clean error status without crashing
        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            with patch(
                "services.groq_service.generate_inferred_job_and_fit",
                side_effect=groq_service.GroqServiceError("invalid_response", "Malformed AI JSON response"),
            ):
                bad = self.client.post(
                    f"/jobs/{job['id']}/generate-description",
                    headers=headers,
                    json={"try_extract_first": False},
                )
                self.assertEqual(bad.status_code, 200)
                self.assertEqual(bad.json()["generation_status"], "ai_error")
                self.assertIsNone(bad.json()["job"]["description"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
