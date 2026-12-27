"""Stage 2.4 Benchmark Runner & Metric Integrity Audit (qwen2.5:3b).

Reuses the unmodified 15 scenarios and ground-truth expectations from Stage 1,
adds deterministic sentence association resolution, and separates:
- Extraction FP/FN vs End-to-End Classification FP/FN
- Evidence Validator Integrity vs Sentence Association Accuracy
- Literal Subskill Mentions vs Hallucinated FPs
- Completed-scenario accuracy vs Overall benchmark completion
"""

from dataclasses import asdict
import json
from pathlib import Path
import statistics
import time
from typing import Any, Dict, List, Set, Tuple

from benchmark_stage1_qwen25 import (
    SCENARIOS,
    BenchmarkScenario,
    _norm_title,
    _req_signatures,
)
from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    OLLAMA_GENERATE_URL,
    PipelineError,
    SUBSKILL_PARENT_MAP,
    _default_ollama_transport,
    run_stage24_local_ai_job_matching_pipeline,
)
from test_skill_matching import normalize_skill


REQUEST_TIMEOUT_SECONDS = 120.0

METRIC_DEFINITIONS: Dict[str, str] = {
    "extraction_accuracy": (
        "Share of completed scenarios where extracted job_title, required_skills, "
        "preferred_skills, and raw extracted candidate_skills match predefined ground truth."
    ),
    "evidence_validity": (
        "Share of completed scenarios where validator invariants hold: 0 VERIFIED claims with "
        "evidence_exists=False, 0 unverified/invalid/objective skills leaked into verified_skills "
        "or matching engine."
    ),
    "sentence_association_accuracy": (
        "Share of completed scenarios with 0 unresolved wrong/invalid sentence associations "
        "(evaluated alongside model_sentence_association_accuracy showing how often the raw LLM "
        "pointed to exact supporting IDs before deterministic resolution)."
    ),
    "classification_accuracy": (
        "Share of completed scenarios where end-to-end matched_required, missing_required, "
        "matched_preferred, and missing_preferred AST sets equal ground truth."
    ),
    "extraction_false_positives_and_negatives": (
        "Set differences between extracted (req/pref/cand) sets and ground truth. Audited separately "
        "from literal subskill mentions (e.g. EC2/S3 under AWS)."
    ),
    "classification_false_positives_and_negatives": (
        "End-to-end misses/false-matches in skill_matching (surfaces skills rejected downstream by "
        "evidence validation such as Java in S2 or PostgreSQL/Docker in S8 when Stage 2.3 lost them)."
    ),
    "scenario_pass_criteria": (
        "Strict AND gate: pipeline_status=='SUCCESS', job_title_match, required_extraction_match, "
        "preferred_extraction_match, candidate_extraction_match, evidence_validation_accurate, "
        "sentence_association_match, and classification_match must ALL be True."
    ),
}


