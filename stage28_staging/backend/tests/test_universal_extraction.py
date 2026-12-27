"""Comprehensive tests for URL classification, SSRF security, multi-adapter extraction, documents, and Groq content classification."""
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch
import zipfile

_TMP_DIR = tempfile.mkdtemp(prefix="applyflow_univ_test_")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(_TMP_DIR) / 'test_univ.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", (Path(_TMP_DIR) / "uploads").as_posix())
os.environ.setdefault("JWT_SECRET", "test-secret-univ")

BACKEND_DIR = str(Path(__file__).resolve().parent.parent)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient  # noqa: E402
from app import app  # noqa: E402
from models.database import Base, engine  # noqa: E402
from schemas.ai import ExtractedJobIntelligenceResult  # noqa: E402
from services import job_extractor, url_security  # noqa: E402


def _resp_dict(text: str = "", content: bytes | None = None, content_type: str = "text/html", status: int = 200, final_url: str = "https://example.com"):
    raw = content if content is not None else text.encode("utf-8")
    return {
        "status_code": status,
        "final_url": final_url,
        "headers": {"content-type": content_type},
        "content_type": content_type,
        "content": raw,
        "text": text if content is None else raw.decode("utf-8", errors="replace"),
    }


class UniversalExtractionAndSecurityTests(unittest.TestCase):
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

    def test_01_url_classifier_categories(self):
        cases = [
            ("https://www.linkedin.com/jobs/view/12345", "job_portal", "LinkedIn"),
            ("https://boards.greenhouse.io/acme/jobs/9876", "ats_job_posting", "Greenhouse"),
            ("https://jobs.lever.co/acme/abc-123", "ats_job_posting", "Lever"),
            ("https://docs.google.com/forms/d/e/1FAIpQLSf_test/viewform", "google_form", "Google Forms"),
            ("https://docs.google.com/document/d/1ABCxyz/edit", "google_document", "Google Docs"),
            ("https://company.com/files/backend-jd.pdf", "public_pdf", "company.com"),
            ("https://company.com/files/role.docx", "public_document", "company.com"),
            ("https://careers.startup.io/backend-engineer", "company_career_page", "careers.startup.io"),
            ("https://university.edu/campus-placement-drive", "recruitment_announcement", "university.edu"),
            ("https://example.org/blog/post", "generic_web_page", "example.org"),
        ]
        for url, exp_cls, exp_plat in cases:
            res = job_extractor.classify_job_url(url)
            self.assertEqual(res["url_classification"], exp_cls, url)
            self.assertEqual(res["platform"], exp_plat, url)

    def test_02_ssrf_protections_and_payload_guards(self):
        blocked = [
            ("ftp://example.com/jd.txt", "invalid_scheme"),
            ("file:///etc/passwd", "invalid_scheme"),
            ("http://localhost:8000/health", "blocked_host"),
            ("http://127.0.0.1/secret", "blocked_ip"),
            ("http://10.0.0.12/admin", "blocked_ip"),
            ("http://169.254.169.254/latest/meta-data/", "blocked_ip"),
            ("https://example.com:8443/jobs", "unsupported_port"),
        ]
        for url, exp_code in blocked:
            with self.assertRaises(url_security.SSRFError, msg=url) as ctx:
                url_security.validate_public_url(url)
            self.assertEqual(ctx.exception.code, exp_code, url)

        # DNS rebinding check: domain resolves to private IP
        with patch("services.url_security.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.168.1.50", 443))]):
            with self.assertRaises(url_security.SSRFError) as ctx:
                url_security.validate_public_url("https://rebind.attacker.example/job")
            self.assertEqual(ctx.exception.code, "blocked_ip")

        # Redirect to loopback IP blocked on hop validation
        hop1_resp = MagicMock(status_code=302, headers={"location": "http://127.0.0.1:80/secret"}, extensions={})
        hop1_ctx = MagicMock(__enter__=MagicMock(return_value=hop1_resp), __exit__=MagicMock(return_value=False))
        with patch("services.url_security.socket.getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]), \
             patch("services.url_security.httpx.Client") as mock_client:
            mock_client.return_value.__enter__.return_value.stream.return_value = hop1_ctx
            with self.assertRaises(url_security.SSRFError) as ctx:
                url_security.safe_fetch_url("https://example.com/redirect")
            self.assertEqual(ctx.exception.code, "blocked_ip")

        # Malicious EXE signature and oversized payload blocked
        with self.assertRaises(url_security.SSRFError) as exe_ctx:
            url_security.validate_downloaded_payload(b"MZ\x90\x00fake_exe", "application/octet-stream", "https://example.com/bad")
        self.assertEqual(exe_ctx.exception.code, "malicious_file")

        with self.assertRaises(url_security.SSRFError) as big_ctx:
            url_security.validate_downloaded_payload(b"A" * (url_security.MAX_FETCH_BYTES + 1), "text/plain", "https://example.com/big.txt")
        self.assertEqual(big_ctx.exception.code, "oversized_response")

    def test_03_google_forms_adapters_multisection_intake_restricted_and_editor(self):
        # 1. Public multi-section form with real job description
        fb_multi = json.dumps([
            None,
            [
                "Join Acme as a Software Engineer building distributed Python APIs and cloud pipelines.",
                [
                    [1, "Your full name", "Required", 0],
                    [2, "Role Overview", "Required skills: Python, FastAPI, PostgreSQL, Docker. 2+ years experience.", 8],
                    [3, "Preferred Skills", "Kubernetes and Terraform experience is a plus.", 8],
                ],
                None, None, None, None, None, None,
                "Acme Software Engineer Application",
            ],
        ])
        html_multi = f"<script>var FB_PUBLIC_LOAD_DATA_ = {fb_multi};</script>"
        res_multi = job_extractor.extract_from_url(
            "https://docs.google.com/forms/d/e/public_multi/viewform",
            fetcher=lambda u: _resp_dict(text=html_multi, final_url=u),
        )
        self.assertEqual(res_multi["extraction_status"], "completed")
        self.assertEqual(res_multi["title"], "Acme Software Engineer Application")
        self.assertGreaterEqual(res_multi["metadata"]["sections_extracted"], 2)
        self.assertIn("FastAPI", res_multi["description"])

        # 2. Public form with ONLY applicant questions (no real job description)
        fb_intake = json.dumps([
            None,
            [
                "",
                [
                    [1, "Enter your email address", "", 0],
                    [2, "Phone number", "", 0],
                    [3, "Upload resume link", "", 0],
                ],
                None, None, None, None, None, None,
                "Untitled form",
            ],
        ])
        res_intake = job_extractor.extract_from_url(
            "https://docs.google.com/forms/d/e/intake_only/viewform",
            fetcher=lambda u: _resp_dict(text=f"<script>var FB_PUBLIC_LOAD_DATA_ = {fb_intake};</script>", final_url=u),
        )
        self.assertEqual(res_intake["extraction_status"], "title_required")
        self.assertIsNone(res_intake["description"])
        self.assertEqual(res_intake["metadata"]["content_classification"], "job_application_form")

        # 3. Private /edit URL and restricted 401 form -> auth_required
        res_edit = job_extractor.extract_from_url("https://docs.google.com/forms/d/1ABC/edit", fetcher=lambda u: _resp_dict())
        self.assertEqual(res_edit["extraction_status"], "auth_required")

        res_401 = job_extractor.extract_from_url(
            "https://docs.google.com/forms/d/e/private_form/viewform",
            fetcher=lambda u: _resp_dict(text="Sign in", status=401, final_url="https://accounts.google.com/v3/signin"),
        )
        self.assertEqual(res_401["extraction_status"], "auth_required")

    def test_04_google_docs_ats_portals_generic_and_documents(self):
        # 1. Google Docs public text export
        res_gdoc = job_extractor.extract_from_url(
            "https://docs.google.com/document/d/1DOCID/edit?usp=sharing",
            fetcher=lambda u: _resp_dict(
                text="Senior Cloud Engineer\nWe are hiring a Senior Cloud Engineer experienced with AWS, Terraform, Python, and Kubernetes.",
                content_type="text/plain; charset=utf-8",
                final_url=u,
            ),
        )
        self.assertEqual(res_gdoc["extraction_status"], "completed")
        self.assertEqual(res_gdoc["metadata"]["extraction_method"], "google_docs_export")
        self.assertIn("Terraform", res_gdoc["description"])

        # 2. Private Google Doc -> auth_required
        res_priv_doc = job_extractor.extract_from_url(
            "https://docs.google.com/document/d/1PRIV/edit",
            fetcher=lambda u: _resp_dict(text="Sign in", status=302, final_url="https://accounts.google.com/ServiceLogin"),
        )
        self.assertEqual(res_priv_doc["extraction_status"], "auth_required")

        # 3. Greenhouse official public JSON API
        gh_json = json.dumps({
            "title": "Backend Engineer",
            "location": {"name": "Remote, US"},
            "content": "<p>Build distributed systems in Python, Go, and PostgreSQL with strong automated tests.</p>",
        })
        res_gh = job_extractor.extract_from_url(
            "https://boards.greenhouse.io/acme-corp/jobs/12345",
            fetcher=lambda u: _resp_dict(text=gh_json, content_type="application/json", final_url=u),
        )
        self.assertEqual(res_gh["extraction_status"], "completed")
        self.assertEqual(res_gh["metadata"]["extraction_method"], "greenhouse_public_api")
        self.assertEqual(res_gh["location"], "Remote, US")

        # 4. CAPTCHA-restricted job portal
        res_cap = job_extractor.extract_from_url(
            "https://www.indeed.com/viewjob?jk=abc123",
            fetcher=lambda u: _resp_dict(text="<html>Verify you are human Cloudflare challenge</html>", status=403, final_url=u),
        )
        self.assertEqual(res_cap["extraction_status"], "captcha_restricted")

        # 5. Generic HTML strips nav/footer/cookie banners cleanly
        html_generic = """
        <html><head><title>Data Engineer - FinTechCo</title></head>
        <body>
          <nav>Home Jobs Login Sign Up</nav>
          <div class="cookie-banner">Accept all cookies now</div>
          <main><h1>Data Engineer</h1><p>Design ETL pipelines using Python, Apache Spark, SQL, and Airflow for real-time financial analytics.</p></main>
          <footer>Copyright 2026 Privacy Terms</footer>
        </body></html>
        """
        res_gen = job_extractor.extract_from_url(
            "https://fintechco.example.com/careers/data-engineer",
            fetcher=lambda u: _resp_dict(text=html_generic, final_url=u),
        )
        self.assertEqual(res_gen["extraction_status"], "completed")
        self.assertNotIn("Accept all cookies", res_gen["description"])
        self.assertIn("Apache Spark", res_gen["description"])

        # 6. Public DOCX document & Scanned PDF detection
        docx_buf = io.BytesIO()
        with zipfile.ZipFile(docx_buf, "w") as zf:
            zf.writestr(
                "word/document.xml",
                '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Full Stack Engineer JD</w:t></w:r></w:p><w:p><w:r><w:t>Build React, TypeScript, and FastAPI services backed by PostgreSQL databases.</w:t></w:r></w:p></w:body></w:document>',
            )
        res_docx = job_extractor.extract_from_url(
            "https://company.example.com/jd.docx",
            fetcher=lambda u: _resp_dict(
                content=docx_buf.getvalue(),
                content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                final_url=u,
            ),
        )
        self.assertEqual(res_docx["extraction_status"], "completed")
        self.assertEqual(res_docx["metadata"]["extraction_method"], "public_docx")
        self.assertIn("FastAPI", res_docx["description"])

        fake_page = MagicMock()
        fake_page.extract_text.return_value = ""
        with patch("services.job_extractor.PdfReader", return_value=MagicMock(pages=[fake_page])):
            res_scan_pdf = job_extractor.extract_from_url(
                "https://company.example.com/scanned_jd.pdf",
                fetcher=lambda u: _resp_dict(content=b"%PDF-1.4\n%%EOF", content_type="application/pdf", final_url=u),
            )
        self.assertEqual(res_scan_pdf["extraction_status"], "partial")
        self.assertIn("OCR required", res_scan_pdf["metadata"]["error_reason"])

    def test_05_groq_reclassifies_applicant_form_as_unverified_and_preserves_provenance(self):
        r = self.client.post("/auth/register/", json={"email": "univ_groq@example.com", "full_name": "Univ Tester", "password": "Password123!"})
        self.assertEqual(r.status_code, 201)
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}

        # Public form returns long applicant questionnaire text -> Groq identifies content_classification=job_application_form
        form_html = "<meta property='og:description' content='Please fill out your email, phone, address, graduation date, and upload resume here to submit your student profile details.' />"
        mock_fetch = _resp_dict(text=form_html, final_url="https://docs.google.com/forms/d/e/qonly/viewform")
        fake_ident = ExtractedJobIntelligenceResult(
            content_classification="job_application_form",
            has_sufficient_job_details=False,
            job_title=None,
            fields_extracted=[],
        )
        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            with patch("services.job_extractor.safe_fetch_url", return_value=mock_fetch), \
                 patch("services.groq_service.identify_and_structure_job", return_value=fake_ident):
                res = self.client.post("/jobs/", headers=headers, json={"url": "https://docs.google.com/forms/d/e/qonly/viewform", "extract": True})

        self.assertEqual(res.status_code, 201, res.text)
        job = res.json()
        self.assertIsNone(job["description"])
        self.assertEqual(job["description_source"], "unknown")
        self.assertEqual(job["extraction_status"], "title_required")
        self.assertEqual(job["extraction_metadata"]["content_classification"], "job_application_form")

    def test_06_forms_gle_short_links_captcha_accuracy_redirects_timeouts_and_ai_fallback(self):
        # 1. Classification of forms.gle
        cls_gle = job_extractor.classify_job_url("https://forms.gle/ZHXnYSHzgu2yzByXA")
        self.assertEqual(cls_gle["url_classification"], "google_form")
        self.assertEqual(cls_gle["platform"], "Google Forms")

        # 2. forms.gle redirect to public Google Form containing invisible-captcha attribute (must NOT false-positive as CAPTCHA!)
        # Mimics the real Retail Sales Associate application form structure
        fb_retail = json.dumps([
            None,
            [
                None,
                [
                    [1, "Full Name", None, 0],
                    [2, "Email Address", None, 0],
                    [3, "Phone Number", None, 0],
                    [4, "Are you legally authorized to work in the United States?", None, 2],
                    [5, "Position Details", None, 8],
                    [6, "Position you are applying for", None, 0],
                    [7, "Desired hourly wage", None, 0],
                    [8, "Work Experience", None, 8],
                    [9, "Most recent employer", None, 0],
                    [10, "Declaration", None, 8],
                    [11, "I certify that the information I have provided is true and complete", None, 2],
                ],
                None, None, None, None, None, None,
                "Retail Sales Associate Job Application Form",
            ],
        ])
        html_retail = (
            '<html><body data-should-execute-invisible-captcha-on-form-submit="false">'
            f'<script>var FB_PUBLIC_LOAD_DATA_ = {fb_retail};</script>'
            "</body></html>"
        )
        canonical = "https://docs.google.com/forms/d/e/1FAIpQLScVyuFgXMdt/viewform?usp=send_form"
        res_gle = job_extractor.extract_from_url(
            "https://forms.gle/ZHXnYSHzgu2yzByXA",
            fetcher=lambda u: {**_resp_dict(text=html_retail, final_url=canonical), "redirect_count": 1},
        )
        self.assertEqual(res_gle["url_status"], "valid")
        self.assertEqual(res_gle["extraction_status"], "partial")
        self.assertEqual(res_gle["title"], "Retail Sales Associate")
        self.assertIsNone(res_gle["description"])
        self.assertEqual(res_gle["metadata"]["canonical_url"], canonical)
        self.assertEqual(res_gle["metadata"]["redirect_count"], 1)
        self.assertEqual(res_gle["metadata"]["form_title"], "Retail Sales Associate Job Application Form")
        self.assertEqual(res_gle["metadata"]["content_classification"], "job_application_form")
        self.assertEqual(res_gle["metadata"]["access_restriction"], "none")
        self.assertGreaterEqual(res_gle["metadata"]["applicant_field_count"], 8)

        # 3. Public Google Form WITH explicit job details (Title, Company, Location, Salary, Type, Responsibilities)
        fb_full = json.dumps([
            None,
            [
                "Company: Acme Retail\nLocation: Austin, TX\nEmployment Type: Full-time\nSalary: $22/hr\nExperience: 1+ years retail sales\nResponsibilities: Assist customers, operate POS systems, manage floor inventory.",
                [
                    [1, "Qualifications", "Strong communication, POS register operation, inventory restocking skills.", 6],
                    [2, "Full Name", "", 0],
                ],
                None, None, None, None, None, None,
                "Store Associate Hiring Form",
            ],
        ])
        res_full = job_extractor.extract_from_url(
            "https://forms.gle/fullRoleForm",
            fetcher=lambda u: _resp_dict(text=f"<script>var FB_PUBLIC_LOAD_DATA_ = {fb_full};</script>", final_url="https://docs.google.com/forms/d/e/full/viewform"),
        )
        self.assertEqual(res_full["extraction_status"], "completed")
        self.assertEqual(res_full["source_classification"], "employer_verified")
        self.assertEqual(res_full["title"], "Store Associate")
        self.assertEqual(res_full["company"], "Acme Retail")
        self.assertEqual(res_full["location"], "Austin, TX")
        self.assertEqual(res_full["metadata"]["employment_type"], "Full-time")
        self.assertEqual(res_full["metadata"]["salary_or_compensation"], "$22/hr")

        # 4. Generic 403 WITHOUT CAPTCHA must NOT become captcha_restricted
        res_403 = job_extractor.extract_from_url(
            "https://example.com/private-posting",
            fetcher=lambda u: _resp_dict(text="<html><body><h1>403 Forbidden</h1><p>Access denied.</p></body></html>", status=403, final_url=u),
        )
        self.assertEqual(res_403["extraction_status"], "auth_required")

        # 5. Generic 429 WITHOUT CAPTCHA must NOT become captcha_restricted
        res_429 = job_extractor.extract_from_url(
            "https://example.com/rate-limited",
            fetcher=lambda u: _resp_dict(text="<html><body>Too Many Requests</body></html>", status=429, final_url=u),
        )
        self.assertEqual(res_429["extraction_status"], "failed")
        self.assertEqual(res_429["metadata"]["access_restriction"], "rate_limited")

        # 6. Genuine CAPTCHA gate (Cloudflare / Google sorry) -> captcha_restricted
        res_cf = job_extractor.extract_from_url(
            "https://example.com/gated",
            fetcher=lambda u: _resp_dict(
                text='<html><head><title>Just a moment...</title></head><body><div class="cf-browser-verification">Checking your browser before accessing</div></body></html>',
                status=403,
                final_url=u,
            ),
        )
        self.assertEqual(res_cf["extraction_status"], "captcha_restricted")

        res_sorry = job_extractor.extract_from_url(
            "https://forms.gle/blockedBySorry",
            fetcher=lambda u: _resp_dict(text="Our systems have detected unusual traffic from your computer network.", status=429, final_url="https://ipv4.google.com/sorry/index"),
        )
        self.assertEqual(res_sorry["extraction_status"], "captcha_restricted")

        # 7. Redirect loop and network timeout produce distinct non-CAPTCHA statuses
        def _raise_loop(_u):
            raise url_security.SSRFError("redirect_loop", "Redirect loop detected while fetching job URL.")

        def _raise_timeout(_u):
            raise url_security.SSRFError("network_timeout", "Request timed out while fetching target URL.")

        res_loop = job_extractor.extract_from_url("https://forms.gle/loopForm", fetcher=_raise_loop)
        self.assertEqual(res_loop["extraction_status"], "redirect_failed")
        res_to = job_extractor.extract_from_url("https://forms.gle/slowForm", fetcher=_raise_timeout)
        self.assertEqual(res_to["extraction_status"], "network_timeout")

        # 8. Inaccessible form + user-provided job title triggers AI-inference fallback safely
        r = self.client.post("/auth/register/", json={"email": "gle_fallback@example.com", "full_name": "Fallback Tester", "password": "Password123!"})
        self.assertEqual(r.status_code, 201)
        headers = {"Authorization": f"Bearer {r.json()['access_token']}"}
        from schemas.ai import CandidateFitSummary, GeneratedJobDescription, InferredJobAndFitResult

        fake_inferred = InferredJobAndFitResult(
            job_description=GeneratedJobDescription(
                job_title="Retail Sales Associate",
                role_summary="Customer-facing store associate.",
                responsibilities=["Assist shoppers"],
                required_skills=["Customer Service", "POS"],
                preferred_skills=["Merchandising"],
                education_requirements=[],
                experience_requirements=[],
                technical_tools=["POS Systems"],
            ),
            candidate_fit=CandidateFitSummary(
                fit_summary="Good entry alignment.",
                matching_skills=[],
                missing_skills=["POS"],
                experience_and_projects_highlights=[],
                unverified_qualifications=["No retail history listed"],
                improvement_suggestions=["Highlight customer communication"],
            ),
        )
        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            with patch("services.job_extractor.safe_fetch_url", return_value=_resp_dict(text="Sign in", status=401, final_url="https://accounts.google.com/v3/signin")), \
                 patch("services.groq_service.generate_inferred_job_and_fit", return_value=fake_inferred):
                created = self.client.post("/jobs/", headers=headers, json={"url": "https://forms.gle/privateRestrictedForm", "extract": True})
                self.assertEqual(created.status_code, 201)
                jid = created.json()["id"]
                self.assertEqual(created.json()["extraction_status"], "auth_required")
                gen = self.client.post(f"/jobs/{jid}/generate-description", headers=headers, json={"title": "Retail Sales Associate", "try_extract_first": True})
                self.assertEqual(gen.status_code, 200)
                self.assertEqual(gen.json()["generation_status"], "generated")
                self.assertEqual(gen.json()["job"]["description_source"], "ai_inferred")
                self.assertNotIn("[AI-INFERRED", gen.json()["job"]["description"])
                self.assertIn("ai-generated", (gen.json().get("disclaimer") or "").lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
