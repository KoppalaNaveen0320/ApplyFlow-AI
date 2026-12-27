"""Stage 2.3 Benchmark Runner (qwen2.5:3b) & Stage 2.1 vs Stage 2.3 Comparison.

Uses identical 15 scenarios and unmodified ground truth from benchmark_stage1_qwen25.py,
with identical 120.0s request timeout and temperature=0 parameters on qwen2.5:3b.
"""

import json
from pathlib import Path
import statistics
import time
from typing import Any, Dict, List

from benchmark_stage1_qwen25 import SCENARIOS, _evaluate_scenario
from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_GENERATE_URL,
    PipelineError,
    _default_ollama_transport,
    run_stage23_local_ai_job_matching_pipeline,
)


REQUEST_TIMEOUT_SECONDS = 120.0


def run_stage23_benchmark(
    stage22_path: Path = Path("benchmark_stage22_comparison_results.json"),
    stage21_path: Path = Path("benchmark_stage21_results.json"),
    stage23_path: Path = Path("benchmark_stage23_results.json"),
) -> Dict[str, Any]:
    scenario_reports: List[Dict[str, Any]] = []
    completed_request_latencies: List[float] = []
    completed_scenario_latencies: List[float] = []
    total_prompt_tokens = 0
    total_eval_tokens = 0

    for sc in SCENARIOS:
        request_logs: List[Dict[str, Any]] = []

        def _recording_transport(url: str, payload: Dict[str, Any], t_sec: float) -> Dict[str, Any]:
            step_name = "job_extraction" if len(request_logs) == 0 else "resume_extraction"
            t0 = time.perf_counter()
            try:
                outer = _default_ollama_transport(url, payload, t_sec)
                elapsed = round(time.perf_counter() - t0, 3)
                request_logs.append(
                    {
                        "step": step_name,
                        "status": "OK",
                        "duration_seconds": elapsed,
                        "prompt_eval_count": outer.get("prompt_eval_count") or 0,
                        "eval_count": outer.get("eval_count") or 0,
                        "raw_response": outer.get("response", ""),
                    }
                )
                return outer
            except PipelineError as exc:
                elapsed = round(time.perf_counter() - t0, 3)
                request_logs.append(
                    {
                        "step": step_name,
                        "status": exc.status,
                        "duration_seconds": elapsed,
                        "error": exc.message,
                        "prompt_eval_count": 0,
                        "eval_count": 0,
                        "raw_response": None,
                    }
                )
                raise

        print(f"[Stage 2.3 | {DEFAULT_OLLAMA_MODEL}] Scenario {sc.id:02d}/15: {sc.name} ...", flush=True)
        sc_t0 = time.perf_counter()
        actual = run_stage23_local_ai_job_matching_pipeline(
            sc.resume_text,
            sc.job_description_text,
            ollama_url=OLLAMA_GENERATE_URL,
            model=DEFAULT_OLLAMA_MODEL,
            timeout_seconds=REQUEST_TIMEOUT_SECONDS,
            ollama_transport=_recording_transport,
        )
        sc_elapsed = round(time.perf_counter() - sc_t0, 3)

        status = actual.get("pipeline_status", "")
        timed_out = status == "ERROR_OLLAMA_TIMEOUT"
        schema_err = bool(actual.get("schema_error")) or status == "ERROR_INVALID_LLM_SCHEMA"
        evaluated = _evaluate_scenario(sc, actual)

        if timed_out:
            evaluated["false_negatives"] = 0
            evaluated["false_positives"] = 0
            evaluated["timed_out"] = True
        else:
            evaluated["timed_out"] = False
            completed_scenario_latencies.append(sc_elapsed)

        for req_log in request_logs:
            if req_log["status"] == "OK":
                completed_request_latencies.append(req_log["duration_seconds"])
                total_prompt_tokens += int(req_log.get("prompt_eval_count") or 0)
                total_eval_tokens += int(req_log.get("eval_count") or 0)

        evaluated["scenario_duration_seconds"] = sc_elapsed
        evaluated["request_logs"] = request_logs
        evaluated["invalid_sentence_reference_count"] = int(actual.get("invalid_sentence_reference_count", 0) or 0)
        evaluated["wrong_sentence_association_count"] = int(actual.get("wrong_sentence_association_count", 0) or 0)
        evaluated["invalid_sentence_associations"] = int(actual.get("invalid_sentence_associations", 0) or 0)
        evaluated["schema_error"] = schema_err
        scenario_reports.append(evaluated)

        print(
            f"  -> status={status}, passed={evaluated['passed']}, timed_out={timed_out}, "
            f"FP={evaluated['false_positives']}, FN={evaluated['false_negatives']}, "
            f"elapsed={sc_elapsed}s",
            flush=True,
        )

    total = len(scenario_reports)
    completed = [r for r in scenario_reports if not r["timed_out"]]
    completed_count = len(completed)
    timeout_count = total - completed_count
    passed_count = sum(1 for r in scenario_reports if r["passed"])

    def _pct(num: int, den: int) -> float:
        return round((num / den) * 100.0, 2) if den > 0 else 0.0

    title_ok = sum(1 for r in completed if r["job_title_match"])
    req_ok = sum(1 for r in completed if r["required_extraction_match"])
    pref_ok = sum(1 for r in completed if r["preferred_extraction_match"])
    cand_ok = sum(1 for r in completed if r["candidate_extraction_match"])
    ev_ok = sum(1 for r in completed if r["evidence_validation_accurate"])
    cls_ok = sum(1 for r in completed if r["classification_match"])
    overall_ext_checks = title_ok + req_ok + pref_ok + cand_ok

    stage23_summary = {
        "model": DEFAULT_OLLAMA_MODEL,
        "request_timeout_seconds": REQUEST_TIMEOUT_SECONDS,
        "total_scenarios": total,
        "completed_scenarios": completed_count,
        "timeout_count": timeout_count,
        "scenario_pass_count": passed_count,
        "overall_pass_rate_pct": _pct(passed_count, total),
        "job_title_extraction_accuracy_pct": _pct(title_ok, completed_count),
        "required_skill_extraction_accuracy_pct": _pct(req_ok, completed_count),
        "preferred_skill_extraction_accuracy_pct": _pct(pref_ok, completed_count),
        "candidate_skill_extraction_accuracy_pct": _pct(cand_ok, completed_count),
        "overall_extraction_accuracy_pct": _pct(overall_ext_checks, completed_count * 4),
        "evidence_validation_accuracy_pct": _pct(ev_ok, completed_count),
        "classification_accuracy_pct": _pct(cls_ok, completed_count),
        "false_positives": sum(r["false_positives"] for r in completed),
        "false_negatives": sum(r["false_negatives"] for r in completed),
        "invalid_sentence_associations": sum(r["invalid_sentence_associations"] for r in completed),
        "schema_errors": sum(1 for r in completed if r["schema_error"]),
        "avg_request_latency_seconds": (
            round(statistics.mean(completed_request_latencies), 3) if completed_request_latencies else 0.0
        ),
        "median_request_latency_seconds": (
            round(statistics.median(completed_request_latencies), 3) if completed_request_latencies else 0.0
        ),
        "avg_scenario_latency_seconds": (
            round(statistics.mean(completed_scenario_latencies), 3) if completed_scenario_latencies else 0.0
        ),
        "median_scenario_latency_seconds": (
            round(statistics.median(completed_scenario_latencies), 3) if completed_scenario_latencies else 0.0
        ),
        "total_prompt_tokens": total_prompt_tokens,
        "total_eval_tokens": total_eval_tokens,
    }

    # Include Stage 2.1 (both original 60s baseline from benchmark_stage21_results.json and Stage 2.2's 120s qwen2.5:3b baseline)
    stage21_summary: Dict[str, Any] = {}
    if stage21_path.exists():
        stage21_summary = json.loads(stage21_path.read_text(encoding="utf-8")).get("summary", {})

    stage21_120s_summary: Dict[str, Any] = {}
    if stage22_path.exists():
        stage21_120s_summary = (
            json.loads(stage22_path.read_text(encoding="utf-8"))
            .get("comparison_summary", {})
            .get("qwen2.5:3b", {})
        )

    comparison = {
        "stage2_1_60s": stage21_summary,
        "stage2_1_120s_stage22_baseline": stage21_120s_summary,
        "stage2_3": stage23_summary,
    }

    report = {
        "comparison": comparison,
        "summary": stage23_summary,
        "scenarios": scenario_reports,
    }
    stage23_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== STAGE 2.1 vs STAGE 2.3 BENCHMARK SUMMARY ===")
    print(json.dumps(comparison, indent=2))
    return report


if __name__ == "__main__":
    run_stage23_benchmark()
