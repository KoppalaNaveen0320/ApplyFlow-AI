"""Stage 2.2 Comparative Benchmark: qwen2.5:3b vs qwen3:4b on Unmodified Stage 2.1 Pipeline.

Fairness guarantees:
- Same 15 scenarios and unmodified ground truth from benchmark_stage1_qwen25.py.
- Same Stage 2.1 prompts, schemas, deterministic validators, temperature=0, format="json".
- Same 120-second per-request timeout for both models.
- Captures per-request latency, token counts (prompt_eval_count, eval_count), and raw Ollama envelopes.
- Records timeouts strictly as timeouts (separate from extraction failures) and separates
  completed-scenario accuracy from overall benchmark completion.
"""

import argparse
import json
from pathlib import Path
import statistics
import time
from typing import Any, Dict, List, Optional, Tuple
import urllib.request

from benchmark_stage1_qwen25 import SCENARIOS, _evaluate_scenario
from test_local_ai_pipeline import (
    OLLAMA_GENERATE_URL,
    PipelineError,
    _default_ollama_transport,
    run_stage21_local_ai_job_matching_pipeline,
)


MODELS_TO_COMPARE: Tuple[str, ...] = ("qwen2.5:3b", "qwen3:4b")
REQUEST_TIMEOUT_SECONDS = 120.0
BASE_OLLAMA_URL = "http://localhost:11434"


def inspect_installed_models(models: Tuple[str, ...] = MODELS_TO_COMPARE) -> Dict[str, Any]:
    """Verify Ollama reachability, installed model presence, and native /api/show metadata."""
    with urllib.request.urlopen(f"{BASE_OLLAMA_URL}/api/version", timeout=5.0) as resp:
        version_info = json.loads(resp.read().decode("utf-8"))
    with urllib.request.urlopen(f"{BASE_OLLAMA_URL}/api/tags", timeout=5.0) as resp:
        tags_info = json.loads(resp.read().decode("utf-8"))

    installed = [m.get("name", "") for m in tags_info.get("models", []) if isinstance(m, dict)]
    missing = [m for m in models if m not in installed]
    if missing:
        raise RuntimeError(f"Required Ollama model(s) not installed: {missing}. Installed: {installed}")

    model_metadata: Dict[str, Any] = {}
    for name in models:
        req = urllib.request.Request(
            f"{BASE_OLLAMA_URL}/api/show",
            data=json.dumps({"name": name}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            raw_show = json.loads(resp.read().decode("utf-8"))
        model_metadata[name] = {
            "capabilities": raw_show.get("capabilities", []),
            "details": raw_show.get("details", {}),
            "parameters": raw_show.get("parameters"),
        }

    return {
        "ollama_version": version_info.get("version"),
        "installed_models": installed,
        "model_metadata": model_metadata,
    }


def _evaluate_model(model_name: str, timeout_seconds: float = REQUEST_TIMEOUT_SECONDS) -> Dict[str, Any]:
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
                        "total_duration_ns": outer.get("total_duration"),
                        "load_duration_ns": outer.get("load_duration"),
                        "prompt_eval_count": outer.get("prompt_eval_count") or 0,
                        "eval_count": outer.get("eval_count") or 0,
                        "done_reason": outer.get("done_reason"),
                        "raw_response": outer.get("response", ""),
                        "raw_thinking": outer.get("thinking"),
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
                        "raw_thinking": None,
                    }
                )
                raise

        print(f"[{model_name}] Scenario {sc.id:02d}/15: {sc.name} ...", flush=True)
        sc_t0 = time.perf_counter()
        actual = run_stage21_local_ai_job_matching_pipeline(
            sc.resume_text,
            sc.job_description_text,
            ollama_url=OLLAMA_GENERATE_URL,
            model=model_name,
            timeout_seconds=timeout_seconds,
            ollama_transport=_recording_transport,
        )
        sc_elapsed = round(time.perf_counter() - sc_t0, 3)

        status = actual.get("pipeline_status", "")
        timed_out = status == "ERROR_OLLAMA_TIMEOUT"
        schema_err = bool(actual.get("schema_error")) or status == "ERROR_INVALID_LLM_SCHEMA"
        evaluated = _evaluate_scenario(sc, actual)

        # Record timeouts strictly as timeouts rather than false-negative extraction failures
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
    schema_errors = sum(1 for r in completed if r["schema_error"])
    invalid_sentence_refs = sum(r["invalid_sentence_reference_count"] for r in completed)
    invalid_sentence_assocs = sum(r["invalid_sentence_associations"] for r in completed)

    def _pct(num: int, den: int) -> float:
        return round((num / den) * 100.0, 2) if den > 0 else 0.0

    # Completed-scenario counts (separating timeouts from model extraction/classification performance)
    comp_title_ok = sum(1 for r in completed if r["job_title_match"])
    comp_req_ok = sum(1 for r in completed if r["required_extraction_match"])
    comp_pref_ok = sum(1 for r in completed if r["preferred_extraction_match"])
    comp_cand_ok = sum(1 for r in completed if r["candidate_extraction_match"])
    comp_ev_ok = sum(1 for r in completed if r["evidence_validation_accurate"])
    comp_cls_ok = sum(1 for r in completed if r["classification_match"])

    # Overall counts across all 15 scenarios
    overall_extraction_checks = comp_title_ok + comp_req_ok + comp_pref_ok + comp_cand_ok

    summary = {
        "model": model_name,
        "request_timeout_seconds": timeout_seconds,
        "total_scenarios": total,
        "completed_scenarios": completed_count,
        "timeout_count": timeout_count,
        "completion_rate_pct": _pct(completed_count, total),
        "scenario_pass_count": passed_count,
        "overall_pass_rate_pct": _pct(passed_count, total),
        "completed_pass_rate_pct": _pct(passed_count, completed_count),
        # Completed-scenario extraction & validation accuracies (timeouts excluded from accuracy denominators)
        "completed_accuracies": {
            "job_title_extraction_accuracy_pct": _pct(comp_title_ok, completed_count),
            "required_skill_extraction_accuracy_pct": _pct(comp_req_ok, completed_count),
            "preferred_skill_extraction_accuracy_pct": _pct(comp_pref_ok, completed_count),
            "candidate_skill_extraction_accuracy_pct": _pct(comp_cand_ok, completed_count),
            "overall_extraction_accuracy_pct": _pct(overall_extraction_checks, completed_count * 4),
            "evidence_validation_accuracy_pct": _pct(comp_ev_ok, completed_count),
            "end_to_end_classification_accuracy_pct": _pct(comp_cls_ok, completed_count),
        },
        # Overall benchmark metrics across all 15 scenarios
        "overall_all_15_rates": {
            "job_title_extraction_accuracy_pct": _pct(comp_title_ok, total),
            "required_skill_extraction_accuracy_pct": _pct(comp_req_ok, total),
            "preferred_skill_extraction_accuracy_pct": _pct(comp_pref_ok, total),
            "candidate_skill_extraction_accuracy_pct": _pct(comp_cand_ok, total),
            "overall_extraction_accuracy_pct": _pct(overall_extraction_checks, total * 4),
            "evidence_validation_accuracy_pct": _pct(comp_ev_ok, total),
            "end_to_end_classification_accuracy_pct": _pct(comp_cls_ok, total),
        },
        "false_positives": sum(r["false_positives"] for r in completed),
        "false_negatives": sum(r["false_negatives"] for r in completed),
        "schema_errors": schema_errors,
        "invalid_sentence_references": invalid_sentence_refs,
        "invalid_sentence_associations": invalid_sentence_assocs,
        "latency_and_tokens": {
            "completed_requests": len(completed_request_latencies),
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
            "total_tokens": total_prompt_tokens + total_eval_tokens,
        },
        "long_document_scenarios": {
            f"scenario_{r['id']}": {
                "name": r["name"],
                "status": r["pipeline_status"],
                "passed": r["passed"],
                "timed_out": r["timed_out"],
                "duration_seconds": r["scenario_duration_seconds"],
                "FP": r["false_positives"],
                "FN": r["false_negatives"],
            }
            for r in scenario_reports
            if r["id"] in (2, 3, 14)
        },
    }

    return {"summary": summary, "scenarios": scenario_reports}


