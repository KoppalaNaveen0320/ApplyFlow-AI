"""Universal parameterized tests for deterministic compatibility scoring, education/experience alignment, provenance, and AI explanation consistency."""
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

_TMP_DIR = tempfile.mkdtemp(prefix="applyflow_compat_test_")
os.environ.setdefault("DATABASE_URL", f"sqlite:///{(Path(_TMP_DIR) / 'test_compat.db').as_posix()}")
os.environ.setdefault("UPLOAD_DIR", (Path(_TMP_DIR) / "uploads").as_posix())
os.environ.setdefault("JWT_SECRET", "test-secret-compat")

BACKEND_DIR = str(Path(__file__).resolve().parent.parent)
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient  # noqa: E402
from app import app  # noqa: E402
from models.database import Base, engine  # noqa: E402
from schemas.ai import (  # noqa: E402
    CandidateFitSummary,
    GeneratedJobDescription,
    InferredJobAndFitResult,
    JobAnalysisResult,
    MatchExplanationResult,
)
from services import compatibility_engine  # noqa: E402


def _make_profile(
    skills=None,
    experiences=None,
    educations=None,
    projects=None,
    certifications=None,
    headline=None,
    target_role=None,
    target_locations=None,
    work_style=None,
):
    return SimpleNamespace(
        headline=headline,
        summary="",
        target_role=target_role,
        target_locations=target_locations,
        work_style=work_style,
        skills=[SimpleNamespace(name=s) for s in (skills or [])],
        experiences=[SimpleNamespace(**e) for e in (experiences or [])],
        educations=[SimpleNamespace(**ed) for ed in (educations or [])],
        projects=[SimpleNamespace(**p) for p in (projects or [])],
        certifications=[SimpleNamespace(name=c) for c in (certifications or [])],
    )


def _make_job(
    title=None,
    description=None,
    company="Org",
    location="Remote",
    description_source="user_provided",
    extracted_requirements=None,
    candidate_fit_summary=None,
):
    return SimpleNamespace(
        id=1,
        title=title,
        company=company,
        location=location,
        description=description,
        description_source=description_source,
        extracted_requirements=extracted_requirements,
        candidate_fit_summary=candidate_fit_summary,
    )


