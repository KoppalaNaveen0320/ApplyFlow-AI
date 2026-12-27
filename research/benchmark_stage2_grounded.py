"""Stage 2 Grounded Pipeline Benchmark (qwen2.5:3b) & Comparison with Stage 1.

Reuses the exact 15 predefined scenarios and ground-truth evaluator from Stage 1
without altering expectations, measuring improvements in extraction, evidence grounding,
classification accuracy, empty extraction failures, and invalid sentence references.
"""

import json
from pathlib import Path
from typing import Any, Dict, List

from benchmark_stage1_qwen25 import SCENARIOS, _evaluate_scenario
from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    run_grounded_local_ai_job_matching_pipeline,
)


def run_stage2_benchmark(
    stage1_path: Path = Path("benchmark_stage1_results.json"),
    stage2_path: Path = Path("benchmark_stage2_results.json"),
) -> Dict[str, Any]:
    scenario_reports: List[Dict[str, Any]] = []
    empty_skill_extraction_failures = 0
    total_invalid_sentence_refs = 0

    for sc in SCENARIOS:
        print(f"[Stage 2] Running Scenario {sc.id:02d}/15: {sc.name} ...", flush=True)
        actual = run_grounded_local_ai_job_matching_pipeline(
            sc.resume_text,
            sc.job_description_text,
            model=DEFAULT_OLLAMA_MODEL,
            timeout_seconds=60.0,
        )
        evaluated = _evaluate_scenario(sc, actual)
        cand_prof = actual.get("candidate_profile", {})
        ext_skills = cand_prof.get("extracted_skills", [])
        if sc.expected_candidate_skills and len(ext_skills) == 0:
            empty_skill_extraction_failures += 1
        inv_ref_count = int(actual.get("invalid_sentence_reference_count", 0) or 0)
        total_invalid_sentence_refs += inv_ref_count
        evaluated["invalid_sentence_reference_count"] = inv_ref_count
        evaluated["empty_candidate_extraction"] = bool(sc.expected_candidate_skills and len(ext_skills) == 0)

        scenario_reports.append(evaluated)
        print(
            f"  -> status={evaluated['pipeline_status']}, passed={evaluated['passed']}, "
            f"FP={evaluated['false_positives']}, FN={evaluated['false_negatives']}, "
            f"inv_refs={inv_ref_count}",
            flush=True,
        )

    total = len(scenario_reports)
    passed = sum(1 for r in scenario_reports if r["passed"])
    failed = total - passed
    total_fp = sum(r["false_positives"] for r in scenario_reports)
    total_fn = sum(r["false_negatives"] for r in scenario_reports)

    extraction_checks = sum(
        sum(
            [
                1 if r["job_title_match"] else 0,
                1 if r["required_extraction_match"] else 0,
                1 if r["preferred_extraction_match"] else 0,
                1 if r["candidate_extraction_match"] else 0,
            ]
        )
        for r in scenario_reports
    )
    extraction_accuracy_pct = round((extraction_checks / (total * 4)) * 100.0, 2)
    evidence_accurate_count = sum(1 for r in scenario_reports if r["evidence_validation_accurate"])
    evidence_accuracy_pct = round((evidence_accurate_count / total) * 100.0, 2)
    classification_match_count = sum(1 for r in scenario_reports if r["classification_match"])
    classification_accuracy_pct = round((classification_match_count / total) * 100.0, 2)

    stage2_summary = {
        "model": DEFAULT_OLLAMA_MODEL,
        "total_scenarios": total,
        "passed": passed,
        "failed": failed,
        "total_false_positives": total_fp,
        "total_false_negatives": total_fn,
        "extraction_accuracy_pct": extraction_accuracy_pct,
        "extraction_checks_passed": extraction_checks,
        "extraction_checks_total": total * 4,
        "evidence_validation_accuracy_pct": evidence_accuracy_pct,
        "evidence_validation_accurate_scenarios": evidence_accurate_count,
        "skill_classification_accuracy_pct": classification_accuracy_pct,
        "skill_classification_accurate_scenarios": classification_match_count,
        "empty_skill_extraction_failures": empty_skill_extraction_failures,
        "invalid_sentence_reference_count": total_invalid_sentence_refs,
    }

    stage1_summary: Dict[str, Any] = {}
    if stage1_path.exists():
        stage1_data = json.loads(stage1_path.read_text(encoding="utf-8"))
        stage1_summary = stage1_data.get("summary", {})

    comparison = {
        "stage1": stage1_summary,
        "stage2": stage2_summary,
        "deltas": {
            "passed_delta": passed - int(stage1_summary.get("passed", 0)),
            "false_positives_delta": total_fp - int(stage1_summary.get("total_false_positives", 0)),
            "false_negatives_delta": total_fn - int(stage1_summary.get("total_false_negatives", 0)),
            "extraction_accuracy_pct_delta": round(
                extraction_accuracy_pct - float(stage1_summary.get("extraction_accuracy_pct", 0.0)), 2
            ),
            "classification_accuracy_pct_delta": round(
                classification_accuracy_pct - float(stage1_summary.get("skill_classification_accuracy_pct", 0.0)), 2
            ),
        },
    }

    report = {
        "comparison": comparison,
        "summary": stage2_summary,
        "scenarios": scenario_reports,
    }
    stage2_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== STAGE 1 vs STAGE 2 COMPARISON ===")
    print(json.dumps(comparison, indent=2))
    return report


if __name__ == "__main__":
    run_stage2_benchmark()