def evaluate_scenario_with_integrity_audit(
    sc: BenchmarkScenario,
    actual: Dict[str, Any],
) -> Dict[str, Any]:
    """Audit both raw extraction metrics AND downstream validation/classification metrics cleanly."""
    status = actual.get("pipeline_status", "")
    timed_out = status == "ERROR_OLLAMA_TIMEOUT"
    schema_err = bool(actual.get("schema_error")) or status == "ERROR_INVALID_LLM_SCHEMA"
    extraction_errors: List[str] = []
    validation_errors: List[str] = []

    if status != "SUCCESS":
        if status.startswith("ERROR_INVALID_LLM") or status.startswith("ERROR_INVALID_REQUIREMENT"):
            extraction_errors.append(f"{status}: {actual.get('error')}")
        else:
            validation_errors.append(f"{status}: {actual.get('error')}")
        return {
            "id": sc.id,
            "name": sc.name,
            "passed": False,
            "timed_out": timed_out,
            "schema_error": schema_err,
            "pipeline_status": status,
            "job_title_match": False,
            "required_extraction_match": False,
            "preferred_extraction_match": False,
            "candidate_extraction_match": False,
            "evidence_validation_accurate": False,
            "sentence_association_match": False,
            "model_sentence_association_exact": False,
            "classification_match": False,
            "extraction_false_positives": 0,
            "extraction_false_negatives": 0,
            "literal_subskill_fp_count": 0,
            "classification_false_positives": 0,
            "classification_false_negatives": 0,
            "invalid_sentence_associations": 0,
            "extraction_errors": extraction_errors,
            "validation_errors": validation_errors,
            "input": {"resume_text": sc.resume_text, "job_description_text": sc.job_description_text},
            "expected": asdict(sc),
            "actual": actual,
        }

    # 1. Extraction checks vs ground truth
    actual_title = actual.get("job_title", "")
    job_title_match = _norm_title(actual_title) == _norm_title(sc.expected_job_title)
    if not job_title_match:
        extraction_errors.append(f"Title mismatch: expected {sc.expected_job_title!r}, got {actual_title!r}")

    ext_req = actual.get("extracted_job_requirements", {})
    act_req_list = ext_req.get("required_skills", [])
    act_pref_list = ext_req.get("preferred_skills", [])

    exp_req_sigs, _ = _req_signatures(sc.expected_required_skills)
    act_req_sigs, bad_req = _req_signatures(act_req_list)
    exp_pref_sigs, _ = _req_signatures(sc.expected_preferred_skills)
    act_pref_sigs, bad_pref = _req_signatures(act_pref_list)

    req_fp = len(act_req_sigs - exp_req_sigs)
    req_fn = len(exp_req_sigs - act_req_sigs)
    pref_fp = len(act_pref_sigs - exp_pref_sigs)
    pref_fn = len(exp_pref_sigs - act_pref_sigs)

    required_extraction_match = (act_req_sigs == exp_req_sigs) and not bad_req
    preferred_extraction_match = (act_pref_sigs == exp_pref_sigs) and not bad_pref
    if not required_extraction_match:
        extraction_errors.append(f"Required mismatch: expected {sc.expected_required_skills}, got {act_req_list}")
    if not preferred_extraction_match:
        extraction_errors.append(f"Preferred mismatch: expected {sc.expected_preferred_skills}, got {act_pref_list}")

    cand_prof = actual.get("candidate_profile", {})
    act_cand_raw = cand_prof.get("extracted_skills", [])
    exp_cand_norm = {normalize_skill(s) for s in sc.expected_candidate_skills}
    act_cand_norm = {normalize_skill(s) for s in act_cand_raw}
    cand_fp_set = act_cand_norm - exp_cand_norm
    cand_fn_set = exp_cand_norm - act_cand_norm
    candidate_extraction_match = act_cand_norm == exp_cand_norm
    literal_subskill_fps = sorted(
        sk for sk in cand_fp_set if sk in SUBSKILL_PARENT_MAP and normalize_skill(SUBSKILL_PARENT_MAP[sk]) in act_cand_norm
    )
    if cand_fp_set:
        extraction_errors.append(f"Candidate FPs vs ground truth: {sorted(cand_fp_set)}")
    if cand_fn_set:
        extraction_errors.append(f"Candidate FNs vs ground truth: {sorted(cand_fn_set)}")

    # 2. Evidence validator integrity
    ev_rows = actual.get("evidence_validation", [])
    verified_skills = cand_prof.get("verified_skills", [])
    sm = actual.get("skill_matching", {})
    matched_norm_cands = set(sm.get("normalized_candidate_skills", []))
    verified_norm = {normalize_skill(s) for s in verified_skills}

    ev_ok = True
    for row in ev_rows:
        st = row.get("verification_status")
        ex = row.get("evidence_exists")
        sk = normalize_skill(row.get("skill", ""))
        if st == "VERIFIED" and not ex:
            ev_ok = False
            validation_errors.append(f"{sk!r} marked VERIFIED despite evidence_exists=False.")
        if st != "VERIFIED" and (sk in verified_norm or sk in matched_norm_cands):
            ev_ok = False
            validation_errors.append(f"Non-VERIFIED skill {sk!r} leaked into matching.")
    if verified_norm != matched_norm_cands:
        ev_ok = False
        validation_errors.append("verified_skills != normalized_candidate_skills.")

    # 3. Sentence association accuracy (separating raw LLM hints vs resolved Stage 2.4 associations)
    inv_assoc = int(actual.get("invalid_sentence_associations", 0) or 0)
    sentence_association_match = inv_assoc == 0
    assoc_audit = cand_prof.get("model_association_audit", [])
    model_association_exact = all(item.get("llm_association_exact", True) for item in assoc_audit)

    # 4. End-to-end classification accuracy + end-to-end FP/FN
    act_mr_sigs, _ = _req_signatures(sm.get("matched_required_skills", []))
    act_msr_sigs, _ = _req_signatures(sm.get("missing_required_skills", []))
    act_mp_sigs, _ = _req_signatures(sm.get("matched_preferred_skills", []))
    act_msp_sigs, _ = _req_signatures(sm.get("missing_preferred_skills", []))

    exp_mr_sigs, _ = _req_signatures(sc.expected_matched_required)
    exp_msr_sigs, _ = _req_signatures(sc.expected_missing_required)
    exp_mp_sigs, _ = _req_signatures(sc.expected_matched_preferred)
    exp_msp_sigs, _ = _req_signatures(sc.expected_missing_preferred)

    cls_fp = len(act_mr_sigs - exp_mr_sigs) + len(act_mp_sigs - exp_mp_sigs)
    cls_fn = len(exp_mr_sigs - act_mr_sigs) + len(exp_mp_sigs - act_mp_sigs)

    classification_match = (
        act_mr_sigs == exp_mr_sigs
        and act_msr_sigs == exp_msr_sigs
        and act_mp_sigs == exp_mp_sigs
        and act_msp_sigs == exp_msp_sigs
    )
    if not classification_match:
        validation_errors.append(
            f"Classification mismatch: matched_req={sm.get('matched_required_skills')}, "
            f"missing_req={sm.get('missing_required_skills')}, "
            f"matched_pref={sm.get('matched_preferred_skills')}, "
            f"missing_pref={sm.get('missing_preferred_skills')}"
        )

    scenario_passed = (
        job_title_match
        and required_extraction_match
        and preferred_extraction_match
        and candidate_extraction_match
        and ev_ok
        and sentence_association_match
        and classification_match
    )

    return {
        "id": sc.id,
        "name": sc.name,
        "passed": scenario_passed,
        "timed_out": False,
        "schema_error": False,
        "pipeline_status": status,
        "job_title_match": job_title_match,
        "required_extraction_match": required_extraction_match,
        "preferred_extraction_match": preferred_extraction_match,
        "candidate_extraction_match": candidate_extraction_match,
        "evidence_validation_accurate": ev_ok,
        "sentence_association_match": sentence_association_match,
        "model_sentence_association_exact": model_association_exact,
        "classification_match": classification_match,
        "extraction_false_positives": req_fp + pref_fp + len(cand_fp_set),
        "extraction_false_negatives": req_fn + pref_fn + len(cand_fn_set),
        "literal_subskill_fp_count": len(literal_subskill_fps),
        "classification_false_positives": cls_fp,
        "classification_false_negatives": cls_fn,
        "invalid_sentence_associations": inv_assoc,
        "extraction_errors": extraction_errors,
        "validation_errors": validation_errors,
        "input": {"resume_text": sc.resume_text, "job_description_text": sc.job_description_text},
        "expected": asdict(sc),
        "actual": actual,
    }


