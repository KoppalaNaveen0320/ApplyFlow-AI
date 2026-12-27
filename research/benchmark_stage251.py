"""Stage 2.5.1 Multi-Domain Extraction Benchmark & J17 Audited Evaluation Runner.

Evaluates `run_stage251_local_ai_job_matching_pipeline` (qwen2.5:3b via local Ollama) on:
1. Stage 2.4 regression check (original 15 scenarios run on both Stage 2.4 & Stage 2.5.1 separately).
2. All 110 independent Stage 2.5 resume-job pairs (`.pdf`, `.docx`, `.txt`), reported against:
   - Original locked `stage25_dataset/annotations.json` (unmodified)
   - Documented versioned correction `stage25_dataset/annotations_v251_j17_verified.json`
     fixing ONLY the verified J17 ground-truth omission ('AWS or Azure or GCP').
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from benchmark_stage1_qwen25 import SCENARIOS
from benchmark_stage24 import _summarize_reports, evaluate_scenario_with_integrity_audit
from benchmark_stage25 import (
    ANNOTATIONS_PATH,
    METRIC_DEFINITIONS,
    _group_breakdown,
    evaluate_stage25_pair,
    extract_text_from_document,
    summarize_stage25_records,
)
from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_GENERATE_URL,
    PipelineError,
    _default_ollama_transport,
    run_stage24_local_ai_job_matching_pipeline,
    run_stage251_local_ai_job_matching_pipeline,
)
from test_skill_matching import validate_skill_matching


STAGE25_BASELINE_RESULTS_PATH = Path("benchmark_stage25_results.json")
J17_CORRECTED_ANNOTATIONS_PATH = Path("stage25_dataset/annotations_v251_j17_verified.json")
STAGE251_RESULTS_PATH = Path("benchmark_stage251_results.json")
REQUEST_TIMEOUT_SECONDS = 120.0


def build_versioned_j17_corrected_annotations(
    source_path: Path = ANNOTATIONS_PATH,
    target_path: Path = J17_CORRECTED_ANNOTATIONS_PATH,
) -> Dict[str, Any]:
    """Create a versioned ground-truth correction fixing ONLY J17's missing 'AWS or Azure or GCP' branches.

    Original `stage25_dataset/annotations.json` is never overwritten.
    """
    orig = json.loads(source_path.read_text(encoding="utf-8"))
    corrected = copy.deepcopy(orig)
    corrected["annotation_version"] = "2.5.1-j17-verified"
    corrected["parent_annotations"] = str(source_path.as_posix())
    corrected["version_changelog"] = [
        {
            "job_id": "J17",
            "source_text": "Multi-Cloud Platform Architect\nRequired: AWS or Azure or GCP, Terraform, Kubernetes.\nPreferred: Docker, PostgreSQL.",
            "previous_expected_required_skills": ["AWS", "Terraform", "Kubernetes"],
            "verified_expected_required_skills": ["AWS OR Azure OR GCP", "Terraform", "Kubernetes"],
            "reason": "Manual audit confirmed jobs/J17.txt explicitly specifies 'AWS or Azure or GCP'; original annotation omitted Azure and GCP alternatives.",
            "affected_pairs": ["P061", "P068", "P069"],
        }
    ]

    resumes_by_id = {r["id"]: r for r in corrected["resumes"]}
    jobs_by_id = {j["id"]: j for j in corrected["jobs"]}
    j17 = jobs_by_id["J17"]
    j17["expected_required_skills"] = ["AWS OR Azure OR GCP", "Terraform", "Kubernetes"]

    for pair in corrected["pairs"]:
        if pair["job_id"] == "J17":
            res_meta = resumes_by_id[pair["resume_id"]]
            recomputed = validate_skill_matching(
                required_skills=j17["expected_required_skills"],
                preferred_skills=j17["expected_preferred_skills"],
                candidate_skills=res_meta["expected_candidate_skills"],
            )
            pair["expected_matched_required"] = recomputed["matched_required_skills"]
            pair["expected_missing_required"] = recomputed["missing_required_skills"]
            pair["expected_matched_preferred"] = recomputed["matched_preferred_skills"]
            pair["expected_missing_preferred"] = recomputed["missing_preferred_skills"]

    target_path.write_text(json.dumps(corrected, indent=2), encoding="utf-8")
    return corrected


def _run_pipeline_with_telemetry(
    pipeline_fn: Callable[..., Dict[str, Any]],
    resume_text: str,
    job_text: str,
    *,
    model: str = DEFAULT_OLLAMA_MODEL,
    transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> tuple[Dict[str, Any], List[Dict[str, Any]], float]:
    import statistics
    import time

    base_transport = transport or _default_ollama_transport
    request_logs: List[Dict[str, Any]] = []

    def _wrapped(url: str, payload: Dict[str, Any], t_sec: float) -> Dict[str, Any]:
        step_name = "job_extraction" if len(request_logs) == 0 else "resume_extraction"
        t0 = time.perf_counter()
        try:
            outer = base_transport(url, payload, t_sec)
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

    t_pair0 = time.perf_counter()
    actual = pipeline_fn(
        resume_text,
        job_text,
        ollama_url=OLLAMA_GENERATE_URL,
        model=model,
        timeout_seconds=REQUEST_TIMEOUT_SECONDS,
        ollama_transport=_wrapped,
    )
    pair_elapsed = round(time.perf_counter() - t_pair0, 3)
    return actual, request_logs, pair_elapsed


def _run_regression_with_fn(
    label: str,
    pipeline_fn: Callable[..., Dict[str, Any]],
    *,
    model: str = DEFAULT_OLLAMA_MODEL,
    transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    import statistics

    reports: List[Dict[str, Any]] = []
    req_latencies: List[float] = []
    sc_latencies: List[float] = []

    for sc in SCENARIOS:
        print(f"[{label} | {model}] Scenario {sc.id:02d}/15: {sc.name} ...", flush=True)
        actual, req_logs, sc_elapsed = _run_pipeline_with_telemetry(
            pipeline_fn, sc.resume_text, sc.job_description_text, model=model, transport=transport
        )
        ev = evaluate_scenario_with_integrity_audit(sc, actual)
        ev["scenario_duration_seconds"] = sc_elapsed
        ev["request_logs"] = req_logs
        if not ev["timed_out"]:
            sc_latencies.append(sc_elapsed)
        for rl in req_logs:
            if rl["status"] == "OK":
                req_latencies.append(rl["duration_seconds"])
        reports.append(ev)
        print(
            f"  -> status={ev['pipeline_status']}, passed={ev['passed']}, "
            f"cls_ok={ev['classification_match']}, ext_FP={ev['extraction_false_positives']}, elapsed={sc_elapsed}s",
            flush=True,
        )

    avg_req = round(statistics.mean(req_latencies), 3) if req_latencies else 0.0
    med_req = round(statistics.median(req_latencies), 3) if req_latencies else 0.0
    return {
        "model": model,
        "summary": _summarize_reports(model, reports, avg_req, med_req),
        "scenario_avg_latency_seconds": round(statistics.mean(sc_latencies), 3) if sc_latencies else 0.0,
        "scenario_median_latency_seconds": round(statistics.median(sc_latencies), 3) if sc_latencies else 0.0,
        "scenarios": reports,
    }


def _build_evaluation_slice(
    annotations: Dict[str, Any],
    raw_pair_runs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Score stored pipeline outputs deterministically against a given annotations dict."""
    resume_map = {r["id"]: r for r in annotations["resumes"]}
    job_map = {j["id"]: j for j in annotations["jobs"]}
    pair_map = {p["pair_id"]: p for p in annotations["pairs"]}

    evaluated: List[Dict[str, Any]] = []
    for run in raw_pair_runs:
        pair = pair_map[run["pair_id"]]
        res_meta = resume_map[pair["resume_id"]]
        job_meta = job_map[pair["job_id"]]
        ev = evaluate_stage25_pair(
            pair,
            res_meta,
            job_meta,
            run["actual"],
            parse_error=run["parse_error"],
        )
        ev["pair_duration_seconds"] = run["pair_duration_seconds"]
        ev["request_logs"] = run["request_logs"]
        evaluated.append(ev)

    return {
        "overall_summary": summarize_stage25_records(evaluated),
        "by_document_format": _group_breakdown(evaluated, "resume_format"),
        "by_experience_level": _group_breakdown(evaluated, "experience_level"),
        "by_job_domain": _group_breakdown(evaluated, "job_domain"),
        "by_skill_visibility": _group_breakdown(evaluated, "contains_unseen_skills"),
        "by_resume_length": _group_breakdown(evaluated, "length_bucket"),
        "pairs": evaluated,
    }


