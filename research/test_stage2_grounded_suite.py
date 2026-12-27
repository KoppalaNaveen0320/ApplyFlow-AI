"""Automated unit tests for Stage 2 Deterministic Sentence Indexing,
Provenance Separation, JD Grounding, and Prompt-Contamination Guardrails.
"""

import json
import unittest

from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_GENERATE_URL,
    run_grounded_local_ai_job_matching_pipeline,
    split_resume_into_sentences,
)
from test_resume_evidence import STATUS_INVALID_EVIDENCE, STATUS_VERIFIED


def _mock_transport(*responses):
    queue = list(responses)

    def _fn(url, payload, timeout):
        assert url == OLLAMA_GENERATE_URL
        assert payload["model"] == DEFAULT_OLLAMA_MODEL
        return queue.pop(0)

    return _fn


class Stage2GroundedPipelineTests(unittest.TestCase):
    def test_01_exact_sentence_reconstruction_and_multiple_skills_in_one_sentence(self):
        resume = (
            "Developed REST APIs using Python and FastAPI. "
            "Designed PostgreSQL database schemas.\n"
            "Built ASP.NET and Node.js tools."
        )
        sentences = split_resume_into_sentences(resume)
        self.assertEqual([s["id"] for s in sentences], ["S0", "S1", "S2"])
        self.assertEqual(sentences[0]["text"], "Developed REST APIs using Python and FastAPI.")
        self.assertEqual(sentences[1]["text"], "Designed PostgreSQL database schemas.")
        # Dots inside ASP.NET and Node.js must never cause bogus sentence splits
        self.assertEqual(sentences[2]["text"], "Built ASP.NET and Node.js tools.")
        for s in sentences:
            self.assertIn(s["text"], resume)

        jd = "Backend Engineer\nRequired: Python AND (Django OR FastAPI), PostgreSQL.\nPreferred: Node.js."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Python AND (Django OR FastAPI)", "PostgreSQL"],
            "preferred_skills": ["Node.js"],
            "experience_requirements": [],
            "education_requirements": [],
            "responsibilities": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S0"], "evidence_type": "work_experience"},
                {"skill": "FastAPI", "evidence_sentence_ids": ["S0"], "evidence_type": "work_experience"},
                {"skill": "PostgreSQL", "evidence_sentence_ids": ["S1"], "evidence_type": "work_experience"},
                {"skill": "Node.js", "evidence_sentence_ids": ["S2"], "evidence_type": "work_experience"},
            ]
        }
        res = run_grounded_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(res["candidate_profile"]["verified_skills"], ["Python", "FastAPI", "PostgreSQL", "Node.js"])
        # Evidence text resolved strictly from original resume sentences
        self.assertEqual(
            res["candidate_profile"]["resolved_evidence_map"]["Python"],
            ["Developed REST APIs using Python and FastAPI."],
        )
        self.assertEqual(
            res["skill_matching"]["matched_required_skills"],
            ["Python AND (Django OR FastAPI)", "PostgreSQL"],
        )
        self.assertEqual(res["skill_matching"]["matched_preferred_skills"], ["Node.js"])

    def test_02_invalid_sentence_ids_and_wrong_sentence_associations_rejected(self):
        resume = (
            "Developed REST APIs using Python and FastAPI.\n"
            "Collaborated with frontend developers.\n"
            "Built caching layers using Redis."
        )
        jd = "Backend Engineer\nRequired: Python, AWS, Docker, FastAPI."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Python", "AWS", "Docker", "FastAPI"],
            "preferred_skills": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S0"]},            # valid
                {"skill": "AWS", "evidence_sentence_ids": ["S2"]},               # exists, but mentions Redis, NOT AWS!
                {"skill": "Docker", "evidence_sentence_ids": ["S99"]},           # non-existent sentence ID!
                {"skill": "FastAPI", "evidence_sentence_ids": ["S0", "S77"]},    # mixed valid + invalid ID -> reject!
            ]
        }
        res = run_grounded_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(res["invalid_sentence_reference_count"], 2)
        self.assertEqual(
            res["invalid_sentence_references"],
            [
                {"skill": "Docker", "invalid_sentence_id": "S99"},
                {"skill": "FastAPI", "invalid_sentence_id": "S77"},
            ],
        )
        self.assertEqual(res["candidate_profile"]["verified_skills"], ["Python"])
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Python"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["AWS", "Docker", "FastAPI"])
        by_skill = {row["skill"]: row for row in res["evidence_validation"]}
        self.assertEqual(by_skill["Python"]["verification_status"], STATUS_VERIFIED)
        self.assertEqual(by_skill["AWS"]["verification_status"], STATUS_INVALID_EVIDENCE)
        self.assertEqual(by_skill["Docker"]["verification_status"], STATUS_INVALID_EVIDENCE)
        self.assertEqual(by_skill["FastAPI"]["verification_status"], STATUS_INVALID_EVIDENCE)

    def test_03_project_vs_professional_work_and_certification_separation(self):
        resume = (
            "Academic Projects:\n"
            "- Vision Lab: Built PyTorch image classifier in Python.\n"
            "Certifications:\n"
            "- AWS Certified Developer."
        )
        jd = "ML Engineer\nRequired: Python, PyTorch.\nPreferred: AWS."
        job_json = {
            "job_title": "ML Engineer",
            "required_skills": ["Python", "PyTorch"],
            "preferred_skills": ["AWS"],
            "experience_requirements": ["0-2 years"],
            "education_requirements": ["BS in Computer Science"],
            "responsibilities": ["Train ML models"],
        }
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S1"], "evidence_type": "work_experience"},  # LLM mislabels project as work!
                {"skill": "PyTorch", "evidence_sentence_ids": ["S1"], "evidence_type": "project"},
                {"skill": "AWS", "evidence_sentence_ids": ["S3"], "evidence_type": "certification"},
            ]
        }
        res = run_grounded_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        prov = res["candidate_profile"]["provenance_breakdown"]
        # Even though LLM mislabeled Python as work_experience, deterministic sentence section provenance enforces academic_project!
        self.assertEqual(prov["work_experience"], [])
        self.assertEqual(prov["academic_project"], ["Python", "PyTorch"])
        self.assertEqual(prov["certification"], ["AWS"])

    def test_04_logical_and_or_preservation_and_prompt_contamination_blocked(self):
        resume = "Engineered backend microservices in Python, SQL, and AWS."
        jd = (
            "Senior Platform Engineer\n"
            "Required: Python AND SQL, Django OR FastAPI.\n"
            "Preferred: AWS.\n"
            "Experience: 3+ years.\n"
            "Education: Bachelor's degree.\n"
            "Responsibilities: Build scalable APIs."
        )
        # Mock LLM attempts prompt-bleed hallucination ("Docker", "Kubernetes") not present in JD!
        job_json = {
            "job_title": "Senior Platform Engineer",
            "required_skills": ["Python AND SQL", "Django OR FastAPI", "AWS AND Docker"],
            "preferred_skills": ["AWS", "Kubernetes OR Terraform"],
            "experience_requirements": ["3+ years"],
            "education_requirements": ["Bachelor's degree"],
            "responsibilities": ["Build scalable APIs"],
        }
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S0"]},
                {"skill": "SQL", "evidence_sentence_ids": ["S0"]},
                {"skill": "AWS", "evidence_sentence_ids": ["S0"]},
            ]
        }
        res = run_grounded_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        ext = res["extracted_job_requirements"]
        self.assertEqual(ext["required_skills"], ["Python AND SQL", "Django OR FastAPI"])
        self.assertEqual(ext["preferred_skills"], ["AWS"])
        self.assertEqual(ext["filtered_ungrounded_requirements"], ["AWS AND Docker", "Kubernetes OR Terraform"])
        self.assertEqual(ext["experience_requirements"], ["3+ years"])
        self.assertEqual(ext["education_requirements"], ["Bachelor's degree"])
        self.assertEqual(ext["responsibilities"], ["Build scalable APIs"])
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Python AND SQL"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Django OR FastAPI"])
        self.assertEqual(res["skill_matching"]["matched_preferred_skills"], ["AWS"])

    def test_05_career_objective_aspirations_and_malformed_outputs_rejected(self):
        resume = (
            "Career Objective: Aspiring developer seeking a role to learn Rust and Kafka.\n"
            "Experience: Built REST APIs using Python."
        )
        jd = "Backend Engineer\nRequired: Python, Rust, Kafka."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Python", "Rust", "Kafka"],
            "preferred_skills": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Rust", "evidence_sentence_ids": ["S0"]},
                {"skill": "Kafka", "evidence_sentence_ids": ["S0"]},
                {"skill": "Python", "evidence_sentence_ids": ["S1"]},
            ]
        }
        res = run_grounded_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        self.assertEqual(res["candidate_profile"]["verified_skills"], ["Python"])
        self.assertEqual(sorted(res["candidate_profile"]["invalid_evidence_skills"]), ["Kafka", "Rust"])
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Python"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Rust", "Kafka"])

        # Empty & malformed LLM JSON checks
        bad_json = run_grounded_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": "not-json"}),
        )
        self.assertEqual(bad_json["pipeline_status"], "ERROR_INVALID_LLM_JSON")
        self.assertEqual(bad_json["skill_matching"], {})

        bad_cand = run_grounded_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport(
                {"response": json.dumps(job_json)},
                {"response": json.dumps({"skills": [{"skill": "Python", "evidence_sentence_ids": "S1"}]})},
            ),
        )
        self.assertEqual(bad_cand["pipeline_status"], "ERROR_INVALID_LLM_SCHEMA")
        self.assertEqual(bad_cand["skill_matching"], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