def _recompute_stage23_integrity(stage23_path: Path) -> Dict[str, Any]:
    """Re-audit stored Stage 2.3 scenarios using the exact unified Stage 2.4 metric definitions."""
    if not stage23_path.exists():
        return {}
    raw = json.loads(stage23_path.read_text(encoding="utf-8"))
    by_id = {sc.id: sc for sc in SCENARIOS}
    audited = [evaluate_scenario_with_integrity_audit(by_id[r["id"]], r["actual"]) for r in raw.get("scenarios", [])]
    return _summarize_reports(DEFAULT_OLLAMA_MODEL, audited, raw.get("summary", {}).get("avg_request_latency_seconds"), raw.get("summary", {}).get("median_request_latency_seconds"))


def _summarize_reports(
    model_name: str,
    reports: List[Dict[str, Any]],
    avg_req_lat: Any = None,
    med_req_lat: Any = None,
) -> Dict[str, Any]:
    total = len(reports)
    completed = [r for r in reports if not r["timed_out"]]
    comp_n = len(completed)

    def _pct(num: int, den: int) -> float:
        return round((num / den) * 100.0, 2) if den > 0 else 0.0

    title_ok = sum(1 for r in completed if r["job_title_match"])
    req_ok = sum(1 for r in completed if r["required_extraction_match"])
    pref_ok = sum(1 for r in completed if r["preferred_extraction_match"])
    cand_ok = sum(1 for r in completed if r["candidate_extraction_match"])
    ev_ok = sum(1 for r in completed if r["evidence_validation_accurate"])
    assoc_ok = sum(1 for r in completed if r["sentence_association_match"])
    model_assoc_ok = sum(1 for r in completed if r["model_sentence_association_exact"])
    cls_ok = sum(1 for r in completed if r["classification_match"])
    passed_n = sum(1 for r in reports if r["passed"])

    return {
        "model": model_name,
        "total_scenarios": total,
        "completed_scenarios": comp_n,
        "timeout_count": total - comp_n,
        "completion_rate_pct": _pct(comp_n, total),
        "scenario_pass_count": passed_n,
        "overall_pass_rate_pct": _pct(passed_n, total),
        "completed_accuracies": {
            "job_title_extraction_accuracy_pct": _pct(title_ok, comp_n),
            "required_skill_extraction_accuracy_pct": _pct(req_ok, comp_n),
            "preferred_skill_extraction_accuracy_pct": _pct(pref_ok, comp_n),
            "candidate_skill_extraction_accuracy_pct": _pct(cand_ok, comp_n),
            "overall_extraction_accuracy_pct": _pct(title_ok + req_ok + pref_ok + cand_ok, comp_n * 4),
            "evidence_validity_accuracy_pct": _pct(ev_ok, comp_n),
            "resolved_sentence_association_accuracy_pct": _pct(assoc_ok, comp_n),
            "model_sentence_association_accuracy_pct": _pct(model_assoc_ok, comp_n),
            "classification_accuracy_pct": _pct(cls_ok, comp_n),
        },
        "extraction_false_positives": sum(r["extraction_false_positives"] for r in completed),
        "extraction_false_negatives": sum(r["extraction_false_negatives"] for r in completed),
        "literal_subskill_fp_count": sum(r["literal_subskill_fp_count"] for r in completed),
        "classification_false_positives": sum(r["classification_false_positives"] for r in completed),
        "classification_false_negatives": sum(r["classification_false_negatives"] for r in completed),
        "invalid_sentence_associations": sum(r["invalid_sentence_associations"] for r in completed),
        "schema_errors": sum(1 for r in completed if r["schema_error"]),
        "avg_request_latency_seconds": avg_req_lat,
        "median_request_latency_seconds": med_req_lat,
    }


