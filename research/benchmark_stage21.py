"""Stage 2.1 Benchmark Runner (qwen2.5:3b) comparing Stage 1, Stage 2, and Stage 2.1.

Reuses the unmodified 15 scenarios and ground-truth evaluator from benchmark_stage1_qwen25.py.
"""

import json
from pathlib import Path
from typing import Any, Dict, List

from benchmark_stage1_qwen25 import SCENARIOS, _evaluate_scenario
from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    run_stage21_local_ai_job_matching_pipeline,
)


def run_stage21_benchmark(
    stage1_path: Path = Path("benchmark_stage1_results.json"),
    stage2_path: Path = Path("benchmark_stage2_results.json"),
    stage21_path: Path = Path("benchmark_stage21_results.json"),
) -> Dict[str, Any]:
    scenario_reports: List[Dict[str, Any]] = []
    empty_skill_extraction_failures = 0
    total_invalid_sentence_associations = 0
    schema_error_count = 0

    for sc in SCENARIOS:
        print(f"[Stage 2.1] Running Scenario {sc.id:02d}/15: {sc.name} ...", flush=True)
        actual = run_stage21_local_ai_job_matching_pipeline(
            sc.resume_text,
            sc.job_description_text,
            model=DEFAULT_OLLAMA_MODEL,
            timeout_seconds=60.0,
        )
        evaluated = _evaluate_scenario(sc, actual)
        cand_prof = actual.get("candidate_profile", {})
        ext_skills = cand_prof.get("extracted_skills", [])

        is_empty_collapse = bool(sc.expected_candidate_skills and len(ext_skills) == 0)
        if is_empty_collapse:
            empty_skill_extraction_failures += 1

        inv_assoc = int(actual.get("invalid_sentence_associations", 0) or 0)
        total_invalid_sentence_associations += inv_assoc

        is_schema_error = bool(actual.get("schema_error")) or actual.get("pipeline_status") == "ERROR_INVALID_LLM_SCHEMA"
        if is_schema_error:
            schema_error_count += 1

        evaluated["invalid_sentence_associations"] = inv_assoc
        evaluated["invalid_sentence_reference_count"] = int(actual.get("invalid_sentence_reference_count", 0) or 0)
        evaluated["wrong_sentence_association_count"] = int(actual.get("wrong_sentence_association_count", 0) or 0)
        evaluated["empty_candidate_extraction"] = is_empty_collapse
        evaluated["schema_error"] = is_schema_error
        scenario_reports.append(evaluated)

        print(
            f"  -> status={evaluated['pipeline_status']}, passed={evaluated['passed']}, "
            f"FP={evaluated['false_positives']}, FN={evaluated['false_negatives']}, "
            f"inv_assoc={inv_assoc}, schema_err={is_schema_error}",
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

    stage21_summary = {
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
        "invalid_sentence_associations": total_invalid_sentence_associations,
        "schema_errors": schema_error_count,
    }

    stage1_summary: Dict[str, Any] = {}
    if stage1_path.exists():
        stage1_summary = json.loads(stage1_path.read_text(encoding="utf-8")).get("summary", {})

    stage2_summary: Dict[str, Any] = {}
    if stage2_path.exists():
        s2_raw = json.loads(stage2_path.read_text(encoding="utf-8"))
        stage2_summary = dict(s2_raw.get("summary", {}))
        # Derive Stage 2 schema_errors & invalid_sentence_associations cleanly from stored scenarios
        s2_scenarios = s2_raw.get("scenarios", [])
        stage2_summary.setdefault(
            "schema_errors",
            sum(1 for r in s2_scenarios if r.get("pipeline_status") == "ERROR_INVALID_LLM_SCHEMA"),
        )
        s2_inv = 0
        for r in s2_scenarios:
            s2_inv += int(r.get("invalid_sentence_reference_count", 0) or 0)
            for ev in r.get("actual", {}).get("evidence_validation", []):
                if ev.get("verification_status") == "INVALID_EVIDENCE" and ev.get("evidence_exists"):
                    s2_inv += 1
        stage2_summary.setdefault("invalid_sentence_associations", s2_inv)

    comparison = {
        "stage1": stage1_summary,
        "stage2": stage2_summary,
        "stage2_1": stage21_summary,
    }
    report = {
        "comparison": comparison,
        "summary": stage21_summary,
        "scenarios": scenario_reports,
    }
    stage21_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== STAGE 1 vs STAGE 2 vs STAGE 2.1 COMPARISON ===")
    print(json.dumps(comparison, indent=2))
    return report


if __name__ == "__main__":
    run_stage21_benchmark()
