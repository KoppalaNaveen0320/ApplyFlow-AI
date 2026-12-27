"""Comprehensive unit tests for the isolated Resume Evidence Validation Engine
and its integration with the deterministic AND/OR skill validation prototype.
"""

import unittest

from test_resume_evidence import (
    STATUS_INVALID_EVIDENCE,
    STATUS_UNVERIFIED,
    STATUS_VERIFIED,
    EvidenceValidationError,
    validate_resume_evidence,
)
from test_skill_matching import validate_skill_matching


class ResumeEvidenceValidationTests(unittest.TestCase):
    PROMPT_RESUME = "Developed REST APIs using Python and FastAPI. Designed PostgreSQL database schemas."

    def test_01_prompt_example_and_output_structure(self):
        res = validate_resume_evidence(
            self.PROMPT_RESUME,
            ["Python", "FastAPI", "PostgreSQL", "AWS"],
            {
                "Python": "Developed REST APIs using Python",
                "FastAPI": "Developed REST APIs using Python and FastAPI",
                "PostgreSQL": "Designed PostgreSQL database schemas",
                "AWS": "Experienced in AWS cloud services",
            },
        )
        self.assertEqual(res["verified_skills"], ["Python", "FastAPI", "PostgreSQL"])
        self.assertEqual(res["unverified_skills"], ["AWS"])
        self.assertEqual(res["invalid_evidence_skills"], [])

        by_skill = {item["skill"]: item for item in res["results"]}
        for skill in ["Python", "FastAPI", "PostgreSQL"]:
            self.assertEqual(by_skill[skill]["verification_status"], STATUS_VERIFIED)
            self.assertTrue(by_skill[skill]["evidence_exists"])
            self.assertIn("not proficiency", by_skill[skill]["verification_reason"])

        aws = by_skill["AWS"]
        self.assertEqual(aws["verification_status"], STATUS_UNVERIFIED)
        self.assertFalse(aws["evidence_exists"])
        self.assertEqual(aws["evidence_snippet"], "Experienced in AWS cloud services")

    def test_02_exact_and_case_insensitive_evidence_matches(self):
        res = validate_resume_evidence(
            self.PROMPT_RESUME,
            ["python", "FASTAPI"],
            {
                "python": "developed rest apis using python",
                "FASTAPI": "DEVELOPED REST APIS USING PYTHON AND FASTAPI",
            },
        )
        self.assertEqual(res["verified_skills"], ["python", "FASTAPI"])
        self.assertTrue(all(r["evidence_exists"] for r in res["results"]))
        # Preserves original resume casing in matched_resume_excerpt
        self.assertEqual(
            res["results"][0]["snippet_checks"][0]["matched_resume_excerpt"],
            "Developed REST APIs using Python",
        )

    def test_03_whitespace_variations_and_original_preservation(self):
        messy_resume = "Developed   REST\t\tAPIs\n  using   Python   and FastAPI.\n  Designed   PostgreSQL   database schemas."
        res = validate_resume_evidence(
            messy_resume,
            ["Python", "PostgreSQL"],
            {
                "Python": "  Developed  REST   APIs using Python   and FastAPI. ",
                "PostgreSQL": "\tDesigned PostgreSQL\n database schemas.",
            },
        )
        self.assertEqual(res["verified_skills"], ["Python", "PostgreSQL"])
        self.assertEqual(
            res["results"][1]["snippet_checks"][0]["matched_resume_excerpt"],
            "Designed   PostgreSQL   database schemas.",
        )

    def test_04_fabricated_and_absent_evidence_rejected(self):
        res = validate_resume_evidence(
            self.PROMPT_RESUME,
            ["AWS", "Docker", "Kubernetes", "Python"],
            {
                "AWS": "Experienced in AWS cloud services",
                "Docker": "Developed REST APIs using Python and Docker",  # subtle fabrication
                "Kubernetes": "Managed Kubernetes clusters in production",
                "Python": "Developed REST APIs using Python",
            },
        )
        self.assertEqual(res["verified_skills"], ["Python"])
        self.assertEqual(res["unverified_skills"], ["AWS", "Docker", "Kubernetes"])
        for item in res["results"]:
            if item["skill"] in ("AWS", "Docker", "Kubernetes"):
                self.assertFalse(item["evidence_exists"])
                self.assertEqual(item["verification_status"], STATUS_UNVERIFIED)

    def test_05_empty_and_missing_evidence(self):
        res = validate_resume_evidence(
            self.PROMPT_RESUME,
            ["Python", "FastAPI", "PostgreSQL"],
            {
                "Python": "",
                "FastAPI": "   \t\n  ",
                # PostgreSQL intentionally missing from evidence_map
            },
        )
        self.assertEqual(res["verified_skills"], [])
        self.assertEqual(res["invalid_evidence_skills"], ["Python", "FastAPI", "PostgreSQL"])
        for item in res["results"]:
            self.assertFalse(item["evidence_exists"])
            self.assertEqual(item["verification_status"], STATUS_INVALID_EVIDENCE)

    def test_06_missing_extracted_skills(self):
        res = validate_resume_evidence(self.PROMPT_RESUME, [], {})
        self.assertEqual(res["verified_skills"], [])
        self.assertEqual(res["unverified_skills"], [])
        self.assertEqual(res["invalid_evidence_skills"], [])
        self.assertEqual(res["results"], [])
        self.assertEqual(res["summary"]["total_extracted_skills"], 0)

    def test_07_duplicate_skills_and_aliases(self):
        resume = "Designed Postgres database schemas and built REST API services."
        res = validate_resume_evidence(
            resume,
            ["PostgreSQL", "Postgres", "postgresql", "REST APIs", "RESTful API"],
            {
                "PostgreSQL": "Designed Postgres database schemas",
                "REST APIs": "built REST API services",
            },
        )
        # Deduplicated by canonical normalized skill without duplicates in verified_skills
        self.assertEqual(res["verified_skills"], ["PostgreSQL", "REST APIs"])
        self.assertEqual(res["summary"]["total_extracted_skills"], 2)

    def test_08_similar_but_unrelated_skill_names(self):
        resume = (
            "Built enterprise Java backends and PostgreSQL queries. "
            "Maintained C++ modules, Node.js workers, CI/CD pipelines, and ASP.NET services."
        )
        res = validate_resume_evidence(
            resume,
            ["JavaScript", "SQL", "C", "F#", ".NET", "Node", "Java", "C++", "Node.js", "CI/CD", "ASP.NET"],
            {
                # Real resume quotes, but wrong/unrelated extracted skill names!
                "JavaScript": "Built enterprise Java backends",
                "SQL": "PostgreSQL queries",
                "C": "Maintained C++ modules",
                "F#": "Maintained C++ modules",
                ".NET": "ASP.NET services",
                "Node": "Node.js workers",
                # Real resume quotes matching exact skills
                "Java": "Built enterprise Java backends",
                "C++": "Maintained C++ modules",
                "Node.js": "Node.js workers",
                "CI/CD": "CI/CD pipelines",
                "ASP.NET": "ASP.NET services",
            },
        )
        self.assertEqual(res["verified_skills"], ["Java", "C++", "Node.js", "CI/CD", "ASP.NET"])
        self.assertEqual(
            res["invalid_evidence_skills"],
            ["JavaScript", "SQL", "C", "F#", ".NET", "Node"],
        )
        by_skill = {item["skill"]: item for item in res["results"]}
        for bad_skill in ["JavaScript", "SQL", "C", ".NET", "Node"]:
            self.assertTrue(by_skill[bad_skill]["evidence_exists"])
            self.assertEqual(by_skill[bad_skill]["verification_status"], STATUS_INVALID_EVIDENCE)

    def test_09_multiple_evidence_snippets(self):
        resume = "Developed Python microservices. Automated ETL jobs using Python and SQL."
        res_ok = validate_resume_evidence(
            resume,
            ["Python"],
            {"Python": ["Developed Python microservices", "Automated ETL jobs using Python"]},
        )
        self.assertEqual(res_ok["verified_skills"], ["Python"])
        self.assertEqual(len(res_ok["results"][0]["snippet_checks"]), 2)
        self.assertTrue(all(c["exists_in_resume"] for c in res_ok["results"][0]["snippet_checks"]))

        # One genuine snippet + one fabricated snippet must NOT pass verification
        res_mixed = validate_resume_evidence(
            resume,
            ["Python"],
            {"Python": ["Developed Python microservices", "Led Python architecture at NASA"]},
        )
        self.assertEqual(res_mixed["verified_skills"], [])
        self.assertEqual(res_mixed["unverified_skills"], ["Python"])
        self.assertFalse(res_mixed["results"][0]["evidence_exists"])
        self.assertTrue(res_mixed["results"][0]["snippet_checks"][0]["exists_in_resume"])
        self.assertFalse(res_mixed["results"][0]["snippet_checks"][1]["exists_in_resume"])

    def test_10_empty_resume(self):
        for empty_resume in ["", "   \n\t  "]:
            with self.subTest(resume=empty_resume):
                res = validate_resume_evidence(
                    empty_resume,
                    ["Python", "AWS"],
                    {"Python": "Developed Python", "AWS": ""},
                )
                self.assertEqual(res["verified_skills"], [])
                self.assertEqual(res["unverified_skills"], ["Python"])
                self.assertEqual(res["invalid_evidence_skills"], ["AWS"])

    def test_11_invalid_input_types(self):
        bad_calls = [
            (None, ["Python"], {"Python": "Python"}),
            (123, ["Python"], {"Python": "Python"}),
            ("Python", "Python", {"Python": "Python"}),
            ("Python", [None], {"Python": "Python"}),
            ("Python", ["   "], {"": "Python"}),
            ("Python", ["Python"], None),
            ("Python", ["Python"], ["Python"]),
            ("Python", ["Python"], {123: "Python"}),
            ("Python", ["Python"], {"Python": 123}),
            ("Python", ["Python"], {"Python": [123]}),
        ]
        for resume, skills, ev_map in bad_calls:
            with self.subTest(resume=resume, skills=skills, ev_map=ev_map):
                with self.assertRaises(EvidenceValidationError):
                    validate_resume_evidence(resume, skills, ev_map)  # type: ignore[arg-type]

    def test_12_integration_with_and_or_skill_validation_engine(self):
        # LLM claims AWS (fabricated) and JavaScript (invalid evidence citing Java) alongside genuine Python/FastAPI/PostgreSQL
        resume = (
            "Developed REST APIs using Python and FastAPI. "
            "Designed PostgreSQL database schemas and maintained Java services."
        )
        llm_skills = ["Python", "FastAPI", "PostgreSQL", "AWS", "JavaScript"]
        evidence_map = {
            "Python": "Developed REST APIs using Python",
            "FastAPI": "Developed REST APIs using Python and FastAPI",
            "PostgreSQL": "Designed PostgreSQL database schemas",
            "AWS": "Deployed scalable AWS ECS clusters",
            "JavaScript": "maintained Java services",
        }

        ev_result = validate_resume_evidence(resume, llm_skills, evidence_map)
        self.assertEqual(ev_result["verified_skills"], ["Python", "FastAPI", "PostgreSQL"])
        self.assertEqual(ev_result["unverified_skills"], ["AWS"])
        self.assertEqual(ev_result["invalid_evidence_skills"], ["JavaScript"])

        # Pass ONLY verified_skills into existing AND/OR validator without modifying test_skill_matching.py
        match_result = validate_skill_matching(
            required_skills=[
                "Python AND (Django OR FastAPI)",
                "AWS AND Docker",
                "JavaScript OR TypeScript",
            ],
            preferred_skills=[
                "Postgres",
                "Kubernetes OR Terraform",
            ],
            candidate_skills=ev_result["verified_skills"],
        )
        self.assertEqual(match_result["matched_required_skills"], ["Python AND (Django OR FastAPI)"])
        self.assertEqual(
            match_result["missing_required_skills"],
            ["AWS AND Docker", "JavaScript OR TypeScript"],
        )
        self.assertEqual(match_result["matched_preferred_skills"], ["Postgres"])
        self.assertEqual(match_result["missing_preferred_skills"], ["Kubernetes OR Terraform"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