def run_stage251_benchmark(
    annotations_path: Path = ANNOTATIONS_PATH,
    corrected_annotations_path: Path = J17_CORRECTED_ANNOTATIONS_PATH,
    results_path: Path = STAGE251_RESULTS_PATH,
    model: str = DEFAULT_OLLAMA_MODEL,
    transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
    max_pairs: Optional[int] = None,
) -> Dict[str, Any]:
    """Run Stage 2.4 stability regression + Stage 2.5.1 regression + 110-pair multi-domain validation."""
    orig_annotations = json.loads(annotations_path.read_text(encoding="utf-8"))
    corr_annotations = build_versioned_j17_corrected_annotations(annotations_path, corrected_annotations_path)

    # 1. Confirm unmodified Stage 2.4 15-scenario regression stability AND evaluate Stage 2.5.1 on the 15 scenarios
    stage24_reg = _run_regression_with_fn(
        "Stage 2.4 Stability", run_stage24_local_ai_job_matching_pipeline, model=model, transport=transport
    )
    stage251_reg = _run_regression_with_fn(
        "Stage 2.5.1 Regression", run_stage251_local_ai_job_matching_pipeline, model=model, transport=transport
    )

    # 2. Execute Stage 2.5.1 once across all 110 real PDF/DOCX/TXT pairs
    resume_map = {r["id"]: r for r in orig_annotations["resumes"]}
    job_map = {j["id"]: j for j in orig_annotations["jobs"]}
    pairs = orig_annotations["pairs"][:max_pairs] if max_pairs else orig_annotations["pairs"]

    raw_runs: List[Dict[str, Any]] = []
    total_n = len(pairs)
    for idx, pair in enumerate(pairs, start=1):
        res_meta = resume_map[pair["resume_id"]]
        job_meta = job_map[pair["job_id"]]
        res_file = annotations_path.parent / res_meta["file"]
        job_file = annotations_path.parent / job_meta["file"]
        res_text, res_err = extract_text_from_document(res_file)
        job_text, job_err = extract_text_from_document(job_file)
        parse_err = res_err or job_err

        print(
            f"[Stage 2.5.1 | {model}] Pair {idx:03d}/{total_n} "
            f"({pair['pair_id']}: {pair['resume_id']}[{pair['resume_format']}/{pair['experience_level']}] "
            f"x {pair['job_id']}[{pair['job_domain']}]) ...",
            flush=True,
        )
        if parse_err:
            actual = {"pipeline_status": "ERROR_DOCUMENT_PARSE", "error": parse_err}
            req_logs: List[Dict[str, Any]] = []
            pair_elapsed = 0.0
        else:
            actual, req_logs, pair_elapsed = _run_pipeline_with_telemetry(
                run_stage251_local_ai_job_matching_pipeline, res_text, job_text, model=model, transport=transport
            )

        preview_ev = evaluate_stage25_pair(pair, res_meta, job_meta, actual, parse_error=parse_err)
        c_f1 = preview_ev["candidate_prf"]["f1"] if preview_ev["candidate_prf"] else 0.0
        cls_f1 = preview_ev["classification_prf"]["f1"] if preview_ev["classification_prf"] else 0.0
        print(
            f"  -> status={preview_ev['pipeline_status']}, passed={preview_ev['passed']}, "
            f"cand_F1={c_f1}, cls_F1={cls_f1}, ext_FP={preview_ev['extraction_false_positives']}, "
            f"cls_FP={preview_ev['classification_false_positives']}, elapsed={pair_elapsed}s",
            flush=True,
        )
        raw_runs.append(
            {
                "pair_id": pair["pair_id"],
                "actual": actual,
                "parse_error": parse_err,
                "request_logs": req_logs,
                "pair_duration_seconds": pair_elapsed,
            }
        )

    eval_original = _build_evaluation_slice(orig_annotations, raw_runs)
    # Build versioned evaluation only on matching pair IDs if max_pairs slice was passed
    corr_slice_annotations = copy.deepcopy(corr_annotations)
    if max_pairs:
        corr_slice_annotations["pairs"] = corr_slice_annotations["pairs"][:max_pairs]
    eval_j17_corrected = _build_evaluation_slice(corr_slice_annotations, raw_runs)

    prior_stage25 = None
    if STAGE25_BASELINE_RESULTS_PATH.exists():
        prior_stage25 = json.loads(STAGE25_BASELINE_RESULTS_PATH.read_text(encoding="utf-8")).get(
            "stage25_dataset_evaluation", {}
        ).get("overall_summary")

    result = {
        "benchmark_stage": "Stage 2.5.1 - Multi-Domain Skill Extraction Improvement",
        "model": model,
        "dataset_counts": orig_annotations["counts"],
        "metric_definitions": METRIC_DEFINITIONS,
        "stage25_baseline_overall_summary": prior_stage25,
        "stage24_stability_regression": stage24_reg,
        "stage251_15_scenario_regression": stage251_reg,
        "stage251_dataset_evaluation_original_annotations": eval_original,
        "stage251_dataset_evaluation_j17_verified_annotations": {
            "annotation_version": corr_annotations["annotation_version"],
            "changelog": corr_annotations["version_changelog"],
            **eval_j17_corrected,
        },
    }
    results_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Saved Stage 2.5.1 benchmark results to {results_path}", flush=True)
    return result


if __name__ == "__main__":
    run_stage251_benchmark()