class UniversalCompatibilityTests(unittest.TestCase):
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

    def test_01_parameterized_universal_scenarios_across_industries(self):
        scenarios = [
            # 1. High skill overlap with synonyms & deduplication (Tech)
            {
                "name": "high_overlap_synonyms_dedupe",
                "job": _make_job(
                    title="Senior Backend Developer",
                    description="Required Skills: Python, PostgreSQL, JavaScript, REST API\nExperience: 3+ years experience\nEducation: Bachelor's in Computer Science",
                ),
                "profile": _make_profile(
                    skills=["Py", "python", "Postgres", "JS", "RESTful API"],
                    experiences=[{"title": "Backend Engineer", "company": "CloudCo", "start_date": "2020-01", "end_date": "2024-06", "current": False, "description": "Python and PostgreSQL APIs"}],
                    educations=[{"degree": "B.S.", "field_of_study": "Computer Science", "institution": "Tech U"}],
                    target_role="Backend Developer",
                    target_locations="Remote",
                ),
                "assert_fn": lambda r: (
                    self.assertEqual(r["score_status"], "calculated"),
                    self.assertEqual(r["skills_match"], 100),
                    self.assertEqual(len(r["matching_skills"]), 4),  # Deduplicated Python!
                    self.assertEqual(r["missing_skills"], []),
                    self.assertGreaterEqual(r["match_score"], 90),
                ),
            },
            # 2. Zero skill overlap (Healthcare job vs Finance candidate) -> 0 skills match, NOT 50%
            {
                "name": "zero_overlap_healthcare_vs_finance",
                "job": _make_job(
                    title="Registered Triage Nurse",
                    description="Required Skills: Patient Care, EHR, HIPAA, Triage\nEducation: Bachelor's in Nursing\nExperience: 2+ years clinical experience",
                ),
                "profile": _make_profile(
                    skills=["Accounting", "GAAP", "Financial Modeling", "Excel"],
                    experiences=[{"title": "Staff Accountant", "company": "FinCorp", "start_date": "2020-01", "end_date": "2023-01", "current": False, "description": "GAAP financial modeling"}],
                    educations=[{"degree": "B.S.", "field_of_study": "Accounting", "institution": "Biz U"}],
                ),
                "assert_fn": lambda r: (
                    self.assertEqual(r["score_status"], "calculated"),
                    self.assertEqual(r["skills_match"], 0),
                    self.assertEqual(r["matching_skills"], []),
                    self.assertEqual(len(r["missing_required_skills"]), 4),
                    self.assertLess(r["experience_match"], 30),
                    self.assertLess(r["education_match"], 70),
                    self.assertLess(r["match_score"], 30),
                ),
            },
            # 3. Partial skill overlap + 4. Missing required skills (Retail / Operations)
            {
                "name": "partial_overlap_retail",
                "job": _make_job(
                    title="Store Operations Associate",
                    description="Required Skills: Customer Service, POS Systems, Inventory Management, Cash Handling\nPreferred Skills: Merchandising",
                ),
                "profile": _make_profile(
                    skills=["Customer Support", "Point of Sale"],  # Synonyms match Customer Service & POS Systems!
                    experiences=[{"title": "Sales Associate", "company": "ShopMart", "start_date": "2023-01", "end_date": "2024-06", "current": False, "description": "Customer service and POS checkout"}],
                ),
                "assert_fn": lambda r: (
                    self.assertEqual(len(r["matching_required_skills"]), 2),
                    self.assertEqual(len(r["missing_required_skills"]), 2),
                    self.assertEqual(len(r["missing_preferred_skills"]), 1),
                    self.assertGreater(r["skills_match"], 40),
                    self.assertLess(r["skills_match"], 70),
                ),
            },
            # 5. Only preferred skill gaps (all required skills satisfied -> high skills_match >= 80)
            {
                "name": "only_preferred_gaps",
                "job": _make_job(
                    title="Financial Analyst",
                    description="Required Skills: Financial Modeling, Excel, Budgeting\nPreferred Skills: Power BI, Tableau",
                ),
                "profile": _make_profile(
                    skills=["Financial Modeling", "Microsoft Excel", "Budgeting"],
                ),
                "assert_fn": lambda r: (
                    self.assertEqual(r["missing_required_skills"], []),
                    self.assertEqual(len(r["matching_required_skills"]), 3),
                    self.assertEqual(len(r["missing_preferred_skills"]), 2),
                    self.assertEqual(r["skills_match"], 85),
                ),
            },
            # 6. Incomplete requirements & 7. No description -> insufficient_data, match_score is None (never 50%!)
            {
                "name": "incomplete_requirements",
                "job": _make_job(title="General Helper", description="Join our friendly local team today! Apply online."),
                "profile": _make_profile(skills=["Python", "SQL"]),
                "assert_fn": lambda r: (
                    self.assertEqual(r["score_status"], "insufficient_data"),
                    self.assertEqual(r["data_sufficiency"], "incomplete_job"),
                    self.assertIsNone(r["match_score"]),
                    self.assertIsNone(r["skills_match"]),
                ),
            },
            {
                "name": "no_description",
                "job": _make_job(title="Operations Manager", description=None),
                "profile": _make_profile(skills=["Logistics"]),
                "assert_fn": lambda r: (
                    self.assertEqual(r["score_status"], "insufficient_data"),
                    self.assertEqual(r["data_sufficiency"], "insufficient_data"),
                    self.assertIsNone(r["match_score"]),
                ),
            },
            # 8, 9, 10, 11. Provenance preservation across employer_verified, user_provided, partial, ai_inferred
            {
                "name": "employer_verified_provenance",
                "job": _make_job(
                    title="Marketing Coordinator",
                    description="Required Skills: SEO, Google Analytics, Copywriting",
                    description_source="employer_verified",
                ),
                "profile": _make_profile(skills=["SEO", "Copywriting"]),
                "assert_fn": lambda r: (
                    self.assertEqual(r["description_source"], "employer_verified"),
                    self.assertFalse(r["is_ai_inferred"]),
                ),
            },
            {
                "name": "partial_provenance",
                "job": _make_job(
                    title="UX Designer",
                    description="Required Skills: Figma, Wireframing, Prototyping",
                    description_source="partial",
                ),
                "profile": _make_profile(skills=["Figma"]),
                "assert_fn": lambda r: self.assertEqual(r["description_source"], "partial"),
            },
            # 12. Candidate with incomplete profile -> warns clearly
            {
                "name": "incomplete_candidate_profile",
                "job": _make_job(
                    title="Data Analyst",
                    description="Required Skills: SQL, Python, Tableau\nEducation: Bachelor's Degree\nExperience: 2+ years",
                ),
                "profile": _make_profile(),
                "assert_fn": lambda r: (
                    self.assertEqual(r["data_sufficiency"], "incomplete_profile"),
                    self.assertEqual(r["match_score"], 0),
                    self.assertIn("unentered profile data", r["data_sufficiency_message"].lower()),
                ),
            },
            # 13. Candidate with higher education than required (Master's vs High School / Bachelor's -> 100%)
            {
                "name": "higher_education_satisfies_lower",
                "job": _make_job(
                    title="Junior Data Engineer",
                    description="Required Skills: Python, SQL\nEducation: Associate's Degree or High School Diploma in Computer Science",
                ),
                "profile": _make_profile(
                    skills=["Python", "SQL"],
                    educations=[{"degree": "M.S.", "field_of_study": "Computer Science", "institution": "State U"}],
                ),
                "assert_fn": lambda r: (
                    self.assertEqual(r["education_match"], 100),
                    self.assertEqual(r["education_alignment"]["status"], "exceeds_or_meets_requirement"),
                ),
            },
            # 14. Candidate with relevant internship vs senior role vs entry role
            {
                "name": "internship_vs_senior_role",
                "job": _make_job(
                    title="Senior Product Designer",
                    description="Required Skills: Figma, Design Systems, UX Research\nExperience: 5+ years product design experience",
                ),
                "profile": _make_profile(
                    skills=["Figma", "Design Systems", "UX Research"],
                    experiences=[{"title": "Product Design Intern", "company": "StudioX", "start_date": "2024-06", "end_date": "2024-09", "current": False, "description": "Figma and design systems"}],
                ),
                "assert_fn": lambda r: (
                    self.assertEqual(r["experience_alignment"]["status"], "internship_limited_professional"),
                    self.assertEqual(r["experience_match"], 50),
                ),
            },
            {
                "name": "internship_for_entry_role",
                "job": _make_job(
                    title="Entry-Level Product Designer",
                    description="Required Skills: Figma, Prototyping\nExperience: 0-1 years or internship experience",
                ),
                "profile": _make_profile(
                    skills=["Figma", "Prototyping"],
                    experiences=[{"title": "UX Design Intern", "company": "StudioX", "start_date": "2024-06", "end_date": "2024-09", "current": False, "description": "Figma prototyping"}],
                ),
                "assert_fn": lambda r: (
                    self.assertEqual(r["experience_alignment"]["status"], "internship_aligned"),
                    self.assertGreaterEqual(r["experience_match"], 80),
                ),
            },
            # 15. Candidate with unrelated work experience & project-only nuance
            {
                "name": "no_relevant_experience",
                "job": _make_job(
                    title="Cloud Security Engineer",
                    description="Required Skills: AWS, Security, Kubernetes, Terraform\nExperience: 3+ years",
                ),
                "profile": _make_profile(
                    skills=["AWS"],
                    experiences=[{"title": "Line Cook", "company": "Bistro", "start_date": "2020-01", "end_date": "2024-01", "current": False, "description": "Kitchen prep"}],
                ),
                "assert_fn": lambda r: (
                    self.assertEqual(r["experience_alignment"]["status"], "unrelated_experience"),
                    self.assertLessEqual(r["experience_match"], 20),
                ),
            },
        ]

        for sc in scenarios:
            with self.subTest(scenario=sc["name"]):
                res1 = compatibility_engine.compute_compatibility(
                    sc["job"], sc["profile"], [], ai_cfg={"provider": "groq", "model": "openai/gpt-oss-120b", "configured": True, "status": "configured"}
                )
                res2 = compatibility_engine.compute_compatibility(
                    sc["job"], sc["profile"], [], ai_cfg={"provider": "groq", "model": "openai/gpt-oss-120b", "configured": True, "status": "configured"}
                )
                # Identical inputs MUST produce identical scores & lists
                self.assertEqual(res1["match_score"], res2["match_score"])
                self.assertEqual(res1["matching_skills"], res2["matching_skills"])
                self.assertEqual(res1["missing_skills"], res2["missing_skills"])
                sc["assert_fn"](res1)

    def test_02_api_end_to_end_ai_inferred_and_groq_consistency(self):
        reg = self.client.post(
            "/auth/register/",
            json={"email": "univ_compat_api@example.com", "full_name": "Compat Tester", "password": "Password123!"},
        )
        self.assertEqual(reg.status_code, 201)
        headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

        # Software engineer applying to a Customer/Retail role -> 0 skill matches, 4 required gaps
        self.client.post(
            "/profile/",
            headers=headers,
            json={
                "headline": "Full Stack Engineer",
                "skills": [{"name": "Python", "level": 5}, {"name": "React", "level": 4}],
                "educations": [{"institution": "Uni", "degree": "B.S.", "field_of_study": "Computer Science", "end_year": 2023}],
            },
        )
        created = self.client.post(
            "/jobs/",
            headers=headers,
            json={"url": "https://forms.gle/exampleRetailCheck", "extract": False},
        )
        self.assertEqual(created.status_code, 201)
        jid = created.json()["id"]

        # Empty description analyze returns 422 (no fake 50% score)
        r422 = self.client.post(f"/jobs/{jid}/analyze", headers=headers)
        self.assertEqual(r422.status_code, 422)

        fake_inferred = InferredJobAndFitResult(
            job_description=GeneratedJobDescription(
                job_title="Store Operations Associate",
                role_summary="Manage front-end checkout and store inventory.",
                responsibilities=["Serve customers", "Handle cash and POS"],
                required_skills=["Customer Service", "POS Systems", "Cash Handling", "Inventory Management"],
                preferred_skills=["Merchandising"],
                education_requirements=["High School Diploma"],
                experience_requirements=["0-2 years retail experience"],
                technical_tools=[],
            ),
            candidate_fit=CandidateFitSummary(
                fit_summary="Candidate has zero verified retail skills and 4 missing required skills.",
                matching_skills=["Python"],  # Intentionally mismatched from deterministic result to verify backend overrides!
                missing_skills=[],
                experience_and_projects_highlights=[],
                unverified_qualifications=["No POS or cash handling experience listed"],
                improvement_suggestions=["Gain POS/customer service experience if targeting store roles"],
            ),
        )
        with patch.dict(os.environ, {"AI_PROVIDER": "groq", "GROQ_API_KEY": "gsk_test_12345678", "GROQ_MODEL": "openai/gpt-oss-120b"}):
            with patch("services.job_extractor.extract_from_url", return_value={"url_status": "valid", "extraction_status": "partial", "title": "Store Operations Associate", "metadata": {}}), \
                 patch("services.groq_service.generate_inferred_job_and_fit", return_value=fake_inferred):
                gen = self.client.post(
                    f"/jobs/{jid}/generate-description",
                    headers=headers,
                    json={"title": "Store Operations Associate", "try_extract_first": False},
                )
                self.assertEqual(gen.status_code, 200)
                job_after_gen = gen.json()["job"]
                a_gen = job_after_gen["analysis"]
                fit_gen = job_after_gen["candidate_fit_summary"]

                # Backend MUST enforce exact deterministic consistency across analysis & candidate_fit_summary
                self.assertEqual(a_gen["matching_skills"], [])
                self.assertEqual(len(a_gen["missing_required_skills"]), 4)
                self.assertEqual(len(a_gen["missing_preferred_skills"]), 1)
                self.assertEqual(len(a_gen["missing_skills"]), 5)
                self.assertEqual(fit_gen["matching_skills"], a_gen["matching_skills"])
                self.assertEqual(fit_gen["missing_skills"], a_gen["missing_skills"])
                self.assertEqual(fit_gen["missing_required_skills"], a_gen["missing_required_skills"])
                self.assertEqual(a_gen["education_match"], 100)  # B.S. satisfies High School Diploma!

            # Contradictory Groq /analyze response ("0 gaps") must be corrected to agree with deterministic gaps
            contradictory_exp = MatchExplanationResult(
                summary="Analysis summary.",
                matching_skills_explanation="Looks fine.",
                missing_skills_explanation="There are no missing skills or no gaps found.",
                experience_observations="Limited retail experience.",
                resume_recommendation_reasoning="No resume uploaded.",
            )
            fake_ext = JobAnalysisResult(
                job_title="Store Operations Associate",
                required_skills=["Customer Service", "POS Systems", "Cash Handling", "Inventory Management"],
                preferred_skills=["Merchandising"],
            )
            with patch("services.groq_service.analyze_job_description", return_value=fake_ext), \
                 patch("services.groq_service.generate_match_explanation", return_value=contradictory_exp):
                self.client.patch(f"/jobs/{jid}", headers=headers, json={"location": "Austin, TX"})  # invalidate ai cache cleanly
                an_res = self.client.post(f"/jobs/{jid}/analyze", headers=headers)
                self.assertEqual(an_res.status_code, 200)
                an = an_res.json()["analysis"]
                self.assertNotIn("no gaps found", an["ai_explanation"]["missing_skills_explanation"].lower())
                self.assertIn("Missing required skills (4)", an["ai_explanation"]["missing_skills_explanation"])
                self.assertIn("0 verified profile/resume skills matched", an["ai_explanation"]["matching_skills_explanation"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