def run_comparison(
    models: Tuple[str, ...] = MODELS_TO_COMPARE,
    timeout_seconds: float = REQUEST_TIMEOUT_SECONDS,
    output_path: Path = Path("benchmark_stage22_comparison_results.json"),
) -> Dict[str, Any]:
    env_info = inspect_installed_models(models)
    print("Ollama Version:", env_info["ollama_version"], flush=True)
    for m, meta in env_info["model_metadata"].items():
        print(f"Model {m}: capabilities={meta['capabilities']}, size={meta['details'].get('parameter_size')}", flush=True)

    results_by_model: Dict[str, Any] = {}
    for model_name in models:
        print(f"\n==================== RUNNING {model_name} ====================", flush=True)
        results_by_model[model_name] = _evaluate_model(model_name, timeout_seconds=timeout_seconds)

    report = {
        "environment": env_info,
        "comparison_summary": {m: data["summary"] for m, data in results_by_model.items()},
        "models": results_by_model,
    }
    output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== STAGE 2.2 COMPARISON SUMMARY ===")
    print(json.dumps(report["comparison_summary"], indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Stage 2.2 Ollama model comparison on Stage 2.1 pipeline.")
    parser.add_argument(
        "--models",
        nargs="+",
        default=list(MODELS_TO_COMPARE),
        help="Ollama model names to benchmark (default: qwen2.5:3b qwen3:4b)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=REQUEST_TIMEOUT_SECONDS,
        help="Per-request timeout in seconds (default: 120.0)",
    )
    args = parser.parse_args()
    run_comparison(models=tuple(args.models), timeout_seconds=args.timeout)
