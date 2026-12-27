"""Automated unit tests for Stage 2.1 Atomic Skill Extraction & Association Hardening."""

import json
import unittest

from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_GENERATE_URL,
    STATUS_REVIEW_REQUIRED,
    run_stage21_local_ai_job_matching_pipeline,
)
from test_resume_evidence import STATUS_INVALID_EVIDENCE, STATUS_VERIFIED


def _mock_transport(*responses):
    queue = list(responses)

    def _fn(url, payload, timeout):
        assert url == OLLAMA_GENERATE_URL
        assert payload["model"] == DEFAULT_OLLAMA_MODEL
        return queue.pop(0)

    return _fn


class Stage21AtomicHardeningTests(unittest.TestCase):
    def test_01_atomic_skill_extraction_and_exact_aliases(self):
        resume = (
            "Built REST API services in Python and HTML interfaces.\n"
            "Designed Postgres schemas and Docker deployments."
        )
        jd = (
            "Backend Developer\n"
            "Required: Python, HTML, PostgreSQL, REST APIs, Docker."
        )
        job_json = {
            "job_title": "Backend Developer",
            "required_skills": ["Python", "HTML", "PostgreSQL", "REST APIs", "Docker"],
            "preferred_skills": [],
            "experience_requirements": [],
            "education_requirements": [],
            "responsibilities": [],
        }
        cand_json = {
            "skills": [
                {"skill": "REST API", "evidence_sentence_ids": ["S0"], "evidence_type": "work_experience"},
                {"skill": "Python", "evidence_sentence_ids": ["S0"], "evidence_type": "work_experience"},
                {"skill": "HTML", "evidence_sentence_ids": ["S0"], "evidence_type": "work_experience"},
                {"skill": "Postgres", "evidence_sentence_ids": ["S1"], "evidence_type": "work_experience"},
                {"skill": "Docker", "evidence_sentence_ids": ["S1"], "evidence_type": "work_experience"},
            ]
        }
        res = run_stage21_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(
            res["candidate_profile"]["verified_skills"],
            ["REST API", "Python", "HTML", "Postgres", "Docker"],
        )
        self.assertEqual(res["candidate_profile"]["review_skill_names"], [])
        self.assertEqual(
            res["skill_matching"]["matched_required_skills"],
            ["Python", "HTML", "PostgreSQL", "REST APIs", "Docker"],
        )

    def test_02_descriptive_phrase_and_unknown_skill_phrase_rejection(self):
        resume = (
            "Developer experienced in Python scripting and HTML page layouts.\n"
            "Worked on PostgreSQL relational database modeling, REST APIs development with Python, "
            "Docker image builds, and Quantum Loom Orchestrator."
        )
        jd = "Backend Engineer\nRequired: Python, HTML, PostgreSQL, REST APIs, Docker."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Python", "HTML", "PostgreSQL", "REST APIs", "Docker"],
            "preferred_skills": [],
            "experience_requirements": [],
            "education_requirements": [],
            "responsibilities": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Python scripting", "evidence_sentence_ids": ["S0"]},
                {"skill": "HTML page layouts", "evidence_sentence_ids": ["S0"]},
                {"skill": "PostgreSQL relational database modeling", "evidence_sentence_ids": ["S1"]},
                {"skill": "REST APIs development with Python", "evidence_sentence_ids": ["S1"]},
                {"skill": "Docker image builds", "evidence_sentence_ids": ["S1"]},
                {"skill": "Quantum Loom Orchestrator", "evidence_sentence_ids": ["S1"]},
            ]
        }
        res = run_stage21_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        # Never strip words automatically to force a match! All 6 must be flagged for review, 0 verified!
        self.assertEqual(res["candidate_profile"]["verified_skills"], [])
        self.assertEqual(
            res["candidate_profile"]["review_skill_names"],
            [
                "Python scripting",
                "HTML page layouts",
                "PostgreSQL relational database modeling",
                "REST APIs development with Python",
                "Docker image builds",
                "Quantum Loom Orchestrator",
            ],
        )
        cats = {item["skill"]: item["review_category"] for item in res["candidate_profile"]["skills_needing_review"]}
        self.assertEqual(cats["Python scripting"], "descriptive_phrase")
        self.assertEqual(cats["REST APIs development with Python"], "descriptive_phrase")
        self.assertEqual(cats["Quantum Loom Orchestrator"], "unknown_phrase")
        for row in res["evidence_validation"]:
            self.assertEqual(row["verification_status"], STATUS_REVIEW_REQUIRED)
        self.assertEqual(res["skill_matching"]["matched_required_skills"], [])
        self.assertEqual(
            res["skill_matching"]["missing_required_skills"],
            ["Python", "HTML", "PostgreSQL", "REST APIs", "Docker"],
        )

    def test_03_sentence_association_correctness_and_multiple_skills_in_one_sentence(self):
        resume = (
            "Career Objective: Aspiring engineer looking to learn Rust.\n"
            "Built Python and FastAPI microservices.\n"
            "Managed Redis clusters."
        )
        jd = "Backend Engineer\nRequired: Python, FastAPI, Redis, Docker, Rust."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Python", "FastAPI", "Redis", "Docker", "Rust"],
            "preferred_skills": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S1"]},   # valid
                {"skill": "FastAPI", "evidence_sentence_ids": ["S1"]},  # valid (same sentence)
                {"skill": "Redis", "evidence_sentence_ids": ["S1"]},    # wrong sentence pointer (Redis is in S2!)
                {"skill": "Docker", "evidence_sentence_ids": ["S99"]},  # invalid sentence ID!
                {"skill": "Rust", "evidence_sentence_ids": ["S0"]},     # objective only!
            ]
        }
        res = run_stage21_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        self.assertEqual(res["candidate_profile"]["verified_skills"], ["Python", "FastAPI"])
        self.assertEqual(res["invalid_sentence_reference_count"], 1)
        self.assertEqual(res["wrong_sentence_association_count"], 1)
        self.assertEqual(res["invalid_sentence_associations"], 2)
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Python", "FastAPI"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Redis", "Docker", "Rust"])

        by_skill = {r["skill"]: r for r in res["evidence_validation"]}
        self.assertEqual(by_skill["Python"]["verification_status"], STATUS_VERIFIED)
        self.assertEqual(by_skill["Redis"]["verification_status"], STATUS_INVALID_EVIDENCE)
        self.assertEqual(by_skill["Docker"]["verification_status"], STATUS_INVALID_EVIDENCE)
        self.assertEqual(by_skill["Rust"]["verification_status"], STATUS_INVALID_EVIDENCE)

    def test_04_project_vs_work_and_comma_vs_and_or_and_natural_language(self):
        resume = (
            "Projects:\n"
            "- Research Hub: Built Research and Development tooling using FastAPI, PostgreSQL, and Python.\n"
            "Certifications:\n"
            "- Docker Certified Associate."
        )
        jd = (
            "R&D Platform Engineer\n"
            "Required: FastAPI, PostgreSQL, Research and Development, Django OR FastAPI, Python AND SQL.\n"
            "Preferred: Docker, Kubernetes / Terraform."
        )
        job_json = {
            "job_title": "R&D Platform Engineer",
            "required_skills": [
                "FastAPI",
                "PostgreSQL",
                "Research and Development",
                "Django OR FastAPI",
                "Python AND SQL",
                "AWS AND Terraform",  # prompt contamination not in JD -> filtered!
            ],
            "preferred_skills": ["Docker", "Kubernetes / Terraform"],
            "experience_requirements": [],
            "education_requirements": [],
            "responsibilities": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Research and Development", "evidence_sentence_ids": ["S1"]},
                {"skill": "FastAPI", "evidence_sentence_ids": ["S1"]},
                {"skill": "PostgreSQL", "evidence_sentence_ids": ["S1"]},
                {"skill": "Python", "evidence_sentence_ids": ["S1"]},
                {"skill": "Docker", "evidence_sentence_ids": ["S3"]},
            ]
        }
        res = run_stage21_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        ext = res["extracted_job_requirements"]
        self.assertEqual(
            ext["required_skills"],
            ["FastAPI", "PostgreSQL", "Research and Development", "Django OR FastAPI", "Python AND SQL"],
        )
        self.assertEqual(ext["preferred_skills"], ["Docker"])
        self.assertEqual(ext["filtered_ungrounded_requirements"], ["AWS AND Terraform"])
        self.assertEqual(len(ext["requirements_needing_review"]), 1)
        self.assertEqual(ext["requirements_needing_review"][0]["requirement"], "Kubernetes / Terraform")

        # Project skills stay isolated from work_experience
        prov = res["candidate_profile"]["provenance_breakdown"]
        self.assertEqual(prov["work_experience"], [])
        self.assertEqual(prov["project"], ["Research and Development", "FastAPI", "PostgreSQL", "Python"])
        self.assertEqual(prov["certification"], ["Docker"])

        sm = res["skill_matching"]
        self.assertEqual(
            sm["matched_required_skills"],
            ["FastAPI", "PostgreSQL", "Research and Development", "Django OR FastAPI"],
        )
        self.assertEqual(sm["missing_required_skills"], ["Python AND SQL"])
        self.assertEqual(sm["matched_preferred_skills"], ["Docker"])

    def test_05_strict_list_validation_and_malformed_json(self):
        resume = "Senior Python engineer experienced with PostgreSQL."
        jd = "Lead Backend Engineer\nRequired: Python, PostgreSQL."

        # String instead of list for experience_requirements (Scenario 14 bug) MUST fail strictly!
        bad_schema_job = {
            "job_title": "Lead Backend Engineer",
            "required_skills": ["Python", "PostgreSQL"],
            "preferred_skills": [],
            "experience_requirements": "Not specified",
            "education_requirements": [],
            "responsibilities": [],
        }
        res_schema = run_stage21_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(bad_schema_job)}),
        )
        self.assertEqual(res_schema["pipeline_status"], "ERROR_INVALID_LLM_SCHEMA")
        self.assertTrue(res_schema["schema_error"])
        self.assertEqual(res_schema["skill_matching"], {})
        self.assertIn("experience_requirements", res_schema["error"])

        # Malformed JSON from Ollama
        res_json = run_stage21_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": "{broken json"}),
        )
        self.assertEqual(res_json["pipeline_status"], "ERROR_INVALID_LLM_JSON")
        self.assertEqual(res_json["skill_matching"], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
