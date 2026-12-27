"""Regression tests for universal HTML normalization, no-sidebar HTML parsing, free-form requirements, evidence verification, Groq 429 fallback, and parity."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

import httpx
from groq import RateLimitError

_TMP_DIR = tempfile.mkdtemp(prefix="applyflow_fixes_test_")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(_TMP_DIR) / 'test_fixes.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", (Path(_TMP_DIR) / "uploads").as_posix())
os.environ.setdefault("JWT_SECRET", "test-secret-fixes")

BACKEND_DIR = str(Path(__file__).resolve().parent.parent)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient  # noqa: E402
from app import app  # noqa: E402
from models.database import Base, engine  # noqa: E402
from schemas.ai import GroundedRequirementItem, JobAnalysisResult, MatchExplanationResult  # noqa: E402
from services import compatibility_engine, groq_service, job_extractor  # noqa: E402


def _make_job(title="Role", description="", description_source="employer_verified", extracted_requirements=None):
    return SimpleNamespace(
        id=1,
        title=title,
        company="TestOrg",
        location="Remote",
        description=description,
        description_source=description_source,
        extracted_requirements=extracted_requirements,
        candidate_fit_summary=None,
    )


def _make_profile(skills=None, educations=None, experiences=None):
    return SimpleNamespace(
        headline="Candidate",
        summary="",
        target_role=None,
        target_locations=None,
        work_style=None,
        skills=[SimpleNamespace(name=s) for s in (skills or [])],
        educations=[SimpleNamespace(**e) for e in (educations or [])],
        experiences=[SimpleNamespace(**x) for x in (experiences or [])],
        projects=[],
        certifications=[],
    )


class ExtractionAndParsingFixesTests(unittest.TestCase):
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

    def test_01_html_entity_decoding_and_boilerplate_removal(self):
        # 1. Single & double-escaped HTML decoded properly
        escaped = "&amp;lt;div&amp;gt;&amp;lt;p&amp;gt;Require Python, SQL &amp;amp; Docker.&amp;lt;/p&amp;gt;&amp;lt;/div&amp;gt;"
        plain = job_extractor._strip_html(escaped)
        self.assertEqual(plain, "Require Python, SQL & Docker.")

        # 2. Greenhouse escaped HTML API response decoded cleanly + legal footer trimmed only for req extraction
        gh_payload = json.dumps({
            "title": "Growth Marketing Manager",
            "location": {"name": "New York, NY"},
            "content": (
                "&lt;div class=&quot;content-intro&quot;&gt;&lt;p&gt;Drive SEO, SEM, Google Analytics, and A/B testing growth campaigns.&lt;/p&gt;"
                "&lt;div class=&quot;pay-range&quot;&gt;&lt;span&gt;$127,000&lt;/span&gt; - &lt;span&gt;$296,000 USD&lt;/span&gt;&lt;/div&gt;&lt;/div&gt;"
                "&lt;div class=&quot;content-conclusion&quot;&gt;&lt;p&gt;Figma is an equal opportunity workplace and affirmative action employer.&lt;/p&gt;"
                "&lt;p&gt;Application limits: please reach out to mailto:accommodations@example.com or https://www.eeoc.gov/sites/default/files/2022-10/doc.pdf&lt;/p&gt;&lt;/div&gt;"
            ),
        })
        res = job_extractor.extract_from_url(
            "https://boards.greenhouse.io/figma/jobs/6278330004",
            fetcher=lambda u: {
                "status_code": 200,
                "final_url": u,
                "headers": {"content-type": "application/json"},
                "content_type": "application/json",
                "content": gh_payload.encode(),
                "text": gh_payload,
            },
        )
        self.assertEqual(res["extraction_status"], "completed")
        self.assertNotIn("&lt;", res["description"])
        self.assertNotIn("&quot;", res["description"])

        # Requirement parser MUST reject $127,000, URLs, emails, and HTML fragments
        reqs = compatibility_engine.extract_job_requirements_deterministically(
            _make_job(title=res["title"], description=res["description"])
        )
        req_labels = [lbl.lower() for _, lbl in reqs["required_pairs"]]
        self.assertIn("seo", req_labels)
        self.assertIn("google analytics", req_labels)
        for bad in ("$127", "000 usd", "&lt", "div>", "mailto:accommodations@example.com", "https"):
            self.assertNotIn(bad, req_labels)

    def test_02_generic_html_no_sidebar_and_job_description_containers(self):
        # 3 & 4: <body class="... no-sidebar ..."> and <div class="job-description"> MUST NOT be skipped!
        html_doc = """
        <html>
          <head><title>Job: Junior Python Developer at Pandalogic</title></head>
          <body class="python jobs single-job no-sidebar">
            <nav class="main-nav">Home Docs Jobs Community</nav>
            <section class="main-content with-left-sidebar">
              <h1>Junior Python Developer</h1>
              <div class="job-description">
                <h2>Job Description</h2>
                <p>Pandalogic is hiring a Python developer skilled in Python, FastAPI, PostgreSQL, and REST API integration.</p>
                <p>Two years of experience with SQL and Git is required. Docker would be helpful.</p>
              </div>
            </section>
            <footer class="site-footer">Copyright 2026 Python Software Foundation</footer>
          </body>
        </html>
        """
        res = job_extractor.extract_from_url(
            "https://www.python.org/jobs/8240/",
            fetcher=lambda u: {
                "status_code": 200,
                "final_url": u,
                "headers": {"content-type": "text/html"},
                "content_type": "text/html",
                "content": html_doc.encode(),
                "text": html_doc,
            },
        )
        self.assertEqual(res["extraction_status"], "completed")
        self.assertEqual(res["metadata"]["extraction_method"], "html_main_content")
        self.assertIn("Pandalogic is hiring a Python developer", res["description"])
        self.assertNotIn("Copyright 2026 Python Software Foundation", res["description"])

    def test_03_colons_urls_emails_currency_and_html_rejected_as_skills(self):
        # 5 & 6: Colons in prose/URLs/emails/currency must NOT create bogus skill sections or tokens
        messy_desc = (
            "Compensation: $127,000 - $185,000 USD.\n"
            "Contact: mailto:recruiting@example.com or visit https://careers.example.com/faq\n"
            "Application limits: Candidates may apply once per 90 days.\n"
            "<div class='note'>$500 bonus</div>\n"
            "Required Skills: Python, SQL\n"
        )
        reqs = compatibility_engine.extract_job_requirements_deterministically(_make_job(description=messy_desc))
        req_labels = {lbl.lower() for _, lbl in reqs["required_pairs"]}
        self.assertEqual(req_labels, {"python", "sql"})

    def test_04_written_years_degrees_certifications_licenses_and_preferred_phrases(self):
        # 7, 8, 9, 10, 11, 12, 13
        # Case A: Healthcare unstructured paragraph ("two years", BSN preferred, RN License, BLS, ACLS, Epic EHR, HIPAA, bilingual Spanish bonus)
        nurse_desc = (
            "Seeking a Telemetry RN with at least two years of bedside experience, active RN License, "
            "and BLS/ACLS certifications. Must document in Epic EHR and follow HIPAA rules. "
            "A BSN degree is strongly preferred, and bilingual Spanish skills are a bonus."
        )
        r_nurse = compatibility_engine.extract_job_requirements_deterministically(_make_job("Telemetry RN", nurse_desc))
        req_n = {k for k, _ in r_nurse["required_pairs"]}
        pref_n = {k for k, _ in r_nurse["preferred_pairs"]}
        self.assertEqual(r_nurse["experience"]["required_years"], 2)
        self.assertEqual(r_nurse["education"]["min_level"], 3)  # BSN -> Bachelor's!
        self.assertTrue({"rn license", "bls", "acls", "epic ehr", "hipaa"}.issubset(req_n), req_n)
        self.assertIn("bilingual spanish", pref_n)
        self.assertNotIn("bilingual spanish", req_n)

        # Case B: Finance unstructured paragraph ("five years", CPA, Form 1120, ASC 740, NetSuite, SOX, Excel, Alteryx/Tableau preferred)
        fin_desc = (
            "Our tax team needs a CPA with five years of public accounting experience preparing Form 1120 returns, "
            "ASC 740 provisions, NetSuite reconciliation, SOX compliance, and advanced Microsoft Excel. "
            "Familiarity with Alteryx or Tableau would be helpful."
        )
        r_fin = compatibility_engine.extract_job_requirements_deterministically(_make_job("Senior Tax Associate", fin_desc))
        req_f = {k for k, _ in r_fin["required_pairs"]}
        pref_f = {k for k, _ in r_fin["preferred_pairs"]}
        self.assertEqual(r_fin["experience"]["required_years"], 5)
        self.assertTrue({"cpa", "form 1120", "asc 740", "netsuite", "sox compliance", "excel"}.issubset(req_f), req_f)
        self.assertTrue({"alteryx", "tableau"}.issubset(pref_f), pref_f)
        self.assertFalse({"alteryx", "tableau"} & req_f)

        # Case C: Warehouse/Operations ("three+ years", OSHA forklift, SAP WMS, High school diploma -> Level 1)
        ops_desc = (
            "Requires OSHA forklift certification, three+ years supervising associates, SAP WMS scanners, "
            "and tracking inventory accuracy. High school diploma or equivalent required. "
            "RF scanning experience is a plus."
        )
        r_ops = compatibility_engine.extract_job_requirements_deterministically(_make_job("Fulfillment Lead", ops_desc))
        req_o = {k for k, _ in r_ops["required_pairs"]}
        self.assertEqual(r_ops["experience"]["required_years"], 3)
        self.assertEqual(r_ops["education"]["min_level"], 1)  # High school diploma MUST be Level 1, NOT Level 2!
        self.assertTrue({"osha forklift", "sap wms", "inventory management"}.issubset(req_o), req_o)

        # Case D: BSN, MSN, PharmD, JD recognition
        self.assertEqual(compatibility_engine._detect_degree_level("requires bsn")[0], 3)
        self.assertEqual(compatibility_engine._detect_degree_level("requires msn")[0], 4)
        self.assertEqual(compatibility_engine._detect_degree_level("requires pharmd degree")[0], 5)
        self.assertEqual(compatibility_engine._detect_degree_level("requires jd degree")[0], 5)

    def test_05_evidence_verification_precedence_and_groq_429_and_parity(self):
        # 14 & 15: Employer evidence quote verified vs hallucinated AI assumptions stay unverified
        emp_desc = "We need a Clinical Pharmacist with PharmD, collaborative practice agreement experience, and HIPAA knowledge. Python is nice to have."
        raw = JobAnalysisResult(
            job_title="Clinical Pharmacist",
            required_skills=["PharmD", "NonExistentSkill99"],
            preferred_skills=["Python"],
            grounded_requirements=[
                GroundedRequirementItem(
                    name="PharmD",
                    category="certification",
                    classification="required",
                    evidence_quote="Clinical Pharmacist with PharmD",
                    confidence="high",
                ),
                GroundedRequirementItem(
                    name="collaborative practice agreement",
                    category="skill",
                    classification="required",
                    evidence_quote="collaborative practice agreement experience",
                    confidence="high",
                ),
                GroundedRequirementItem(
                    name="Python",
                    category="skill",
                    classification="preferred",
                    evidence_quote="Python is nice to have",
                    confidence="medium",
                ),
                GroundedRequirementItem(
                    name="Fabricated Kubernetes",
                    category="tool",
                    classification="required",
                    evidence_quote="must manage Kubernetes clusters daily",  # NOT in emp_desc!
                    confidence="high",
                ),
            ],
        )
        verified = groq_service.verify_grounded_requirements(raw, emp_desc, "employer_verified")
        by_name = {g.name: g for g in verified.grounded_requirements}
        self.assertEqual(by_name["PharmD"].provenance, "employer_verified")
        self.assertEqual(by_name["collaborative practice agreement"].provenance, "employer_verified")
        self.assertEqual(by_name["Python"].provenance, "employer_verified")
        self.assertEqual(by_name["Python"].classification, "preferred")
        self.assertEqual(by_name["Fabricated Kubernetes"].provenance, "unverified")
        self.assertEqual(by_name["Fabricated Kubernetes"].confidence, "low")

        # 18: Verified grounded requirements take precedence cleanly and skip unverified items
        reqs = compatibility_engine.extract_job_requirements_deterministically(
            _make_job(
                title="Clinical Pharmacist",
                description=emp_desc,
                description_source="employer_verified",
                extracted_requirements=verified.model_dump(),
            )
        )
        req_keys = {k for k, _ in reqs["required_pairs"]}
        pref_keys = {k for k, _ in reqs["preferred_pairs"]}
        self.assertIn("collaborative practice agreement", req_keys)
        self.assertIn("python", pref_keys)
        self.assertNotIn("fabricated kubernetes", req_keys)

        # 16 & 17: Groq 429 fallback + Groq ON/OFF score parity
        reg = self.client.post("/auth/register/", json={"email": "parity_fixes@example.com", "full_name": "Parity Tester", "password": "Password123!"})
        self.assertEqual(reg.status_code, 201)
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        self.client.post(
            "/profile/",
            headers=headers,
            json={
                "headline": "Backend Developer",
                "skills": [{"name": "Python", "level": 5}, {"name": "SQL", "level": 4}],
                "experiences": [{"company": "Co", "title": "Backend Developer", "start_date": "2022-01", "current": True}],
                "educations": [{"institution": "U", "degree": "B.S.", "field_of_study": "Computer Science", "end_year": 2022}],
            },
        )
        job = self.client.post(
            "/jobs/",
            headers=headers,
            json={
                "title": "Backend Engineer",
                "description": "Required Skills: Python, SQL, Docker\nExperience: 2+ years\nEducation: B.S. in Computer Science",
                "extract": False,
            },
        ).json()

        with patch.dict(os.environ, {"AI_PROVIDER": "", "GROQ_API_KEY": "", "GROQ_MODEL": ""}):
            off_an = self.client.post(f"/jobs/{job['id']}/analyze", headers=headers).json()["analysis"]
            self.assertEqual(off_an["ai_provider_status"], "unavailable")

        # 429 TPM rate limit fallback preserves deterministic score cleanly without crashing
        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            with patch("services.groq_service.analyze_job_description", side_effect=groq_service.GroqServiceError("rate_limit", "Groq rate limit reached", status_code=429)):
                rl_res = self.client.post(f"/jobs/{job['id']}/analyze", headers=headers)
                self.assertEqual(rl_res.status_code, 200)
                rl_an = rl_res.json()["analysis"]
                self.assertEqual(rl_an["ai_provider_status"], "fallback")
                self.assertEqual(rl_an["match_score"], off_an["match_score"])

        # Groq ON with parity when no grounded overrides alter deterministic requirements
        fake_on = JobAnalysisResult(job_title="Backend Engineer", required_skills=["Python", "SQL", "Docker"])
        fake_exp = MatchExplanationResult(
            summary="Good Backend match.",
            matching_skills_explanation="Python and SQL matched.",
            missing_skills_explanation="Docker is missing.",
            experience_observations="Backend experience matches.",
            resume_recommendation_reasoning="No resume uploaded.",
        )
        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            with patch("services.groq_service.analyze_job_description", return_value=fake_on), \
                 patch("services.groq_service.generate_match_explanation", return_value=fake_exp):
                on_res = self.client.post(f"/jobs/{job['id']}/analyze", headers=headers)
                self.assertEqual(on_res.status_code, 200)
                on_an = on_res.json()["analysis"]
                self.assertEqual(on_an["ai_provider_status"], "generated")
                self.assertEqual(on_an["match_score"], off_an["match_score"])

    def test_06_section_boundaries_retry_after_tpm_cooldown_and_single_flight_cache(self):
        groq_service.reset_rate_limits()

        # 1, 2, 3, 4: Preferred section followed by Company Overview, AI Mindset, Benefits, and EEOC text
        mixed_jd = (
            "Required Skills:\n"
            "- Python\n"
            "- Financial Modeling\n\n"
            "Preferred Qualifications:\n"
            "- Budgeting, Forecasting\n"
            "- Tableau, BigQuery\n"
            "- Master's degree in Business (MBA, Finance) or Engineering\n\n"
            "Our AI Mindset\n"
            "We build with AI. AI isn't a feature here. It's how we work.\n\n"
            "Why Oportun\n"
            "About the Company: We deliver inclusive financial products.\n\n"
            "What's in it for you\n"
            "Benefits\n"
            "Competitive compensation, 401k match, and paid parental leave.\n\n"
            "Equal Opportunity Employer\n"
            "Affirmative action and reasonable accommodation policy.\n"
        )
        parsed = compatibility_engine.extract_job_requirements_deterministically(_make_job("Senior Analyst", mixed_jd))
        pref_keys = {k for k, _ in parsed["preferred_pairs"]}
        pref_labels = " ".join(lbl.lower() for _, lbl in parsed["preferred_pairs"])
        self.assertTrue({"budgeting", "forecasting", "tableau", "bigquery"}.issubset(pref_keys), pref_keys)
        self.assertNotIn("mindset", pref_labels)
        self.assertNotIn("oportun", pref_labels)
        self.assertNotIn("competitive compensation", pref_labels)
        self.assertNotIn("affirmative action", pref_labels)
        self.assertNotIn("(mba", pref_labels)
        self.assertEqual(parsed["education"]["min_level"], 4)  # Master's degree captured cleanly in education

        # 5: HTTP 429 with short Retry-After recovers on retry cleanly
        req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
        short_429 = RateLimitError(
            "Rate limit",
            response=httpx.Response(429, headers={"retry-after": "0.05"}, request=req),
            body=None,
        )
        ok_msg = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=json.dumps({
                            "job_title": "Analyst",
                            "company_name": "Acme",
                            "required_skills": ["Python"],
                            "preferred_skills": ["Tableau"],
                            "experience_requirements": [],
                            "education_requirements": [],
                            "responsibilities": [],
                            "technical_tools": [],
                            "important_qualifications": [],
                            "grounded_requirements": [],
                        })
                    ),
                    finish_reason="stop",
                )
            ]
        )
        mock_retry_client = MagicMock()
        mock_retry_client.chat.completions.create.side_effect = [short_429, ok_msg]
        retried = groq_service.analyze_job_description("Analyst", "Acme", "Required Skills: Python", client=mock_retry_client)
        self.assertEqual(retried.required_skills, ["Python"])
        self.assertEqual(mock_retry_client.chat.completions.create.call_count, 2)

        # Long Retry-After fails fast without blocking job workflow
        long_429 = RateLimitError(
            "TPM limit reached",
            response=httpx.Response(429, headers={"retry-after": "30"}, request=req),
            body=None,
        )
        mock_fail_client = MagicMock()
        mock_fail_client.chat.completions.create.side_effect = [long_429]
        with self.assertRaises(groq_service.GroqServiceError) as rl_ctx:
            groq_service.analyze_job_description("Analyst", "Acme", "Required Skills: Python", client=mock_fail_client)
        self.assertEqual(rl_ctx.exception.code, "rate_limit")
        self.assertEqual(mock_fail_client.chat.completions.create.call_count, 1)
        groq_service.reset_rate_limits()

        # 6, 7, 8: Concurrent /analyze coalesces to 1 Groq call + TPM fallback preserves deterministic score
        reg = self.client.post("/auth/register/", json={"email": "hardening@example.com", "full_name": "Harden Tester", "password": "Password123!"})
        self.assertEqual(reg.status_code, 201)
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
        self.client.post("/profile/", headers=headers, json={"skills": [{"name": "Python", "level": 5}]})
        jid = self.client.post(
            "/jobs/",
            headers=headers,
            json={"title": "Data Analyst", "description": "Required Skills: Python, SQL", "extract": False},
        ).json()["id"]

        fake_ext = JobAnalysisResult(job_title="Data Analyst", required_skills=["Python", "SQL"])
        fake_exp = MatchExplanationResult(
            summary="Python matched.",
            matching_skills_explanation="Python matched.",
            missing_skills_explanation="Missing SQL.",
            experience_observations="No work experience listed.",
            resume_recommendation_reasoning="No resume uploaded.",
        )

        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            with patch("services.groq_service.analyze_job_description", return_value=fake_ext) as m_ext, \
                 patch("services.groq_service.generate_match_explanation", return_value=fake_exp) as m_exp:
                responses = []
                def _call_an():
                    responses.append(self.client.post(f"/jobs/{jid}/analyze", headers=headers).json()["analysis"])

                t1 = threading.Thread(target=_call_an)
                t2 = threading.Thread(target=_call_an)
                t1.start()
                t2.start()
                t1.join()
                t2.join()

                self.assertEqual(len(responses), 2)
                self.assertEqual(m_ext.call_count, 1)
                self.assertEqual(m_exp.call_count, 1)
                self.assertEqual(responses[0]["match_score"], responses[1]["match_score"])
                # PostgreSQL returns a nonblocking response while the other worker holds the lock.
                if any(r.get("ai_provider_status") == "in_progress" for r in responses):
                    self.assertEqual(engine.dialect.name, "postgresql")
                    self.assertEqual(sum(r.get("ai_provider_status") == "generated" for r in responses), 1)
                    cached = self.client.post(f"/jobs/{jid}/analyze", headers=headers).json()["analysis"]
                    self.assertTrue(cached["ai_cache_hit"])
                    self.assertEqual(cached["match_score"], responses[0]["match_score"])
                    self.assertEqual(m_ext.call_count, 1)
                    self.assertEqual(m_exp.call_count, 1)
                else:
                    self.assertEqual(sum(1 for r in responses if r.get("ai_cache_hit")), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
