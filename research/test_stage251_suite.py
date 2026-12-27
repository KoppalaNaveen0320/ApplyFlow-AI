"""Stage 2.5.1 Automated Test Suite: Multi-Domain Vocabulary, Unknown AND/OR, & Safe REVIEW_REQUIRED."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from benchmark_stage251 import (
    ANNOTATIONS_PATH,
    build_versioned_j17_corrected_annotations,
)
from test_local_ai_pipeline import (
    PipelineError,
    run_stage24_local_ai_job_matching_pipeline,
    run_stage251_local_ai_job_matching_pipeline,
)
from test_resume_evidence import STATUS_INVALID_EVIDENCE, STATUS_UNVERIFIED, STATUS_VERIFIED


def _mock_transport_factory(responses: list[str]):
    idx = {"i": 0}

    def _transport(url: str, payload: dict, timeout_seconds: float) -> dict:
        i = idx["i"]
        idx["i"] += 1
        return {
            "response": responses[i],
            "prompt_eval_count": 120,
            "eval_count": 60,
        }

    return _transport


class Stage251MultiDomainAndSafetyTests(unittest.TestCase):
    """Verify Stage 2.5.1 extraction, matching, unknown-term safety, and J17 versioned audit."""

    def test_01_multi_domain_skills_and_aliases_verified_without_false_positives(self) -> None:
        resume = (
            "Candidate Multi-Domain\n"
            "Experience:\n"
            "- Security Analyst: Monitored Splunk and SIEM alerts, Threat Intelligence, IDS, IPS, and OWASP Top 10.\n"
            "- Data Scientist: Built PyTorch and TensorFlow pipelines with Pandas, NumPy, sklearn, and Tableau.\n"
            "- DevOps & Cloud: Automated Ansible, Jenkins, GitHub Actions, and Kubernetes clusters.\n"
            "- Business & Healthcare: Configured Salesforce, JIRA, PowerBI, MS Excel, Epic, and ICD 10 workflows."
        )
        job = (
            "Cross-Functional Platform Specialist\n"
            "Required: SIEM OR Splunk, Pandas, PyTorch OR TensorFlow, Jenkins OR GitHub Actions, Epic, Salesforce.\n"
            "Preferred: Tableau, Kubernetes, ICD-10, JIRA."
        )
        job_json = json.dumps(
            {
                "job_title": "Cross-Functional Platform Specialist",
                "required_skills": ["SIEM", "Splunk", "Pandas", "PyTorch", "TensorFlow", "Jenkins", "GitHub Actions", "Epic", "Salesforce"],
                "preferred_skills": ["Tableau", "Kubernetes", "ICD-10", "JIRA"],
                "experience_requirements": [],
                "education_requirements": [],
                "responsibilities": [],
            }
        )
        # Deliberately omit several skills & give mixed alias spellings so deterministic recovery + aliases are proven
        cand_json = json.dumps(
            {
                "skills": [
                    {"skill": "Splunk", "evidence_sentence_ids": ["S2"]},
                    {"skill": "sklearn", "evidence_sentence_ids": ["S3"]},
                    {"skill": "PowerBI", "evidence_sentence_ids": ["S5"]},
                ]
            }
        )
        res = run_stage251_local_ai_job_matching_pipeline(
            resume, job, ollama_transport=_mock_transport_factory([job_json, cand_json])
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        # Unknown-domain OR expressions preserved deterministically!
        self.assertEqual(
            res["extracted_job_requirements"]["required_skills"],
            ["SIEM OR Splunk", "Pandas", "PyTorch OR TensorFlow", "Jenkins OR GitHub Actions", "Epic", "Salesforce"],
        )
        verified = set(res["candidate_profile"]["verified_skills"])
        for expected_sk in (
            "Splunk", "SIEM", "Threat Intelligence", "IDS", "IPS", "OWASP",
            "PyTorch", "TensorFlow", "Pandas", "NumPy", "sklearn", "Tableau",
            "Ansible", "Jenkins", "GitHub Actions", "Kubernetes",
            "Salesforce", "JIRA", "PowerBI", "Excel", "Epic", "ICD-10",
        ):
            self.assertIn(expected_sk, verified)
        self.assertEqual(res["skill_matching"]["missing_required_skills"], [])
        self.assertEqual(res["skill_matching"]["missing_preferred_skills"], [])

    def test_02_safe_review_required_for_genuine_unknowns_and_rejection_of_objective_or_fabricated_unknowns(self) -> None:
        resume = (
            "Candidate Domain Test\n"
            "Career Objective: Aspiring to learn Okta IAM and COBOL mainframes.\n"
            "Experience:\n"
            "- Integrated MuleSoft API gateways with Salesforce.\n"
            "Technical Skills: JIRA."
        )
        job = (
            "Integration Specialist\n"
            "Required: Salesforce, MuleSoft.\n"
            "Preferred: Okta, Kafka."
        )
        job_json = json.dumps(
            {
                "job_title": "Integration Specialist",
                "required_skills": ["Salesforce", "MuleSoft"],
                "preferred_skills": ["Okta", "Kafka"],
                "experience_requirements": [],
                "education_requirements": [],
                "responsibilities": [],
            }
        )
        cand_json = json.dumps(
            {
                "skills": [
                    {"skill": "MuleSoft", "evidence_sentence_ids": ["S0"]},   # wrong ID, real non-objective support on S3
                    {"skill": "Okta", "evidence_sentence_ids": ["S1"]},       # objective-only unknown -> INVALID_EVIDENCE
                    {"skill": "Snowflake", "evidence_sentence_ids": ["S3"]},  # fabricated -> INVALID_EVIDENCE
                    {"skill": "SAP", "evidence_sentence_ids": ["S3"]},        # fabricated known -> INVALID_EVIDENCE
                ]
            }
        )
        res = run_stage251_local_ai_job_matching_pipeline(
            resume, job, ollama_transport=_mock_transport_factory([job_json, cand_json])
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        cp = res["candidate_profile"]
        # MuleSoft genuinely exists in S3 -> REVIEW_REQUIRED with proficiency_verified=False, NEVER verified!
        self.assertIn("MuleSoft", cp["review_skill_names"])
        self.assertNotIn("MuleSoft", cp["verified_skills"])
        review_by_sk = {r["skill"]: r for r in cp["skills_needing_review"]}
        self.assertTrue(review_by_sk["MuleSoft"]["evidence_exists"])
        self.assertEqual(review_by_sk["MuleSoft"]["evidence_sentence_ids"], ["S3"])
        self.assertFalse(review_by_sk["MuleSoft"]["proficiency_verified"])

        # Objective-only unknown Okta + fabricated Snowflake & SAP rejected, NEVER REVIEW_REQUIRED or VERIFIED
        self.assertIn("Okta", cp["invalid_evidence_skills"])
        self.assertIn("Snowflake", cp["invalid_evidence_skills"])
        self.assertIn("SAP", cp["invalid_evidence_skills"])
        self.assertNotIn("Okta", cp["review_skill_names"])
        self.assertNotIn("Snowflake", cp["review_skill_names"])
        self.assertEqual(set(cp["verified_skills"]), {"Salesforce", "JIRA"})
        # Salesforce verified; unverified MuleSoft & objective Okta remain missing
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Salesforce"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["MuleSoft"])

    def test_03_unknown_term_and_or_expressions_preserved_and_research_and_dev_untouched(self) -> None:
        resume = (
            "Candidate Platform Engineer\n"
            "Work History: Built Azure, Research and Development, Okta, Databricks, and Auth0 integrations."
        )
        job = (
            "Identity & Data Engineer\n"
            "Required: AWS or Azure or GCP, Okta or Auth0, Databricks and Snowflake, Research and Development.\n"
            "Preferred: Terraform."
        )
        job_json = json.dumps(
            {
                "job_title": "Identity & Data Engineer",
                "required_skills": [
                    "AWS or Azure or GCP",
                    "Okta or Auth0",
                    "Databricks and Snowflake",
                    "Research and Development",
                ],
                "preferred_skills": ["Terraform"],
                "experience_requirements": [],
                "education_requirements": [],
                "responsibilities": [],
            }
        )
        cand_json = json.dumps(
            {
                "skills": [
                    {"skill": "Azure", "evidence_sentence_ids": ["S1"]},
                    {"skill": "Research and Development", "evidence_sentence_ids": ["S1"]},
                ]
            }
        )
        res = run_stage251_local_ai_job_matching_pipeline(
            resume, job, ollama_transport=_mock_transport_factory([job_json, cand_json])
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(
            res["extracted_job_requirements"]["required_skills"],
            [
                "AWS OR Azure OR GCP",
                "Okta OR Auth0",
                "Databricks AND Snowflake",
                "Research and Development",
            ],
        )
        self.assertEqual(
            res["skill_matching"]["matched_required_skills"],
            ["AWS OR Azure OR GCP", "Research and Development"],
        )

    def test_04_deterministic_sentence_association_repair_and_provenance_categories(self) -> None:
        resume = (
            "Candidate Provenance Check\n"
            "Career Objective: Learn Kubernetes and Rust.\n"
            "Work History:\n"
            "- Managed Splunk SIEM rules at FinBank.\n"
            "Projects:\n"
            "- Built Pandas dashboards on Tableau.\n"
            "Technical Skills: Ansible, Epic.\n"
            "Certifications:\n"
            "- HIPAA Security Associate."
        )
        job = "Analyst\nRequired: Splunk, Pandas.\nPreferred: Ansible."
        job_json = json.dumps(
            {
                "job_title": "Analyst",
                "required_skills": ["Splunk", "Pandas"],
                "preferred_skills": ["Ansible"],
                "experience_requirements": [],
                "education_requirements": [],
                "responsibilities": [],
            }
        )
        # Deliberately pass wrong S0/S99 IDs from LLM
        cand_json = json.dumps(
            {
                "skills": [
                    {"skill": "Splunk", "evidence_sentence_ids": ["S0", "S99"]},
                    {"skill": "Pandas", "evidence_sentence_ids": ["S1"]},
                    {"skill": "Ansible", "evidence_sentence_ids": ["S2"]},
                ]
            }
        )
        res = run_stage251_local_ai_job_matching_pipeline(
            resume, job, ollama_transport=_mock_transport_factory([job_json, cand_json])
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(res["wrong_sentence_association_count"], 0)
        self.assertGreaterEqual(res["llm_wrong_sentence_association_count"], 3)
        prov = res["candidate_profile"]["provenance_summary"]
        self.assertIn("Splunk", prov["demonstrated_work_experience"])
        self.assertIn("SIEM", prov["demonstrated_work_experience"])
        self.assertIn("Pandas", prov["project_based_skills"])
        self.assertIn("Tableau", prov["project_based_skills"])
        self.assertIn("Ansible", prov["listed_technical_skills"])
        self.assertIn("Epic", prov["listed_technical_skills"])
        self.assertIn("HIPAA", prov["certification_evidence"])
        self.assertFalse(prov["proficiency_verified"])

    def test_05_stage24_isolation_preserved_and_j17_versioned_audit_only_changes_j17(self) -> None:
        # Confirm Stage 2.4 still flags Splunk as REVIEW_REQUIRED while Stage 2.5.1 verifies it
        resume = "Experience: Monitored Splunk alerts."
        jd = "SOC Analyst\nRequired: Splunk."
        job_json = json.dumps({"job_title": "SOC Analyst", "required_skills": ["Splunk"], "preferred_skills": []})
        cand_json = json.dumps({"skills": [{"skill": "Splunk", "evidence_sentence_ids": ["S0"]}]})

        r24 = run_stage24_local_ai_job_matching_pipeline(
            resume, jd, ollama_transport=_mock_transport_factory([job_json, cand_json])
        )
        r251 = run_stage251_local_ai_job_matching_pipeline(
            resume, jd, ollama_transport=_mock_transport_factory([job_json, cand_json])
        )
        self.assertIn("Splunk", r24["candidate_profile"]["review_skill_names"])
        self.assertNotIn("Splunk", r24["candidate_profile"]["verified_skills"])
        self.assertIn("Splunk", r251["candidate_profile"]["verified_skills"])
        self.assertNotIn("Splunk", r251["candidate_profile"]["review_skill_names"])

        # Verify J17 versioned correction leaves original annotations untouched and alters only J17 + 3 pairs
        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "annotations_v251_j17_verified.json"
            corr = build_versioned_j17_corrected_annotations(ANNOTATIONS_PATH, out_path)
            orig = json.loads(ANNOTATIONS_PATH.read_text(encoding="utf-8"))
            self.assertEqual(corr["jobs"][16]["id"], "J17")
            self.assertEqual(orig["jobs"][16]["expected_required_skills"], ["AWS", "Terraform", "Kubernetes"])
            self.assertEqual(corr["jobs"][16]["expected_required_skills"], ["AWS OR Azure OR GCP", "Terraform", "Kubernetes"])
            changed_pairs = [
                p["pair_id"]
                for p, q in zip(orig["pairs"], corr["pairs"])
                if p != q
            ]
            self.assertEqual(changed_pairs, ["P061", "P068", "P069"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
