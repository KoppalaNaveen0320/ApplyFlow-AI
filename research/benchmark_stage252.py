"""Stage 2.5.2 Independent Holdout Validation Benchmark Runner.

Evaluates the FROZEN Stage 2.5.1 pipeline (`run_stage251_local_ai_job_matching_pipeline`)
using `qwen2.5:3b` via local Ollama on the completely independent 65-pair holdout dataset
(`stage252_holdout_dataset/`), reading real `.pdf`, `.docx`, and `.txt` files.

Strictly enforces holdout integrity:
- Pipeline, vocabulary, aliases, prompts, and deterministic rules remain 100% frozen.
- Holdout ground truth (`holdout_annotations.json`) is locked before evaluation and never altered.
- Stage 2.5 baseline, Stage 2.5.1 original dataset, and Stage 2.5.2 holdout are reported
  side-by-side without ever combining datasets into one pooled score.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from benchmark_stage25 import (
    METRIC_DEFINITIONS,
    _group_breakdown,
    evaluate_stage25_pair,
    extract_text_from_document,
    summarize_stage25_records,
)
from benchmark_stage251 import _run_pipeline_with_telemetry
from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    run_stage251_local_ai_job_matching_pipeline,
)


HOLDOUT_DIR = Path("stage252_holdout_dataset")
HOLDOUT_ANNOTATIONS_PATH = HOLDOUT_DIR / "holdout_annotations.json"
STAGE25_RESULTS_PATH = Path("benchmark_stage25_results.json")
STAGE251_RESULTS_PATH = Path("benchmark_stage251_results.json")
HOLDOUT_RESULTS_PATH = Path("benchmark_stage252_results.json")


def _status_counts(pairs: List[Dict[str, Any]]) -> Dict[str, int]:
    counts = {"REVIEW_REQUIRED": 0, "UNVERIFIED": 0, "INVALID_EVIDENCE": 0, "VERIFIED": 0}
    for p in pairs:
        actual = p.get("actual", {})
        for row in actual.get("evidence_validation", []):
            st = row.get("verification_status", "")
            if st in counts:
                counts[st] += 1
    return counts


def _compact_comparison_row(summary: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not summary:
        return {}
    ca = summary.get("completed_accuracies", {})
    prf = summary.get("prf_metrics", {})
    err = summary.get("error_totals", {})
    lat = summary.get("latency", {})
    return {
        "total_pairs": summary.get("total_pairs"),
        "completed_pairs": summary.get("completed_pairs"),
        "completion_rate_pct": summary.get("completion_rate_pct"),
        "strict_pass_count": summary.get("strict_pass_count"),
        "strict_overall_pass_rate_pct": summary.get("strict_overall_pass_rate_pct"),
        "required_skill_extraction_accuracy_pct": ca.get("required_skill_extraction_accuracy_pct"),
        "preferred_skill_extraction_accuracy_pct": ca.get("preferred_skill_extraction_accuracy_pct"),
        "candidate_prf": prf.get("candidate_skills"),
        "classification_accuracy_pct": ca.get("classification_accuracy_pct"),
        "classification_prf": prf.get("end_to_end_classification"),
        "evidence_validity_accuracy_pct": ca.get("evidence_validity_accuracy_pct"),
        "resolved_sentence_association_accuracy_pct": ca.get("resolved_sentence_association_accuracy_pct"),
        "model_sentence_association_accuracy_pct": ca.get("model_sentence_association_accuracy_pct"),
        "error_totals": err,
        "latency": lat,
        "timeout_count": summary.get("timeout_count"),
        "parsing_error_count": summary.get("parsing_error_count"),
        "schema_error_count": summary.get("schema_error_count"),
    }


def run_stage252_holdout_benchmark(
    annotations_path: Path = HOLDOUT_ANNOTATIONS_PATH,
    results_path: Path = HOLDOUT_RESULTS_PATH,
    model: str = DEFAULT_OLLAMA_MODEL,
    transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
    max_pairs: Optional[int] = None,
) -> Dict[str, Any]:
    """Run the frozen Stage 2.5.1 pipeline on all Stage 2.5.2 independent holdout pairs."""
    annotations = json.loads(annotations_path.read_text(encoding="utf-8"))
    resume_map = {r["id"]: r for r in annotations["resumes"]}
    job_map = {j["id"]: j for j in annotations["jobs"]}
    pairs = annotations["pairs"][:max_pairs] if max_pairs else annotations["pairs"]

    pair_reports: List[Dict[str, Any]] = []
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
            f"[Stage 2.5.2 Holdout | {model}] Pair {idx:02d}/{total_n} "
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
                run_stage251_local_ai_job_matching_pipeline,
                res_text,
                job_text,
                model=model,
                transport=transport,
            )

        ev = evaluate_stage25_pair(pair, res_meta, job_meta, actual, parse_error=parse_err)
        ev["pair_duration_seconds"] = pair_elapsed
        ev["request_logs"] = req_logs
        pair_reports.append(ev)

        c_f1 = ev["candidate_prf"]["f1"] if ev["candidate_prf"] else 0.0
        cls_f1 = ev["classification_prf"]["f1"] if ev["classification_prf"] else 0.0
        rev_n = len(actual.get("candidate_profile", {}).get("review_skill_names", []))
        print(
            f"  -> status={ev['pipeline_status']}, passed={ev['passed']}, "
            f"cand_F1={c_f1}, cls_F1={cls_f1}, rev_req={rev_n}, elapsed={pair_elapsed}s",
            flush=True,
        )

    holdout_summary = summarize_stage25_records(pair_reports)
    holdout_status_counts = _status_counts(pair_reports)
    holdout_summary["evidence_status_counts"] = holdout_status_counts

    # Compute status counts separately by group as well
    def _group_with_review(key: str) -> Dict[str, Any]:
        grouped = _group_breakdown(pair_reports, key)
        for val_str, gsum in grouped.items():
            sub_pairs = [p for p in pair_reports if str(p[key]) == val_str]
            gsum["evidence_status_counts"] = _status_counts(sub_pairs)
        return grouped

    # Load prior uncombined benchmarks read-only for side-by-side comparison
    s25_summary = None
    if STAGE25_RESULTS_PATH.exists():
        s25_summary = (
            json.loads(STAGE25_RESULTS_PATH.read_text(encoding="utf-8"))
            .get("stage25_dataset_evaluation", {})
            .get("overall_summary")
        )

    s251_orig_summary = None
    s251_j17_summary = None
    if STAGE251_RESULTS_PATH.exists():
        s251_data = json.loads(STAGE251_RESULTS_PATH.read_text(encoding="utf-8"))
        s251_orig_summary = s251_data.get(
            "stage251_dataset_evaluation_original_annotations", {}
        ).get("overall_summary")
        s251_j17_summary = s251_data.get(
            "stage251_dataset_evaluation_j17_verified_annotations", {}
        ).get("overall_summary")

    result = {
        "benchmark_stage": "Stage 2.5.2 - Independent Holdout Validation",
        "evaluated_pipeline": "Stage 2.5.1 (FROZEN — unmodified)",
        "model": model,
        "dataset_counts": annotations["counts"],
        "metric_definitions": METRIC_DEFINITIONS,
        "uncombined_side_by_side_comparison": {
            "stage25_baseline_dataset": _compact_comparison_row(s25_summary),
            "stage251_original_dataset_locked_annotations": _compact_comparison_row(s251_orig_summary),
            "stage251_original_dataset_j17_verified": _compact_comparison_row(s251_j17_summary),
            "stage252_independent_holdout": _compact_comparison_row(holdout_summary),
        },
        "stage252_holdout_evaluation": {
            "overall_summary": holdout_summary,
            "by_job_domain": _group_with_review("job_domain"),
            "by_document_format": _group_with_review("resume_format"),
            "by_experience_level": _group_with_review("experience_level"),
            "by_skill_visibility": _group_with_review("contains_unseen_skills"),
            "by_resume_length": _group_with_review("length_bucket"),
            "pairs": pair_reports,
        },
    }
    results_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Saved Stage 2.5.2 holdout results to {results_path}", flush=True)
    return result


if __name__ == "__main__":
    run_stage252_holdout_benchmark()
