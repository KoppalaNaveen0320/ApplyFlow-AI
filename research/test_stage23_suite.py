"""Automated unit tests for Stage 2.3 Deterministic Logic & Extraction Error Hardening."""

import json
import unittest

from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_GENERATE_URL,
    run_stage23_local_ai_job_matching_pipeline,
)
from test_resume_evidence import STATUS_INVALID_EVIDENCE, STATUS_VERIFIED


def _mock_transport(*responses):
    queue = list(responses)

    def _fn(url, payload, timeout):
        assert url == OLLAMA_GENERATE_URL
        assert payload["model"] == DEFAULT_OLLAMA_MODEL
        return queue.pop(0)

    return _fn


class Stage23DeterministicAndExtractionTests(unittest.TestCase):
    def test_01_and_or_expressions_and_deterministic_reconciliation(self):
        resume = "Developed data pipelines using Python, SQL, and Docker."
        jd = (
            "Data Platform Engineer\n"
            "Required: Python and SQL, Docker and AWS.\n"
            "Preferred: Django or FastAPI, Docker or Podman."
        )
        # Simulate qwen2.5:3b flattening AND clauses and splitting OR / dropping FastAPI
        job_json = {
            "job_title": "Data Platform Engineer",
            "required_skills": ["Python", "SQL", "Docker", "AWS"],
            "preferred_skills": ["Django", "Docker", "Podman"],
            "experience_requirements": [],
            "education_requirements": [],
            "responsibilities": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S0"]},
                {"skill": "SQL", "evidence_sentence_ids": ["S0"]},
                {"skill": "Docker", "evidence_sentence_ids": ["S0"]},
            ]
        }
        res = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        ext = res["extracted_job_requirements"]
        self.assertEqual(ext["required_skills"], ["Python AND SQL", "Docker AND AWS"])
        self.assertEqual(ext["preferred_skills"], ["Django OR FastAPI", "Docker OR Podman"])
        self.assertEqual(len(ext["deterministic_logic_reconciliations"]), 4)

        sm = res["skill_matching"]
        # Docker alone MUST NOT satisfy "Docker AND AWS"; Python+SQL satisfies "Python AND SQL"
        self.assertEqual(sm["matched_required_skills"], ["Python AND SQL"])
        self.assertEqual(sm["missing_required_skills"], ["Docker AND AWS"])
        # Docker satisfies "Docker OR Podman"
        self.assertEqual(sm["matched_preferred_skills"], ["Docker OR Podman"])
        self.assertEqual(sm["missing_preferred_skills"], ["Django OR FastAPI"])

    def test_02_nested_logical_expressions_and_comma_lists_not_merged(self):
        resume = "Backend engineer using Python, FastAPI, PostgreSQL, and Research and Development."
        jd = (
            "R&D Backend Engineer\n"
            "Overview: We rely heavily on Python and FastAPI across teams.\n"
            "Required: Python AND (Django OR FastAPI), PostgreSQL, Research and Development.\n"
            "Preferred: Redis, GraphQL."
        )
        job_json = {
            "job_title": "R&D Backend Engineer",
            "required_skills": [
                "Python AND (Django OR FastAPI)",
                "PostgreSQL",
                "Research and Development",
            ],
            "preferred_skills": ["Redis", "GraphQL"],
            "experience_requirements": [],
            "education_requirements": [],
            "responsibilities": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S0"]},
                {"skill": "FastAPI", "evidence_sentence_ids": ["S0"]},
                {"skill": "PostgreSQL", "evidence_sentence_ids": ["S0"]},
                {"skill": "Research and Development", "evidence_sentence_ids": ["S0"]},
            ]
        }
        res = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        ext = res["extracted_job_requirements"]
        self.assertEqual(
            ext["required_skills"],
            ["Python AND (Django OR FastAPI)", "PostgreSQL", "Research and Development"],
        )
        self.assertEqual(ext["preferred_skills"], ["Redis", "GraphQL"])
        self.assertEqual(
            res["skill_matching"]["matched_required_skills"],
            ["Python AND (Django OR FastAPI)", "PostgreSQL", "Research and Development"],
        )

    def test_03_missing_candidate_skills_and_explicit_recovery_without_submatch_fps(self):
        resume = (
            "Experience:\n"
            "- Built Java services with Spring Boot.\n"
            "- Maintained Flask prototypes and REST APIs."
        )
        jd = "Backend Engineer\nRequired: Java, Spring Boot, Flask, REST APIs, Kubernetes."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Java", "Spring Boot", "Flask", "REST APIs", "Kubernetes"],
            "preferred_skills": [],
        }
        # Mock LLM drops Flask and REST APIs completely
        cand_json = {
            "skills": [
                {"skill": "Java", "evidence_sentence_ids": ["S1"]},
                {"skill": "Spring Boot", "evidence_sentence_ids": ["S1"]},
            ]
        }
        res = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        cp = res["candidate_profile"]
        # Explicit verbatim Flask and REST APIs recovered; Spring NOT falsely recovered from "Spring Boot"; Kubernetes remains missing!
        self.assertEqual(sorted(cp["deterministically_recovered_skills"]), ["Flask", "REST APIs"])
        self.assertNotIn("Spring", cp["verified_skills"])
        self.assertEqual(
            res["skill_matching"]["matched_required_skills"],
            ["Java", "Spring Boot", "Flask", "REST APIs"],
        )
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Kubernetes"])

    def test_04_objective_only_skills_never_verified_or_recovered(self):
        resume = (
            "Career Objective: Aspiring systems developer seeking a role to learn Rust, Kubernetes, and Kafka.\n"
            "Experience: Developed REST APIs in Python using SQLite databases."
        )
        jd = "Systems Backend Engineer\nRequired: Rust, Kubernetes, Python.\nPreferred: Kafka, SQLite."
        job_json = {
            "job_title": "Systems Backend Engineer",
            "required_skills": ["Rust", "Kubernetes", "Python"],
            "preferred_skills": ["Kafka", "SQLite"],
        }
        cand_json = {
            "skills": [
                {"skill": "Rust", "evidence_sentence_ids": ["S0"]},
                {"skill": "Kubernetes", "evidence_sentence_ids": ["S0"]},
                {"skill": "Python", "evidence_sentence_ids": ["S1"]},
            ]
        }
        res = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        cp = res["candidate_profile"]
        # Rust/Kubernetes from S0 [objective] blocked cleanly; Kafka NOT recovered from S0; Python & SQLite verified from S1!
        self.assertEqual(sorted(cp["verified_skills"]), ["Python", "REST APIs", "SQLite"])
        self.assertEqual(sorted(cp["invalid_evidence_skills"]), ["Kubernetes", "Rust"])
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Python"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Rust", "Kubernetes"])
        self.assertEqual(res["skill_matching"]["matched_preferred_skills"], ["SQLite"])

    def test_05_project_vs_technical_skills_list_and_proficiency_non_assumption(self):
        resume = (
            "Technical Skills: Redis, Terraform\n"
            "Projects:\n"
            "- Vision Hub: Built inference workers with PyTorch and Docker.\n"
            "Experience:\n"
            "- Software Engineer building FastAPI APIs."
        )
        jd = "Platform Engineer\nRequired: FastAPI, PyTorch, Docker, Redis."
        job_json = {
            "job_title": "Platform Engineer",
            "required_skills": ["FastAPI", "PyTorch", "Docker", "Redis"],
            "preferred_skills": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Redis", "evidence_sentence_ids": ["S0"]},
                {"skill": "Terraform", "evidence_sentence_ids": ["S0"]},
                {"skill": "PyTorch", "evidence_sentence_ids": ["S2"]},
                {"skill": "Docker", "evidence_sentence_ids": ["S2"]},
                {"skill": "FastAPI", "evidence_sentence_ids": ["S4"]},
            ]
        }
        res = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        ps = res["candidate_profile"]["provenance_summary"]
        self.assertEqual(ps["demonstrated_experience_skills"], ["FastAPI"])
        self.assertEqual(ps["project_based_skills"], ["PyTorch", "Docker"])
        self.assertEqual(ps["listed_technical_skills"], ["Redis", "Terraform"])
        self.assertFalse(ps["proficiency_verified"])
        for ev in res["evidence_validation"]:
            self.assertFalse(ev["proficiency_verified"])

    def test_06_fabricated_evidence_and_malformed_model_output_rejected(self):
        resume = "Senior developer using Go and PostgreSQL."
        jd = "Backend Engineer\nRequired: Go, Python, PostgreSQL."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Go", "Python", "PostgreSQL"],
            "preferred_skills": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Go", "evidence_sentence_ids": ["S0"]},
                {"skill": "Python", "evidence_sentence_ids": ["S0"]},     # Python NOT in S0!
                {"skill": "Java", "evidence_sentence_ids": ["S99"]},      # Nonexistent sentence ID!
            ]
        }
        res = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        self.assertEqual(sorted(res["candidate_profile"]["verified_skills"]), ["Go", "PostgreSQL"])
        self.assertEqual(sorted(res["candidate_profile"]["invalid_evidence_skills"]), ["Java", "Python"])
        self.assertEqual(res["invalid_sentence_reference_count"], 1)
        self.assertEqual(res["wrong_sentence_association_count"], 1)
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Go", "PostgreSQL"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Python"])

        by_skill = {r["skill"]: r for r in res["evidence_validation"]}
        self.assertEqual(by_skill["Go"]["verification_status"], STATUS_VERIFIED)
        self.assertEqual(by_skill["Python"]["verification_status"], STATUS_INVALID_EVIDENCE)
        self.assertEqual(by_skill["Java"]["verification_status"], STATUS_INVALID_EVIDENCE)

        # Malformed requirement expression from LLM
        bad_req = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport(
                {"response": json.dumps({"job_title": "Eng", "required_skills": ["Go XOR Python"], "preferred_skills": []})}
            ),
        )
        self.assertEqual(bad_req["pipeline_status"], "ERROR_INVALID_REQUIREMENT")
        self.assertEqual(bad_req["skill_matching"], {})

        # Invalid JSON / Schema
        bad_json = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": "{invalid"}),
        )
        self.assertEqual(bad_json["pipeline_status"], "ERROR_INVALID_LLM_JSON")
        self.assertEqual(bad_json["skill_matching"], {})

        bad_schema = run_stage23_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport(
                {
                    "response": json.dumps(
                        {
                            "job_title": "Eng",
                            "required_skills": ["Go"],
                            "preferred_skills": [],
                            "experience_requirements": "2 years",
                        }
                    )
                }
            ),
        )
        self.assertEqual(bad_schema["pipeline_status"], "ERROR_INVALID_LLM_SCHEMA")
        self.assertTrue(bad_schema["schema_error"])
        self.assertEqual(bad_schema["skill_matching"], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
