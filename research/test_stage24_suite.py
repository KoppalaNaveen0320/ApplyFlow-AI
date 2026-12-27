"""Automated unit tests for Stage 2.4 Deterministic Evidence Association Resolver,
Skill Taxonomy Policy, Provenance Separation, and Benchmark Metric Integrity.
"""

import json
import unittest

from benchmark_stage1_qwen25 import SCENARIOS
from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_GENERATE_URL,
    STATUS_REVIEW_REQUIRED,
    run_stage24_local_ai_job_matching_pipeline,
)
from test_resume_evidence import STATUS_INVALID_EVIDENCE, STATUS_UNVERIFIED, STATUS_VERIFIED


def _mock_transport(*responses):
    queue = list(responses)

    def _fn(url, payload, timeout):
        assert url == OLLAMA_GENERATE_URL
        assert payload["model"] == DEFAULT_OLLAMA_MODEL
        return queue.pop(0)

    return _fn


class Stage24EvidenceAndIntegrityTests(unittest.TestCase):
    def test_01_correct_and_incorrect_model_sentence_ids_resolved_deterministically(self):
        # Mirrors Stage 2.3 Scenario 8 & Scenario 2 failure patterns
        resume = (
            "Work History:\n"
            "- Architected services in Java and Spring Boot.\n"
            "- Built web applications with TypeScript and Node.js.\n"
            "- Managed PostgreSQL storage and Docker deployments."
        )
        jd = (
            "Backend Engineer\n"
            "Required: Java, Spring Boot, TypeScript, Node.js, PostgreSQL.\n"
            "Preferred: Docker."
        )
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Java", "Spring Boot", "TypeScript", "Node.js", "PostgreSQL"],
            "preferred_skills": ["Docker"],
        }
        # LLM gives mixed ID for Java (["S1", "S2"]), wrong IDs for PostgreSQL & Docker (["S2"]),
        # nonexistent ID for Node.js (["S99"]), and bogus standalone Spring on S2!
        cand_json = {
            "skills": [
                {"skill": "Java", "evidence_sentence_ids": ["S1", "S2"]},
                {"skill": "Spring Boot", "evidence_sentence_ids": ["S1"]},
                {"skill": "TypeScript", "evidence_sentence_ids": ["S2"]},
                {"skill": "Node.js", "evidence_sentence_ids": ["S99"]},
                {"skill": "PostgreSQL", "evidence_sentence_ids": ["S2"]},
                {"skill": "Docker", "evidence_sentence_ids": ["S2"]},
                {"skill": "Spring", "evidence_sentence_ids": ["S2"]},
            ]
        }
        res = run_stage24_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        cp = res["candidate_profile"]

        # Valid canonical skills deterministically anchored to their actual sentences:
        self.assertEqual(
            cp["resolved_evidence_map"]["Java"],
            ["- Architected services in Java and Spring Boot."],
        )
        self.assertEqual(
            cp["resolved_evidence_map"]["PostgreSQL"],
            ["- Managed PostgreSQL storage and Docker deployments."],
        )
        self.assertEqual(
            cp["resolved_evidence_map"]["Docker"],
            ["- Managed PostgreSQL storage and Docker deployments."],
        )
        self.assertEqual(
            cp["resolved_evidence_map"]["Node.js"],
            ["- Built web applications with TypeScript and Node.js."],
        )
        # Standalone 'Spring' is masked inside 'Spring Boot' -> NEVER falsely verified or moved to S1!
        self.assertNotIn("Spring", cp["verified_skills"])
        self.assertIn("Spring", cp["invalid_evidence_skills"])
        # Audit preserves invalid LLM ref S99 & wrong associations cleanly
        self.assertEqual(res["invalid_sentence_reference_count"], 1)
        self.assertGreaterEqual(res["llm_wrong_sentence_association_count"], 4)
        self.assertEqual(res["wrong_sentence_association_count"], 0)
        self.assertEqual(
            res["skill_matching"]["matched_required_skills"],
            ["Java", "Spring Boot", "TypeScript", "Node.js", "PostgreSQL"],
        )
        self.assertEqual(res["skill_matching"]["matched_preferred_skills"], ["Docker"])

    def test_02_multiple_evidence_sentences_and_exact_aliases(self):
        resume = (
            "Summary: Engineer using Python and Postgres.\n"
            "Experience: Built REST API services in Python and Postgres."
        )
        jd = "Backend Engineer\nRequired: Python, PostgreSQL, REST APIs."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["Python", "PostgreSQL", "REST APIs"],
            "preferred_skills": [],
        }
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S0"]},   # LLM cited only S0; S1 also supports Python
                {"skill": "Postgres", "evidence_sentence_ids": ["S1"]}, # Alias cited only S1; S0 also supports Postgres
                {"skill": "REST API", "evidence_sentence_ids": ["S1"]}, # Alias
            ]
        }
        res = run_stage24_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        cp = res["candidate_profile"]
        self.assertEqual(len(cp["resolved_evidence_map"]["Python"]), 2)
        self.assertEqual(len(cp["resolved_evidence_map"]["Postgres"]), 2)
        self.assertEqual(cp["provenance_summary"]["demonstrated_work_experience"], ["Python", "Postgres", "REST API"])
        self.assertEqual(sorted(cp["taxonomy_breakdown"]["recognized_alias_skills"]), ["Postgres", "REST API"])
        self.assertEqual(cp["taxonomy_breakdown"]["exact_canonical_skills"], ["Python"])
        self.assertFalse(cp["provenance_summary"]["proficiency_verified"])

    def test_03_partial_token_false_positives_prevented(self):
        resume = "Developed frontend apps using JavaScript and C++ with MySQL and ASP.NET."
        jd = "Engineer\nRequired: Java, C, SQL, .NET."
        job_json = {
            "job_title": "Engineer",
            "required_skills": ["Java", "C", "SQL", ".NET"],
            "preferred_skills": [],
        }
        # LLM erroneously claims partial-token matches
        cand_json = {
            "skills": [
                {"skill": "Java", "evidence_sentence_ids": ["S0"]},
                {"skill": "C", "evidence_sentence_ids": ["S0"]},
                {"skill": "SQL", "evidence_sentence_ids": ["S0"]},
                {"skill": ".NET", "evidence_sentence_ids": ["S0"]},
            ]
        }
        res = run_stage24_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        cp = res["candidate_profile"]
        for bad in ("Java", "C", "SQL", ".NET"):
            self.assertNotIn(bad, cp["verified_skills"])
        self.assertEqual(res["skill_matching"]["matched_required_skills"], [])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Java", "C", "SQL", ".NET"])

    def test_04_taxonomy_policy_subskills_unknown_and_seven_provenance_categories(self):
        resume = (
            "Career Objective: Seeking a role to learn Rust.\n"
            "Technical Skills: Redis\n"
            "Projects:\n"
            "- Vision Hub: Built Docker workers.\n"
            "Academic Projects:\n"
            "- Lab: Built PyTorch models.\n"
            "Work History:\n"
            "- Cloud Engineer managing AWS EC2 and S3.\n"
            "- Software Engineering Intern building Flask services.\n"
            "Certifications:\n"
            "- AWS Certified Developer using Python and QuantumTool."
        )
        jd = "Cloud Engineer\nRequired: AWS, Flask, Python, Rust.\nPreferred: Redis, Docker, PyTorch."
        job_json = {
            "job_title": "Cloud Engineer",
            "required_skills": ["AWS", "Flask", "Python", "Rust"],
            "preferred_skills": ["Redis", "Docker", "PyTorch"],
        }
        cand_json = {
            "skills": [
                {"skill": "Rust", "evidence_sentence_ids": ["S0"]},
                {"skill": "Redis", "evidence_sentence_ids": ["S2"]},
                {"skill": "Docker", "evidence_sentence_ids": ["S4"]},
                {"skill": "PyTorch", "evidence_sentence_ids": ["S6"]},
                {"skill": "AWS", "evidence_sentence_ids": ["S8", "S11"]},
                {"skill": "EC2", "evidence_sentence_ids": ["S8"]},
                {"skill": "S3", "evidence_sentence_ids": ["S8"]},
                {"skill": "Flask", "evidence_sentence_ids": ["S9"]},
                {"skill": "Python", "evidence_sentence_ids": ["S11"]},
                {"skill": "QuantumTool", "evidence_sentence_ids": ["S11"]},
            ]
        }
        res = run_stage24_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        cp = res["candidate_profile"]
        tb = cp["taxonomy_breakdown"]
        sub_map = {item["skill"]: item["parent_technology"] for item in tb["subskill_or_service_mentions"]}
        self.assertEqual(sub_map, {"EC2": "AWS", "S3": "AWS"})
        self.assertEqual(tb["unknown_or_ambiguous_terms"], ["QuantumTool"])

        ps = cp["provenance_summary"]
        self.assertEqual(ps["demonstrated_work_experience"], ["AWS", "EC2", "S3"])
        self.assertEqual(ps["project_based_skills"], ["Docker"])
        self.assertEqual(ps["internship_experience"], ["Flask"])
        self.assertEqual(ps["academic_project_experience"], ["PyTorch"])
        self.assertEqual(ps["listed_technical_skills"], ["Redis"])
        self.assertEqual(ps["certification_evidence"], ["AWS", "Python"])
        self.assertEqual(ps["aspirational_objectives"], ["Rust"])
        self.assertFalse(ps["proficiency_verified"])

        by_skill = {r["skill"]: r for r in res["evidence_validation"]}
        self.assertEqual(by_skill["Rust"]["verification_status"], STATUS_INVALID_EVIDENCE)
        self.assertEqual(by_skill["QuantumTool"]["verification_status"], STATUS_REVIEW_REQUIRED)
        self.assertEqual(by_skill["EC2"]["verification_status"], STATUS_VERIFIED)
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["AWS", "Flask", "Python"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Rust"])

    def test_05_absent_invalid_evidence_and_metric_integrity_helper(self):
        from benchmark_stage24 import evaluate_scenario_with_integrity_audit

        resume = "Backend engineer using Python."
        jd = "Engineer\nRequired: Python, Go."
        job_json = {"job_title": "Engineer", "required_skills": ["Python", "Go"], "preferred_skills": []}
        cand_json = {
            "skills": [
                {"skill": "Python", "evidence_sentence_ids": ["S0"]},
                {"skill": "Go", "evidence_sentence_ids": ["S0"]},        # wrong pointer; Go not anywhere
                {"skill": "Kubernetes", "evidence_sentence_ids": []},     # absent everywhere
            ]
        }
        res = run_stage24_local_ai_job_matching_pipeline(
            resume,
            jd,
            ollama_transport=_mock_transport({"response": json.dumps(job_json)}, {"response": json.dumps(cand_json)}),
        )
        by_skill = {r["skill"]: r for r in res["evidence_validation"]}
        self.assertEqual(by_skill["Python"]["verification_status"], STATUS_VERIFIED)
        self.assertEqual(by_skill["Go"]["verification_status"], STATUS_INVALID_EVIDENCE)
        self.assertEqual(by_skill["Kubernetes"]["verification_status"], STATUS_UNVERIFIED)

        # Verify metric audit catches Stage 2.3-style discrepancy when extraction succeeded yet matching failed!
        fake_sc = SCENARIOS[7]  # Scenario 8
        fake_stage23_failure = {
            "job_title": fake_sc.expected_job_title,
            "extracted_job_requirements": {
                "required_skills": list(fake_sc.expected_required_skills),
                "preferred_skills": list(fake_sc.expected_preferred_skills),
            },
            "candidate_profile": {
                "extracted_skills": ["TypeScript", "Node.js", "PostgreSQL", "Docker"],
                "verified_skills": ["TypeScript", "Node.js"],
                "unverified_skills": [],
                "invalid_evidence_skills": ["PostgreSQL", "Docker"],
                "model_association_audit": [
                    {"skill": "PostgreSQL", "llm_association_exact": False, "deterministically_resolved_ids": []},
                ],
            },
            "evidence_validation": [
                {"skill": "TypeScript", "verification_status": STATUS_VERIFIED, "evidence_exists": True},
                {"skill": "Node.js", "verification_status": STATUS_VERIFIED, "evidence_exists": True},
                {"skill": "PostgreSQL", "verification_status": STATUS_INVALID_EVIDENCE, "evidence_exists": True},
                {"skill": "Docker", "verification_status": STATUS_INVALID_EVIDENCE, "evidence_exists": True},
            ],
            "skill_matching": {
                "matched_required_skills": ["TypeScript", "Node.js"],
                "missing_required_skills": ["PostgreSQL"],
                "matched_preferred_skills": [],
                "missing_preferred_skills": ["Docker"],
                "normalized_candidate_skills": ["node.js", "typescript"],
            },
            "invalid_sentence_reference_count": 0,
            "wrong_sentence_association_count": 2,
            "invalid_sentence_associations": 2,
            "schema_error": False,
            "pipeline_status": "SUCCESS",
            "error": None,
        }
        audited = evaluate_scenario_with_integrity_audit(fake_sc, fake_stage23_failure)
        self.assertEqual(audited["extraction_false_positives"], 0)
        self.assertEqual(audited["extraction_false_negatives"], 0)
        self.assertEqual(audited["classification_false_negatives"], 2)  # Surfaces PostgreSQL + Docker lost via association failure!
        self.assertFalse(audited["sentence_association_match"])
        self.assertFalse(audited["passed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
