"""Stage 2.5.2 Independent Holdout Automated Verification Suite."""

from __future__ import annotations

import json
import unittest

from benchmark_stage25 import extract_text_from_document
from benchmark_stage252 import HOLDOUT_ANNOTATIONS_PATH
from test_local_ai_pipeline import (
    STAGE251_CANONICAL_SKILLS,
    run_stage251_local_ai_job_matching_pipeline,
)
from test_skill_matching import normalize_skill, parse_requirement


def _mock_transport_factory(responses: list[str]):
    idx = {"i": 0}

    def _transport(url: str, payload: dict, timeout_seconds: float) -> dict:
        i = idx["i"]
        idx["i"] += 1
        return {
            "response": responses[i],
            "prompt_eval_count": 110,
            "eval_count": 55,
        }

    return _transport


class Stage252HoldoutIntegrityTests(unittest.TestCase):
    """Verify holdout dataset requirements, zero overlap with Stage 2.5, and frozen pipeline safety."""

    def test_01_holdout_counts_formats_levels_and_domains(self) -> None:
        data = json.loads(HOLDOUT_ANNOTATIONS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(data["resumes"]), 30)
        self.assertEqual(len(data["jobs"]), 20)
        self.assertGreaterEqual(len(data["pairs"]), 60)
        self.assertEqual({r["format"] for r in data["resumes"]}, {"pdf", "docx", "txt"})
        self.assertEqual(
            {r["experience_level"] for r in data["resumes"]},
            {"fresher", "entry-level", "intermediate", "experienced"},
        )
        self.assertEqual(
            {j["domain"] for j in data["jobs"]},
            {"software", "cybersecurity", "data_science", "cloud", "devops", "business", "healthcare"},
        )

    def test_02_zero_reuse_against_stage25_dataset(self) -> None:
        from benchmark_stage25 import ANNOTATIONS_PATH as S25_PATH

        s25 = json.loads(S25_PATH.read_text(encoding="utf-8"))
        s252 = json.loads(HOLDOUT_ANNOTATIONS_PATH.read_text(encoding="utf-8"))

        s25_res_texts = {r["raw_text"] for r in s25["resumes"]}
        s25_job_texts = {j["raw_text"] for j in s25["jobs"]}
        s25_ids = {r["id"] for r in s25["resumes"]} | {j["id"] for j in s25["jobs"]}

        for r in s252["resumes"]:
            self.assertNotIn(r["raw_text"], s25_res_texts)
            self.assertNotIn(r["id"], s25_ids)
        for j in s252["jobs"]:
            self.assertNotIn(j["raw_text"], s25_job_texts)
            self.assertNotIn(j["id"], s25_ids)
            for expr in j["expected_required_skills"] + j["expected_preferred_skills"]:
                parse_requirement(expr)

    def test_03_all_30_holdout_resumes_and_20_jobs_extract_cleanly(self) -> None:
        data = json.loads(HOLDOUT_ANNOTATIONS_PATH.read_text(encoding="utf-8"))
        base = HOLDOUT_ANNOTATIONS_PATH.parent
        for r in data["resumes"]:
            txt, err = extract_text_from_document(base / r["file"])
            self.assertIsNone(err, msg=f"{r['id']} failed: {err}")
            self.assertEqual(
                txt.splitlines(),
                [line.strip() for line in r["raw_text"].splitlines() if line.strip()],
                msg=f"{r['id']} ({r['format']}) line extraction mismatch",
            )
        for j in data["jobs"]:
            txt, err = extract_text_from_document(base / j["file"])
            self.assertIsNone(err, msg=f"{j['id']} failed: {err}")
            self.assertEqual(txt.strip(), j["raw_text"].strip())

    def test_04_holdout_oov_tools_quarantined_and_nested_compounds_preserved_under_frozen_pipeline(self) -> None:
        resume = (
            "Applicant H07 - Junior Security Operations Analyst\n"
            "Career Objective: Aspiring to explore Pulumi and LangChain.\n"
            "Experience:\n"
            "- Security Analyst (2024-2026): Correlated SIEM telemetry in Splunk and triaged CrowdStrike endpoint alerts."
        )
        job = (
            "Threat Detection Analyst\n"
            "Required: Python AND (Django OR FastAPI), SIEM OR Splunk, CrowdStrike, Incident Response.\n"
            "Preferred: LangChain."
        )
        job_json = json.dumps(
            {
                "job_title": "Threat Detection Analyst",
                "required_skills": ["Python AND (Django OR FastAPI)", "SIEM", "Splunk", "CrowdStrike", "Incident Response"],
                "preferred_skills": ["LangChain"],
                "experience_requirements": [],
                "education_requirements": [],
                "responsibilities": [],
            }
        )
        cand_json = json.dumps(
            {
                "skills": [
                    {"skill": "CrowdStrike", "evidence_sentence_ids": ["S3"]},
                    {"skill": "LangChain", "evidence_sentence_ids": ["S1"]},  # objective-only OOV -> INVALID_EVIDENCE
                    {"skill": "Datadog", "evidence_sentence_ids": ["S3"]},    # fabricated OOV -> INVALID_EVIDENCE
                ]
            }
        )
        res = run_stage251_local_ai_job_matching_pipeline(
            resume, job, ollama_transport=_mock_transport_factory([job_json, cand_json])
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertIn("SIEM OR Splunk", res["extracted_job_requirements"]["required_skills"])
        cp = res["candidate_profile"]
        # SIEM & Splunk deterministically recovered & verified
        self.assertIn("SIEM", cp["verified_skills"])
        self.assertIn("Splunk", cp["verified_skills"])
        # CrowdStrike genuinely present in non-objective S3 -> REVIEW_REQUIRED, zero leakage into verified_skills
        self.assertIn("CrowdStrike", cp["review_skill_names"])
        self.assertNotIn("CrowdStrike", cp["verified_skills"])
        # Objective-only LangChain and fabricated Datadog rejected as INVALID_EVIDENCE
        self.assertIn("LangChain", cp["invalid_evidence_skills"])
        self.assertIn("Datadog", cp["invalid_evidence_skills"])
        self.assertEqual(
            res["skill_matching"]["matched_required_skills"],
            ["SIEM OR Splunk"],
        )

    def test_05_frozen_stage251_vocabulary_contains_zero_holdout_oov_terms(self) -> None:
        frozen_norms = {normalize_skill(s) for s in STAGE251_CANONICAL_SKILLS}
        for oov in (
            "CrowdStrike",
            "Qualys",
            "Looker",
            "ClickHouse",
            "LangChain",
            "Pulumi",
            "Datadog",
            "ServiceNow",
            "Workday",
            "Cerner",
            "Elasticsearch",
            "Postman",
        ):
            self.assertNotIn(normalize_skill(oov), frozen_norms)


if __name__ == "__main__":
    unittest.main(verbosity=2)
