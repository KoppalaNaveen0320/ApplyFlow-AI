"""Stage 2.5 Automated Test Suite: Document Parsing, Edge Cases, & Evaluation Invariants."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from benchmark_stage25 import (
    ANNOTATIONS_PATH,
    _aggregate_micro_macro,
    _set_prf,
    evaluate_stage25_pair,
    extract_text_from_document,
    summarize_stage25_records,
)
from test_local_ai_pipeline import (
    PipelineError,
    run_stage24_local_ai_job_matching_pipeline,
)


def _mock_transport_factory(responses: list[str]):
    idx = {"i": 0}

    def _transport(url: str, payload: dict, timeout_seconds: float) -> dict:
        i = idx["i"]
        idx["i"] += 1
        return {
            "response": responses[i],
            "prompt_eval_count": 100,
            "eval_count": 50,
        }

    return _transport


class Stage25DatasetAndDocumentParsingTests(unittest.TestCase):
    """Verify the independent 50-resume, 30-JD, 110-pair dataset and file readers."""

    def test_dataset_inventory_counts_and_formats(self) -> None:
        data = json.loads(ANNOTATIONS_PATH.read_text(encoding="utf-8"))
        self.assertEqual(len(data["resumes"]), 50)
        self.assertEqual(len(data["jobs"]), 30)
        self.assertGreaterEqual(len(data["pairs"]), 100)
        formats = {r["format"] for r in data["resumes"]}
        self.assertEqual(formats, {"pdf", "docx", "txt"})
        levels = {r["experience_level"] for r in data["resumes"]}
        self.assertEqual(levels, {"fresher", "entry-level", "intermediate", "experienced"})
        domains = {j["domain"] for j in data["jobs"]}
        self.assertGreaterEqual(len(domains), 7)

    def test_all_50_resumes_and_30_jobs_extract_without_corruption(self) -> None:
        data = json.loads(ANNOTATIONS_PATH.read_text(encoding="utf-8"))
        base = ANNOTATIONS_PATH.parent
        for r in data["resumes"]:
            txt, err = extract_text_from_document(base / r["file"])
            self.assertIsNone(err, msg=f"{r['id']} ({r['format']}) failed: {err}")
            self.assertEqual(
                " ".join(txt.split()),
                " ".join(r["raw_text"].split()),
                msg=f"{r['id']} ({r['format']}) extracted text drifted from source",
            )
            # Ensure wrapped PDF lines never dropped whole expected skills
            for skill in r["expected_candidate_skills"]:
                self.assertIn(skill.lower(), txt.lower(), msg=f"{r['id']} missing {skill!r} in extracted text")

        for j in data["jobs"]:
            txt, err = extract_text_from_document(base / j["file"])
            self.assertIsNone(err, msg=f"{j['id']} failed: {err}")
            self.assertEqual(txt.strip(), j["raw_text"].strip())

    def test_empty_missing_unsupported_and_corrupt_documents_fail_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            missing_txt, err1 = extract_text_from_document(tmp_dir / "missing.txt")
            self.assertEqual(missing_txt, "")
            self.assertIn("DOCUMENT_NOT_FOUND", err1 or "")

            empty_file = tmp_dir / "empty.txt"
            empty_file.write_text("", encoding="utf-8")
            _, err2 = extract_text_from_document(empty_file)
            self.assertIn("EMPTY_DOCUMENT_FILE", err2 or "")

            bad_ext = tmp_dir / "resume.rtf"
            bad_ext.write_text("dummy", encoding="utf-8")
            _, err3 = extract_text_from_document(bad_ext)
            self.assertIn("UNSUPPORTED_FORMAT", err3 or "")

            corrupt_pdf = tmp_dir / "broken.pdf"
            corrupt_pdf.write_bytes(b"%PDF-broken-not-valid")
            _, err4 = extract_text_from_document(corrupt_pdf)
            self.assertIn("CORRUPT_PDF_ERROR", err4 or "")

            corrupt_docx = tmp_dir / "broken.docx"
            corrupt_docx.write_bytes(b"not-a-zip-archive")
            _, err5 = extract_text_from_document(corrupt_docx)
            self.assertIn("CORRUPT_DOCX_ERROR", err5 or "")


class Stage25PipelineBehaviorAndEdgeCaseTests(unittest.TestCase):
    """Verify Stage 2.4 invariants on Stage 2.5 edge cases without calling live Ollama."""

    def test_unknown_and_missing_skills_are_not_silently_verified_or_invented(self) -> None:
        resume = (
            "Candidate R07 - Security Operations Analyst\n"
            "Experience: Monitored enterprise alerts using Splunk SIEM and Python playbooks."
        )
        job = (
            "SOC Analyst\n"
            "Required: Python, Splunk, Kubernetes.\n"
            "Preferred: Terraform."
        )
        job_json = json.dumps(
            {
                "job_title": "SOC Analyst",
                "required_skills": ["Python", "Splunk", "Kubernetes"],
                "preferred_skills": ["Terraform"],
                "experience_requirements": [],
                "education_requirements": [],
                "responsibilities": [],
            }
        )
        cand_json = json.dumps(
            {
                "skills": [
                    {"skill": "Splunk", "evidence_sentence_ids": ["S1"]},
                    {"skill": "Python", "evidence_sentence_ids": ["S1"]},
                    {"skill": "Kubernetes", "evidence_sentence_ids": ["S1"]},
                ]
            }
        )
        res = run_stage24_local_ai_job_matching_pipeline(
            resume,
            job,
            ollama_transport=_mock_transport_factory([job_json, cand_json]),
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        # Python is known canonical & supported -> VERIFIED
        self.assertIn("Python", res["candidate_profile"]["verified_skills"])
        # Splunk is literal unknown term -> REVIEW_REQUIRED, not VERIFIED and not leaked into matching
        self.assertIn("Splunk", res["candidate_profile"]["review_skill_names"])
        self.assertNotIn("Splunk", res["candidate_profile"]["verified_skills"])
        # Kubernetes is hallucinated -> INVALID_EVIDENCE
        self.assertIn("Kubernetes", res["candidate_profile"]["invalid_evidence_skills"])
        self.assertIn("Kubernetes", res["skill_matching"]["missing_required_skills"])

    def test_wrong_sentence_association_recovery_and_incorrect_evidence_rejection(self) -> None:
        resume = (
            "Candidate Test\n"
            "Career Objective: Want to learn Rust and Kubernetes.\n"
            "Experience: Built REST APIs with FastAPI and PostgreSQL.\n"
            "Tools: Docker and Git."
        )
        job = "Backend Dev\nRequired: FastAPI AND PostgreSQL, Rust.\nPreferred: Docker."
        job_json = json.dumps(
            {
                "job_title": "Backend Dev",
                "required_skills": ["FastAPI AND PostgreSQL", "Rust"],
                "preferred_skills": ["Docker"],
                "experience_requirements": [],
                "education_requirements": [],
                "responsibilities": [],
            }
        )
        # LLM gives wrong sentence IDs (S0 for FastAPI, S3 for PostgreSQL) and cites objective S1 for Rust,
        # plus fabricates AWS on S2.
        cand_json = json.dumps(
            {
                "skills": [
                    {"skill": "FastAPI", "evidence_sentence_ids": ["S0"]},
                    {"skill": "PostgreSQL", "evidence_sentence_ids": ["S3"]},
                    {"skill": "Rust", "evidence_sentence_ids": ["S1"]},
                    {"skill": "AWS", "evidence_sentence_ids": ["S2"]},
                    {"skill": "Docker", "evidence_sentence_ids": ["S3"]},
                ]
            }
        )
        res = run_stage24_local_ai_job_matching_pipeline(
            resume,
            job,
            ollama_transport=_mock_transport_factory([job_json, cand_json]),
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        # Deterministic resolution recovers S2 for FastAPI and PostgreSQL
        self.assertEqual(res["invalid_sentence_associations"], 0)
        self.assertGreater(res["llm_wrong_sentence_association_count"], 0)
        self.assertEqual(
            res["candidate_profile"]["resolved_evidence_map"]["FastAPI"],
            ["Experience: Built REST APIs with FastAPI and PostgreSQL."],
        )
        self.assertEqual(
            res["candidate_profile"]["resolved_evidence_map"]["PostgreSQL"],
            ["Experience: Built REST APIs with FastAPI and PostgreSQL."],
        )
        self.assertEqual(res["wrong_sentence_association_count"], 0)
        # Objective-only Rust and fabricated AWS must NOT enter verified_skills
        verified = set(res["candidate_profile"]["verified_skills"])
        self.assertEqual(verified, {"FastAPI", "PostgreSQL", "Docker", "REST APIs", "Git"})
        self.assertNotIn("Rust", verified)
        self.assertNotIn("AWS", verified)
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["FastAPI AND PostgreSQL"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Rust"])
        self.assertEqual(res["skill_matching"]["matched_preferred_skills"], ["Docker"])

    def test_and_or_requirements_and_duplicate_skills_long_document(self) -> None:
        filler = "\n".join(f"Milestone {i}: Maintained reliability metrics and peer reviews." for i in range(1, 25))
        resume = (
            "Candidate Long\n"
            f"Summary: 6 years in backend engineering.\n{filler}\n"
            "Bottom Experience: Built Python and Django services with Docker, Python, and Django."
        )
        job = (
            "Backend Engineer\n"
            "Required: Python AND (Django OR FastAPI), PostgreSQL.\n"
            "Preferred: Docker, Git."
        )
        job_json = json.dumps(
            {
                "job_title": "Backend Engineer",
                "required_skills": ["Python AND (Django OR FastAPI)", "PostgreSQL"],
                "preferred_skills": ["Docker", "Git", "Docker"],
                "experience_requirements": [],
                "education_requirements": [],
                "responsibilities": [],
            }
        )
        cand_json = json.dumps(
            {
                "skills": [
                    {"skill": "Python", "evidence_sentence_ids": ["S26"]},
                    {"skill": "Django", "evidence_sentence_ids": ["S26"]},
                    {"skill": "Docker", "evidence_sentence_ids": ["S26"]},
                    {"skill": "Python", "evidence_sentence_ids": ["S26"]},
                ]
            }
        )
        res = run_stage24_local_ai_job_matching_pipeline(
            resume,
            job,
            ollama_transport=_mock_transport_factory([job_json, cand_json]),
        )
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Python AND (Django OR FastAPI)"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["PostgreSQL"])
        self.assertEqual(res["skill_matching"]["matched_preferred_skills"], ["Docker"])
        self.assertEqual(res["skill_matching"]["missing_preferred_skills"], ["Git"])

    def test_timeout_and_ollama_unavailable_do_not_fabricate_results(self) -> None:
        def _timeout_transport(url: str, payload: dict, timeout_seconds: float) -> dict:
            raise PipelineError("ERROR_OLLAMA_TIMEOUT", "Request timed out")

        res_to = run_stage24_local_ai_job_matching_pipeline(
            "Experience: Python developer.",
            "Python Dev\nRequired: Python.",
            ollama_transport=_timeout_transport,
        )
        self.assertEqual(res_to["pipeline_status"], "ERROR_OLLAMA_TIMEOUT")
        self.assertEqual(res_to["skill_matching"], {})

        def _down_transport(url: str, payload: dict, timeout_seconds: float) -> dict:
            raise PipelineError("ERROR_OLLAMA_UNAVAILABLE", "Connection refused")

        res_down = run_stage24_local_ai_job_matching_pipeline(
            "Experience: Python developer.",
            "Python Dev\nRequired: Python.",
            ollama_transport=_down_transport,
        )
        self.assertEqual(res_down["pipeline_status"], "ERROR_OLLAMA_UNAVAILABLE")


class Stage25MetricsMathTests(unittest.TestCase):
    """Verify micro/macro PRF math and strict separation of regression & Stage 2.5 evaluations."""

    def test_micro_macro_precision_recall_f1_calculations(self) -> None:
        p1 = _set_prf({"python", "docker"}, {"python", "sql"})  # tp=1, fp=1, fn=1 -> P=0.5, R=0.5, F1=0.5
        p2 = _set_prf({"python", "git"}, {"python", "git"})    # tp=2, fp=0, fn=0 -> P=1.0, R=1.0, F1=1.0
        agg = _aggregate_micro_macro([p1, p2])
        self.assertEqual(agg["tp"], 3)
        self.assertEqual(agg["fp"], 1)
        self.assertEqual(agg["fn"], 1)
        self.assertEqual(agg["micro_precision"], 0.75)
        self.assertEqual(agg["micro_recall"], 0.75)
        self.assertEqual(agg["micro_f1"], 0.75)
        self.assertEqual(agg["macro_precision"], 0.75)
        self.assertEqual(agg["macro_recall"], 0.75)
        self.assertEqual(agg["macro_f1"], 0.75)

    def test_evaluate_pair_and_summarize_records(self) -> None:
        pair = {
            "pair_id": "P001",
            "resume_id": "R01",
            "job_id": "J01",
            "resume_format": "txt",
            "experience_level": "fresher",
            "resume_domain": "software",
            "job_domain": "software",
            "contains_unseen_skills": False,
            "expected_matched_required": ["Python"],
            "expected_missing_required": ["SQL"],
            "expected_matched_preferred": [],
            "expected_missing_preferred": ["Docker"],
        }
        resume_meta = {
            "id": "R01",
            "length_bucket": "short",
            "expected_candidate_skills": ["Python"],
            "objective_only_skills": ["Rust"],
        }
        job_meta = {
            "id": "J01",
            "expected_job_title": "Backend Engineer",
            "expected_required_skills": ["Python", "SQL"],
            "expected_preferred_skills": ["Docker"],
        }
        actual = {
            "pipeline_status": "SUCCESS",
            "job_title": "Backend Engineer",
            "extracted_job_requirements": {
                "required_skills": ["Python", "SQL"],
                "preferred_skills": ["Docker"],
            },
            "candidate_profile": {
                "extracted_skills": ["Python"],
                "verified_skills": ["Python"],
                "model_association_audit": [{"llm_association_exact": True}],
                "taxonomy_breakdown": {},
                "provenance_breakdown": {},
            },
            "evidence_validation": [
                {"skill": "Python", "verification_status": "VERIFIED", "evidence_exists": True}
            ],
            "skill_matching": {
                "normalized_candidate_skills": ["python"],
                "matched_required_skills": ["Python"],
                "missing_required_skills": ["SQL"],
                "matched_preferred_skills": [],
                "missing_preferred_skills": ["Docker"],
            },
            "invalid_sentence_associations": 0,
        }
        ev = evaluate_stage25_pair(pair, resume_meta, job_meta, actual)
        self.assertTrue(ev["passed"])
        summary = summarize_stage25_records([ev])
        self.assertEqual(summary["strict_pass_count"], 1)
        self.assertEqual(summary["prf_metrics"]["end_to_end_classification"]["micro_f1"], 1.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