def run_stage24_benchmark(
    stage23_path: Path = Path("benchmark_stage23_results.json"),
    stage24_path: Path = Path("benchmark_stage24_results.json"),
) -> Dict[str, Any]:
    reports: List[Dict[str, Any]] = []
    req_latencies: List[float] = []
    sc_latencies: List[float] = []

    for sc in SCENARIOS:
        request_logs: List[Dict[str, Any]] = []

        def _transport(url: str, payload: Dict[str, Any], t_sec: float) -> Dict[str, Any]:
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

        print(f"[Stage 2.4 | {DEFAULT_OLLAMA_MODEL}] Scenario {sc.id:02d}/15: {sc.name} ...", flush=True)
        sc_t0 = time.perf_counter()
        actual = run_stage24_local_ai_job_matching_pipeline(
            sc.resume_text,
            sc.job_description_text,
            ollama_url=OLLAMA_GENERATE_URL,
            model=DEFAULT_OLLAMA_MODEL,
            timeout_seconds=REQUEST_TIMEOUT_SECONDS,
            ollama_transport=_transport,
        )
        sc_elapsed = round(time.perf_counter() - sc_t0, 3)

        evaluated = evaluate_scenario_with_integrity_audit(sc, actual)
        evaluated["scenario_duration_seconds"] = sc_elapsed
        evaluated["request_logs"] = request_logs
        if not evaluated["timed_out"]:
            sc_latencies.append(sc_elapsed)
        for rl in request_logs:
            if rl["status"] == "OK":
                req_latencies.append(rl["duration_seconds"])
        reports.append(evaluated)

        print(
            f"  -> status={evaluated['pipeline_status']}, passed={evaluated['passed']}, "
            f"ext_FP={evaluated['extraction_false_positives']}, ext_FN={evaluated['extraction_false_negatives']}, "
            f"cls_FN={evaluated['classification_false_negatives']}, assoc_ok={evaluated['sentence_association_match']}, "
            f"elapsed={sc_elapsed}s",
            flush=True,
        )

    avg_req = round(statistics.mean(req_latencies), 3) if req_latencies else 0.0
    med_req = round(statistics.median(req_latencies), 3) if req_latencies else 0.0
    stage24_summary = _summarize_reports(DEFAULT_OLLAMA_MODEL, reports, avg_req, med_req)
    stage24_summary["avg_scenario_latency_seconds"] = round(statistics.mean(sc_latencies), 3) if sc_latencies else 0.0
    stage24_summary["median_scenario_latency_seconds"] = round(statistics.median(sc_latencies), 3) if sc_latencies else 0.0

    stage23_audited = _recompute_stage23_integrity(stage23_path)

    report = {
        "metric_definitions": METRIC_DEFINITIONS,
        "comparison": {
            "stage2_3_audited": stage23_audited,
            "stage2_4": stage24_summary,
        },
        "summary": stage24_summary,
        "scenarios": reports,
    }
    stage24_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== STAGE 2.3 (AUDITED) vs STAGE 2.4 COMPARISON ===")
    print(json.dumps(report["comparison"], indent=2))
    return report


if __name__ == "__main__":
    run_stage24_benchmark()
