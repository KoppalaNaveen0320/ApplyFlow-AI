"""Automated unit tests for the isolated End-to-End Local AI Job Matching Pipeline.

Uses mocked Ollama transport responses for deterministic CI-safe execution without
requiring a running Ollama server, and verifies end-to-end schema, evidence gating,
AND/OR requirement validation, and strict failure handling.
"""

import io
import json
import socket
import unittest
from unittest.mock import patch
import urllib.error

import test_local_ai_pipeline as pipeline
from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_GENERATE_URL,
    PipelineError,
    run_local_ai_job_matching_pipeline,
)


def _mock_ollama_sequence(*responses):
    """Build a mock transport returning pre-canned Ollama JSON envelopes in sequence."""
    queue = list(responses)
    calls = []

    def _transport(url, payload, timeout):
        calls.append({"url": url, "payload": payload, "timeout": timeout})
        if not queue:
            raise AssertionError("Unexpected extra call to Ollama transport.")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    return _transport, calls


class LocalAIJobMatchingPipelineTests(unittest.TestCase):
    SAMPLE_RESUME = (
        "Backend Engineer experienced in REST APIs using Python and FastAPI. "
        "Designed PostgreSQL database schemas and containerized services with Docker."
    )
    SAMPLE_JD = (
        "Senior Backend Engineer\n"
        "Required: Python, Django or FastAPI, PostgreSQL, Docker and AWS.\n"
        "Preferred: Kubernetes or Terraform, Redis."
    )

    def test_01_successful_complete_pipeline_and_and_or_requirements(self):
        job_json = {
            "job_title": "Senior Backend Engineer",
            "required_skills": ["Python", "Django OR FastAPI", "AWS AND Docker", "PostgreSQL"],
            "preferred_skills": ["Kubernetes OR Terraform", "Docker"],
        }
        cand_json = {
            "skills": ["Python", "FastAPI", "PostgreSQL", "Docker", "Terraform"],
            "evidence": {
                "Python": "REST APIs using Python and FastAPI",
                "FastAPI": "REST APIs using Python and FastAPI",
                "PostgreSQL": "Designed PostgreSQL database schemas",
                "Docker": "containerized services with Docker",
                "Terraform": "Built Terraform modules for cloud provisioning",  # NOT in resume -> fabricated!
            },
        }
        transport, calls = _mock_ollama_sequence(
            {"response": json.dumps(job_json)},
            {"response": json.dumps(cand_json)},
        )

        res = run_local_ai_job_matching_pipeline(
            self.SAMPLE_RESUME,
            self.SAMPLE_JD,
            ollama_transport=transport,
        )

        # Verify Ollama target endpoint and qwen2.5:3b model were invoked
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["url"], OLLAMA_GENERATE_URL)
        self.assertEqual(calls[0]["payload"]["model"], DEFAULT_OLLAMA_MODEL)
        self.assertEqual(calls[1]["payload"]["model"], DEFAULT_OLLAMA_MODEL)

        # Verify Phase 4 output structure & no compatibility percentage
        self.assertEqual(
            set(res.keys()),
            {
                "job_title",
                "extracted_job_requirements",
                "candidate_profile",
                "evidence_validation",
                "skill_matching",
                "pipeline_status",
                "error",
            },
        )
        self.assertNotIn("compatibility_score", res)
        self.assertNotIn("compatibility_score", res["skill_matching"])

        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertIsNone(res["error"])
        self.assertEqual(res["job_title"], "Senior Backend Engineer")

        # Terraform had fabricated evidence, so it MUST NOT pass into skill_matching
        self.assertEqual(
            res["candidate_profile"]["verified_skills"],
            ["Python", "FastAPI", "PostgreSQL", "Docker"],
        )
        self.assertEqual(res["candidate_profile"]["unverified_skills"], ["Terraform"])

        sm = res["skill_matching"]
        # AWS AND Docker fails because candidate has Docker (verified) but lacks AWS
        self.assertEqual(sm["matched_required_skills"], ["Python", "Django OR FastAPI", "PostgreSQL"])
        self.assertEqual(sm["missing_required_skills"], ["AWS AND Docker"])
        # Kubernetes OR Terraform fails because fabricated Terraform was blocked by evidence validation!
        self.assertEqual(sm["matched_preferred_skills"], ["Docker"])
        self.assertEqual(sm["missing_preferred_skills"], ["Kubernetes OR Terraform"])

    def test_02_missing_required_and_preferred_matching(self):
        job_json = {
            "job_title": "Platform Engineer",
            "required_skills": ["Python AND Kubernetes", "Go"],
            "preferred_skills": ["PostgreSQL", "Redis OR Memcached"],
        }
        cand_json = {
            "skills": ["Python", "PostgreSQL"],
            "evidence": {
                "Python": "REST APIs using Python",
                "PostgreSQL": "Designed PostgreSQL database schemas",
            },
        }
        transport, _ = _mock_ollama_sequence(
            {"response": json.dumps(job_json)},
            {"response": json.dumps(cand_json)},
        )
        res = run_local_ai_job_matching_pipeline(self.SAMPLE_RESUME, self.SAMPLE_JD, ollama_transport=transport)
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(res["skill_matching"]["matched_required_skills"], [])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["Python AND Kubernetes", "Go"])
        self.assertEqual(res["skill_matching"]["matched_preferred_skills"], ["PostgreSQL"])
        self.assertEqual(res["skill_matching"]["missing_preferred_skills"], ["Redis OR Memcached"])

    def test_03_fabricated_and_mismatched_evidence_blocked_from_matching(self):
        resume = "Developed enterprise Java backends and SQL queries."
        jd = "Backend Engineer requiring JavaScript, Python, and Java."
        job_json = {
            "job_title": "Backend Engineer",
            "required_skills": ["JavaScript", "Python", "Java"],
            "preferred_skills": [],
        }
        cand_json = {
            "skills": ["JavaScript", "Python", "Java"],
            "evidence": {
                "JavaScript": "Developed enterprise Java backends",  # quote exists, wrong skill!
                "Python": "Expert in Python microservices",         # fabricated quote!
                "Java": "Developed enterprise Java backends",       # genuine quote & skill!
            },
        }
        transport, _ = _mock_ollama_sequence(
            {"response": json.dumps(job_json)},
            {"response": json.dumps(cand_json)},
        )
        res = run_local_ai_job_matching_pipeline(resume, jd, ollama_transport=transport)
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(res["candidate_profile"]["verified_skills"], ["Java"])
        self.assertEqual(res["candidate_profile"]["unverified_skills"], ["Python"])
        self.assertEqual(res["candidate_profile"]["invalid_evidence_skills"], ["JavaScript"])
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["Java"])
        self.assertEqual(res["skill_matching"]["missing_required_skills"], ["JavaScript", "Python"])

    def test_04_duplicate_skills_and_requirements_deduplicated(self):
        resume = "Designed Postgres database schemas and built REST API endpoints in Python."
        jd = "Python Engineer"
        job_json = {
            "job_title": "Python Engineer",
            "required_skills": ["PostgreSQL", "Postgres", "Python", "python"],
            "preferred_skills": ["REST APIs", "RESTful API"],
        }
        cand_json = {
            "skills": ["Postgres", "PostgreSQL", "Python", "python", "REST API"],
            "evidence": {
                "Postgres": "Designed Postgres database schemas",
                "PostgreSQL": "Designed Postgres database schemas",
                "Python": "built REST API endpoints in Python",
                "REST API": "built REST API endpoints in Python",
            },
        }
        transport, _ = _mock_ollama_sequence(
            {"response": json.dumps(job_json)},
            {"response": json.dumps(cand_json)},
        )
        res = run_local_ai_job_matching_pipeline(resume, jd, ollama_transport=transport)
        self.assertEqual(res["pipeline_status"], "SUCCESS")
        self.assertEqual(res["candidate_profile"]["verified_skills"], ["Postgres", "Python", "REST API"])
        self.assertEqual(res["skill_matching"]["matched_required_skills"], ["PostgreSQL", "Python"])
        self.assertEqual(res["skill_matching"]["matched_preferred_skills"], ["REST APIs"])

    def test_05_invalid_llm_json_and_missing_fields_rejected(self):
        # Invalid JSON syntax from LLM
        bad_json_transport, _ = _mock_ollama_sequence({"response": "{not valid json"})
        res1 = run_local_ai_job_matching_pipeline(self.SAMPLE_RESUME, self.SAMPLE_JD, ollama_transport=bad_json_transport)
        self.assertEqual(res1["pipeline_status"], "ERROR_INVALID_LLM_JSON")
        self.assertEqual(res1["skill_matching"], {})
        self.assertTrue(res1["error"])

        # Missing required fields in job extraction JSON
        missing_job_field, _ = _mock_ollama_sequence({"response": json.dumps({"job_title": "Eng", "required_skills": []})})
        res2 = run_local_ai_job_matching_pipeline(self.SAMPLE_RESUME, self.SAMPLE_JD, ollama_transport=missing_job_field)
        self.assertEqual(res2["pipeline_status"], "ERROR_INVALID_LLM_SCHEMA")
        self.assertEqual(res2["skill_matching"], {})

        # Missing 'evidence' field in candidate JSON
        missing_cand_field, _ = _mock_ollama_sequence(
            {"response": json.dumps({"job_title": "Eng", "required_skills": ["Python"], "preferred_skills": []})},
            {"response": json.dumps({"skills": ["Python"]})},
        )
        res3 = run_local_ai_job_matching_pipeline(self.SAMPLE_RESUME, self.SAMPLE_JD, ollama_transport=missing_cand_field)
        self.assertEqual(res3["pipeline_status"], "ERROR_INVALID_LLM_SCHEMA")
        self.assertEqual(res3["skill_matching"], {})

    def test_06_malformed_job_requirement_from_llm_rejected(self):
        bad_req_job = {
            "job_title": "Backend Engineer",
            "required_skills": ["Python AND (Django OR )"],
            "preferred_skills": [],
        }
        cand_json = {
            "skills": ["Python"],
            "evidence": {"Python": "REST APIs using Python"},
        }
        transport, _ = _mock_ollama_sequence(
            {"response": json.dumps(bad_req_job)},
            {"response": json.dumps(cand_json)},
        )
        res = run_local_ai_job_matching_pipeline(self.SAMPLE_RESUME, self.SAMPLE_JD, ollama_transport=transport)
        self.assertEqual(res["pipeline_status"], "ERROR_INVALID_REQUIREMENT")
        self.assertEqual(res["skill_matching"], {})
        self.assertIn("Unexpected token ')'", res["error"])

    def test_07_empty_inputs_never_call_ollama(self):
        def _fail_if_called(*args, **kwargs):
            raise AssertionError("Ollama must not be called for empty inputs.")

        for resume, jd in [("", self.SAMPLE_JD), ("   \n ", self.SAMPLE_JD), (self.SAMPLE_RESUME, ""), (None, self.SAMPLE_JD)]:
            with self.subTest(resume=resume, jd=jd):
                res = run_local_ai_job_matching_pipeline(
                    resume,  # type: ignore[arg-type]
                    jd,
                    ollama_transport=_fail_if_called,
                )
                self.assertEqual(res["pipeline_status"], "ERROR_EMPTY_INPUT")
                self.assertEqual(res["skill_matching"], {})
                self.assertTrue(res["error"])

    def test_08_ollama_connection_failure_and_timeout_handling(self):
        # Simulate real URLError connection refused through default urllib transport
        with patch.object(
            pipeline.urllib.request,
            "urlopen",
            side_effect=urllib.error.URLError(ConnectionRefusedError("Connection refused")),
        ):
            res_conn = run_local_ai_job_matching_pipeline(self.SAMPLE_RESUME, self.SAMPLE_JD)
        self.assertEqual(res_conn["pipeline_status"], "ERROR_OLLAMA_UNAVAILABLE")
        self.assertEqual(res_conn["skill_matching"], {})
        self.assertIn("Unable to reach local Ollama", res_conn["error"])

        # Simulate timeout through default urllib transport
        with patch.object(
            pipeline.urllib.request,
            "urlopen",
            side_effect=urllib.error.URLError(socket.timeout("timed out")),
        ):
            res_timeout = run_local_ai_job_matching_pipeline(self.SAMPLE_RESUME, self.SAMPLE_JD, timeout_seconds=1.0)
        self.assertEqual(res_timeout["pipeline_status"], "ERROR_OLLAMA_TIMEOUT")
        self.assertEqual(res_timeout["skill_matching"], {})
        self.assertIn("timed out", res_timeout["error"])

        # Simulate HTTP 500 error
        http_err = urllib.error.HTTPError(
            OLLAMA_GENERATE_URL,
            500,
            "Internal Server Error",
            hdrs=None,
            fp=io.BytesIO(b"model crashed"),
        )
        with patch.object(pipeline.urllib.request, "urlopen", side_effect=http_err):
            res_http = run_local_ai_job_matching_pipeline(self.SAMPLE_RESUME, self.SAMPLE_JD)
        self.assertEqual(res_http["pipeline_status"], "ERROR_OLLAMA_HTTP")
        self.assertEqual(res_http["skill_matching"], {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
