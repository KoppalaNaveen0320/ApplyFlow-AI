"""Stage 2.5 Independent Real-World Dataset Benchmark & Stage 2.4 Regression Runner.

Evaluates the UNMODIFIED Stage 2.4 local AI pipeline (qwen2.5:3b) on:
1. Original 15-scenario Stage 2.4 regression suite (reported strictly separately).
2. Independent Stage 2.5 dataset: 50 resumes (PDF, DOCX, TXT; 4 experience levels;
   7 domains; short & long; seen & unseen skills), 30 JDs, and 110 matching pairs.

Strictly adheres to Stage 2.5 constraints:
- Does NOT modify test_local_ai_pipeline.py, ground truth annotations, or Stage 1-2.4 results.
- Uses real extracted document text from PDF/DOCX/TXT files (never raw shortcuts).
- Computes macro/micro precision, recall, F1, extraction/evidence/association/classification
  accuracies, false positives/negatives, completion rate, latency, timeouts, schema errors,
  and breakdowns by document format, experience level, domain, length, and seen vs unseen skills.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import statistics
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import xml.etree.ElementTree as ET
import zipfile

import pypdf

from benchmark_stage1_qwen25 import SCENARIOS, _norm_title, _req_signatures
from benchmark_stage24 import (
    _summarize_reports,
    evaluate_scenario_with_integrity_audit,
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


DATASET_DIR = Path("stage25_dataset")
ANNOTATIONS_PATH = DATASET_DIR / "annotations.json"
STAGE24_BASELINE_PATH = Path("benchmark_stage24_results.json")
RESULTS_PATH = Path("benchmark_stage25_results.json")
REQUEST_TIMEOUT_SECONDS = 120.0

WORD_NS = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

METRIC_DEFINITIONS: Dict[str, Dict[str, str]] = {
    "precision_micro": {
        "formula": "TP_total / (TP_total + FP_total)",
        "denominator": "Total predicted items across all completed pairs (returns 0.0 when TP+FP=0 and FN>0, 1.0 when TP+FP+FN=0).",
    },
    "recall_micro": {
        "formula": "TP_total / (TP_total + FN_total)",
        "denominator": "Total ground-truth items across all completed pairs.",
    },
    "f1_micro": {
        "formula": "2 * P_micro * R_micro / (P_micro + R_micro)",
        "denominator": "Harmonic mean of micro precision and micro recall.",
    },
    "precision_recall_f1_macro": {
        "formula": "(1 / N_completed) * sum_i(metric_i)",
        "denominator": "Number of completed pairs N_completed (each pair weighed equally).",
    },
    "job_title_accuracy": {
        "formula": "count(norm(pred_title) == norm(gt_title)) / N_completed",
        "denominator": "Completed pairs.",
    },
    "required_skill_extraction_accuracy": {
        "formula": "count(AST_sig_set(pred_req) == AST_sig_set(gt_req)) / N_completed",
        "denominator": "Completed pairs (exact AST match preserving AND/OR expressions).",
    },
    "preferred_skill_extraction_accuracy": {
        "formula": "count(AST_sig_set(pred_pref) == AST_sig_set(gt_pref)) / N_completed",
        "denominator": "Completed pairs.",
    },
    "candidate_skill_extraction_accuracy": {
        "formula": "count(norm_set(pred_cand) == norm_set(gt_cand)) / N_completed",
        "denominator": "Completed pairs.",
    },
    "evidence_validity_accuracy": {
        "formula": "count(0 fabricated/unverified VERIFIED claims AND verified_set == matched_candidate_input) / N_completed",
        "denominator": "Completed pairs.",
    },
    "sentence_association_accuracy": {
        "formula": "count(unresolved_invalid_sentence_associations == 0) / N_completed",
        "denominator": "Completed pairs (compared separately against raw LLM hint exactness).",
    },
    "classification_accuracy": {
        "formula": "count(matched_req, missing_req, matched_pref, missing_pref all equal GT AST signatures) / N_completed",
        "denominator": "Completed pairs.",
    },
    "scenario_completion_rate": {
        "formula": "N_completed / N_total",
        "denominator": "All pairs attempted (110 for Stage 2.5 dataset; 15 for Stage 2.4 regression).",
    },
}


def _normalize_pdf_lines(raw_pdf_text: str) -> str:
    """Rejoin soft-wrapped visual PDF lines while preserving section headers and bullets."""
    lines = [ln.rstrip() for ln in raw_pdf_text.splitlines() if ln.strip()]
    out: List[str] = []
    heading_or_bullet = re.compile(
        r"^(Candidate\s+R\d+|"
        r"[A-Za-z][A-Za-z\s/&\-]{1,40}:|"
        r"[-*\u2022]\s|"
        r"\d+[.)]\s)"
    )
    for ln in lines:
        ln_clean = re.sub(r"\s+", " ", ln).strip()
        if not ln_clean:
            continue
        if (
            out
            and not heading_or_bullet.match(ln_clean)
            and not re.search(r"[.:!?;]$", out[-1])
            and not out[-1].startswith("Candidate ")
        ):
            out[-1] = f"{out[-1]} {ln_clean}"
        else:
            out.append(ln_clean)
    return "\n".join(out)


def extract_text_from_document(file_path: Path | str) -> Tuple[str, Optional[str]]:
    """Extract plain text from .txt, .pdf, or .docx safely without silent fallbacks."""
    path = Path(file_path)
    if not path.exists() or not path.is_file():
        return "", f"DOCUMENT_NOT_FOUND: {path}"
    if path.stat().st_size == 0:
        return "", f"EMPTY_DOCUMENT_FILE: {path.name} is 0 bytes"

    suffix = path.suffix.lower()
    if suffix == ".txt":
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            return "", f"TXT_DECODE_ERROR: {exc}"
        cleaned = text.strip()
        if not cleaned:
            return "", f"EMPTY_DOCUMENT_TEXT: {path.name} contains no text"
        return cleaned, None

    if suffix == ".pdf":
        try:
            reader = pypdf.PdfReader(str(path))
            page_texts: List[str] = []
            for page in reader.pages:
                extracted = page.extract_text() or ""
                if extracted.strip():
                    page_texts.append(_normalize_pdf_lines(extracted))
            joined = "\n".join(page_texts).strip()
        except Exception as exc:
            return "", f"CORRUPT_PDF_ERROR: {exc}"
        if not joined:
            return "", f"EMPTY_DOCUMENT_TEXT: PDF {path.name} extracted no text"
        return joined, None

    if suffix == ".docx":
        try:
            with zipfile.ZipFile(path, "r") as zf:
                if "word/document.xml" not in zf.namelist():
                    return "", f"CORRUPT_DOCX_ERROR: Missing word/document.xml in {path.name}"
                xml_bytes = zf.read("word/document.xml")
            root = ET.fromstring(xml_bytes)
            paragraphs: List[str] = []
            for p_elem in root.iter(f"{WORD_NS}p"):
                runs = [t.text or "" for t in p_elem.iter(f"{WORD_NS}t")]
                para = "".join(runs).strip()
                if para:
                    paragraphs.append(para)
            joined = "\n".join(paragraphs).strip()
        except Exception as exc:
            return "", f"CORRUPT_DOCX_ERROR: {exc}"
        if not joined:
            return "", f"EMPTY_DOCUMENT_TEXT: DOCX {path.name} contains no paragraphs"
        return joined, None

    return "", f"UNSUPPORTED_FORMAT: Extension {suffix!r} is not supported"


def _set_prf(pred: Set[Any], gt: Set[Any]) -> Dict[str, Any]:
    tp = len(pred & gt)
    fp = len(pred - gt)
    fn = len(gt - pred)
    if tp + fp + fn == 0:
        precision = recall = f1 = 1.0
    else:
        precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
    }


def _aggregate_micro_macro(items: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not items:
        return {
            "tp": 0,
            "fp": 0,
            "fn": 0,
            "micro_precision": 0.0,
            "micro_recall": 0.0,
            "micro_f1": 0.0,
            "macro_precision": 0.0,
            "macro_recall": 0.0,
            "macro_f1": 0.0,
        }
    tp = sum(x["tp"] for x in items)
    fp = sum(x["fp"] for x in items)
    fn = sum(x["fn"] for x in items)
    if tp + fp + fn == 0:
        mp = mr = mf1 = 1.0
    else:
        mp = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        mr = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        mf1 = (2 * mp * mr / (mp + mr)) if (mp + mr) > 0 else 0.0
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "micro_precision": round(mp, 4),
        "micro_recall": round(mr, 4),
        "micro_f1": round(mf1, 4),
        "macro_precision": round(statistics.mean(x["precision"] for x in items), 4),
        "macro_recall": round(statistics.mean(x["recall"] for x in items), 4),
        "macro_f1": round(statistics.mean(x["f1"] for x in items), 4),
    }


def evaluate_stage25_pair(
    pair: Dict[str, Any],
    resume_meta: Dict[str, Any],
    job_meta: Dict[str, Any],
    actual: Dict[str, Any],
    *,
    parse_error: Optional[str] = None,
) -> Dict[str, Any]:
    """Evaluate one Stage 2.5 resume-job pair against pre-annotated ground truth."""
    status = "ERROR_DOCUMENT_PARSE" if parse_error else actual.get("pipeline_status", "")
    timed_out = status == "ERROR_OLLAMA_TIMEOUT"
    schema_err = bool(actual.get("schema_error")) or status == "ERROR_INVALID_LLM_SCHEMA"
    parsing_err = bool(parse_error)

    base_meta = {
        "pair_id": pair["pair_id"],
        "resume_id": pair["resume_id"],
        "job_id": pair["job_id"],
        "resume_format": pair["resume_format"],
        "experience_level": pair["experience_level"],
        "resume_domain": pair["resume_domain"],
        "job_domain": pair["job_domain"],
        "length_bucket": resume_meta["length_bucket"],
        "contains_unseen_skills": pair["contains_unseen_skills"],
        "pipeline_status": status,
        "completed": status == "SUCCESS",
        "timed_out": timed_out,
        "schema_error": schema_err,
        "parsing_error": parsing_err,
        "parse_error_detail": parse_error,
    }

    if status != "SUCCESS":
        return {
            **base_meta,
            "passed": False,
            "job_title_match": False,
            "required_extraction_match": False,
            "preferred_extraction_match": False,
            "candidate_extraction_match": False,
            "evidence_validation_accurate": False,
            "sentence_association_match": False,
            "model_sentence_association_exact": False,
            "classification_match": False,
            "candidate_prf": None,
            "required_prf": None,
            "preferred_prf": None,
            "overall_extraction_prf": None,
            "classification_prf": None,
            "extraction_false_positives": 0,
            "extraction_false_negatives": 0,
            "classification_false_positives": 0,
            "classification_false_negatives": 0,
            "invalid_sentence_associations": 0,
            "unverified_or_review_skills": [],
            "objective_rejected_skills": [],
            "failure_reasons": [parse_error or f"{status}: {actual.get('error')}"],
            "actual": actual,
        }

    failure_reasons: List[str] = []
    actual_title = actual.get("job_title", "")
    job_title_match = _norm_title(actual_title) == _norm_title(job_meta["expected_job_title"])
    if not job_title_match:
        failure_reasons.append(f"Title mismatch: expected {job_meta['expected_job_title']!r}, got {actual_title!r}")

    ext_req = actual.get("extracted_job_requirements", {})
    exp_req_sigs, _ = _req_signatures(job_meta["expected_required_skills"])
    act_req_sigs, bad_req = _req_signatures(ext_req.get("required_skills", []))
    exp_pref_sigs, _ = _req_signatures(job_meta["expected_preferred_skills"])
    act_pref_sigs, bad_pref = _req_signatures(ext_req.get("preferred_skills", []))

    req_prf = _set_prf(act_req_sigs, exp_req_sigs)
    pref_prf = _set_prf(act_pref_sigs, exp_pref_sigs)
    required_extraction_match = (act_req_sigs == exp_req_sigs) and not bad_req
    preferred_extraction_match = (act_pref_sigs == exp_pref_sigs) and not bad_pref
    if not required_extraction_match:
        failure_reasons.append(
            f"Required extraction mismatch: FP={sorted(act_req_sigs - exp_req_sigs)}, FN={sorted(exp_req_sigs - act_req_sigs)}"
        )
    if not preferred_extraction_match:
        failure_reasons.append(
            f"Preferred extraction mismatch: FP={sorted(act_pref_sigs - exp_pref_sigs)}, FN={sorted(exp_pref_sigs - act_pref_sigs)}"
        )

    cand_prof = actual.get("candidate_profile", {})
    exp_cand_norm = {normalize_skill(s) for s in resume_meta["expected_candidate_skills"]}
    act_cand_raw = cand_prof.get("extracted_skills", [])
    act_cand_norm = {normalize_skill(s) for s in act_cand_raw}
    cand_prf = _set_prf(act_cand_norm, exp_cand_norm)
    candidate_extraction_match = act_cand_norm == exp_cand_norm
    if not candidate_extraction_match:
        failure_reasons.append(
            f"Candidate extraction mismatch: FP={sorted(act_cand_norm - exp_cand_norm)}, FN={sorted(exp_cand_norm - act_cand_norm)}"
        )

    # Pooled overall extraction P/R/F1 across required + preferred + candidate sets (tagged by bucket)
    gt_all = (
        {("req", sig) for sig in exp_req_sigs}
        | {("pref", sig) for sig in exp_pref_sigs}
        | {("cand", sk) for sk in exp_cand_norm}
    )
    pred_all = (
        {("req", sig) for sig in act_req_sigs}
        | {("pref", sig) for sig in act_pref_sigs}
        | {("cand", sk) for sk in act_cand_norm}
    )
    overall_ext_prf = _set_prf(pred_all, gt_all)

    # Evidence validator integrity
    ev_rows = actual.get("evidence_validation", [])
    verified_skills = cand_prof.get("verified_skills", [])
    sm = actual.get("skill_matching", {})
    matched_norm_cands = set(sm.get("normalized_candidate_skills", []))
    verified_norm = {normalize_skill(s) for s in verified_skills}
    ev_ok = True
    review_or_unverified: List[str] = []
    for row in ev_rows:
        st = row.get("verification_status")
        ex = row.get("evidence_exists")
        sk = normalize_skill(row.get("skill", ""))
        if st != "VERIFIED":
            review_or_unverified.append(f"{sk}:{st}")
        if st == "VERIFIED" and not ex:
            ev_ok = False
            failure_reasons.append(f"Validator integrity breach: {sk!r} VERIFIED with evidence_exists=False")
        if st != "VERIFIED" and (sk in verified_norm or sk in matched_norm_cands):
            ev_ok = False
            failure_reasons.append(f"Validator integrity breach: {sk!r} ({st}) leaked into matching")
    if verified_norm != matched_norm_cands:
        ev_ok = False
        failure_reasons.append("Validator integrity breach: verified_skills != normalized_candidate_skills")

    # Objective-only exclusion check
    objective_skills_norm = {normalize_skill(s) for s in resume_meta.get("objective_only_skills", [])}
    leaked_objective = sorted(objective_skills_norm & matched_norm_cands)
    if leaked_objective:
        ev_ok = False
        failure_reasons.append(f"Objective-only skills leaked into verified matching: {leaked_objective}")

    # Sentence association check
    inv_assoc = int(actual.get("invalid_sentence_associations", 0) or 0)
    sentence_association_match = inv_assoc == 0
    assoc_audit = cand_prof.get("model_association_audit", [])
    model_association_exact = all(item.get("llm_association_exact", True) for item in assoc_audit)

    # Classification check (positive matched sets + exact 4-bucket match)
    act_mr_sigs, _ = _req_signatures(sm.get("matched_required_skills", []))
    act_msr_sigs, _ = _req_signatures(sm.get("missing_required_skills", []))
    act_mp_sigs, _ = _req_signatures(sm.get("matched_preferred_skills", []))
    act_msp_sigs, _ = _req_signatures(sm.get("missing_preferred_skills", []))

    exp_mr_sigs, _ = _req_signatures(pair["expected_matched_required"])
    exp_msr_sigs, _ = _req_signatures(pair["expected_missing_required"])
    exp_mp_sigs, _ = _req_signatures(pair["expected_matched_preferred"])
    exp_msp_sigs, _ = _req_signatures(pair["expected_missing_preferred"])

    gt_pos_cls = {("req", s) for s in exp_mr_sigs} | {("pref", s) for s in exp_mp_sigs}
    pred_pos_cls = {("req", s) for s in act_mr_sigs} | {("pref", s) for s in act_mp_sigs}
    cls_prf = _set_prf(pred_pos_cls, gt_pos_cls)

    classification_match = (
        act_mr_sigs == exp_mr_sigs
        and act_msr_sigs == exp_msr_sigs
        and act_mp_sigs == exp_mp_sigs
        and act_msp_sigs == exp_msp_sigs
    )
    if not classification_match:
        failure_reasons.append(
            f"Classification mismatch: matched_req={sm.get('matched_required_skills')}, "
            f"missing_req={sm.get('missing_required_skills')}, "
            f"matched_pref={sm.get('matched_preferred_skills')}, "
            f"missing_pref={sm.get('missing_preferred_skills')}"
        )

    strict_passed = (
        job_title_match
        and required_extraction_match
        and preferred_extraction_match
        and candidate_extraction_match
        and ev_ok
        and sentence_association_match
        and classification_match
    )

    return {
        **base_meta,
        "passed": strict_passed,
        "job_title_match": job_title_match,
        "required_extraction_match": required_extraction_match,
        "preferred_extraction_match": preferred_extraction_match,
        "candidate_extraction_match": candidate_extraction_match,
        "evidence_validation_accurate": ev_ok,
        "sentence_association_match": sentence_association_match,
        "model_sentence_association_exact": model_association_exact,
        "classification_match": classification_match,
        "candidate_prf": cand_prf,
        "required_prf": req_prf,
        "preferred_prf": pref_prf,
        "overall_extraction_prf": overall_ext_prf,
        "classification_prf": cls_prf,
        "extraction_false_positives": req_prf["fp"] + pref_prf["fp"] + cand_prf["fp"],
        "extraction_false_negatives": req_prf["fn"] + pref_prf["fn"] + cand_prf["fn"],
        "classification_false_positives": cls_prf["fp"],
        "classification_false_negatives": cls_prf["fn"],
        "invalid_sentence_associations": inv_assoc,
        "unverified_or_review_skills": review_or_unverified,
        "taxonomy_breakdown": cand_prof.get("taxonomy_breakdown", {}),
        "provenance_breakdown": cand_prof.get("provenance_breakdown", {}),
        "failure_reasons": failure_reasons,
        "actual": actual,
    }


def _pct(num: int, den: int) -> float:
    return round((num / den) * 100.0, 2) if den > 0 else 0.0


def summarize_stage25_records(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute full Stage 2.5 macro/micro metrics & accuracies for any slice of pair records."""
    total = len(records)
    completed = [r for r in records if r["completed"]]
    comp_n = len(completed)
    passed_n = sum(1 for r in records if r["passed"])
    req_latencies = [
        rl["duration_seconds"]
        for r in records
        for rl in r.get("request_logs", [])
        if rl.get("status") == "OK"
    ]
    pair_latencies = [r["pair_duration_seconds"] for r in completed if "pair_duration_seconds" in r]

    return {
        "total_pairs": total,
        "completed_pairs": comp_n,
        "completion_rate_pct": _pct(comp_n, total),
        "strict_pass_count": passed_n,
        "strict_overall_pass_rate_pct": _pct(passed_n, total),
        "strict_completed_pass_rate_pct": _pct(passed_n, comp_n),
        "timeout_count": sum(1 for r in records if r["timed_out"]),
        "schema_error_count": sum(1 for r in records if r["schema_error"]),
        "parsing_error_count": sum(1 for r in records if r["parsing_error"]),
        "completed_accuracies": {
            "job_title_accuracy_pct": _pct(sum(1 for r in completed if r["job_title_match"]), comp_n),
            "required_skill_extraction_accuracy_pct": _pct(sum(1 for r in completed if r["required_extraction_match"]), comp_n),
            "preferred_skill_extraction_accuracy_pct": _pct(sum(1 for r in completed if r["preferred_extraction_match"]), comp_n),
            "candidate_skill_extraction_accuracy_pct": _pct(sum(1 for r in completed if r["candidate_extraction_match"]), comp_n),
            "overall_extraction_accuracy_pct": _pct(
                sum(
                    (1 if r["job_title_match"] else 0)
                    + (1 if r["required_extraction_match"] else 0)
                    + (1 if r["preferred_extraction_match"] else 0)
                    + (1 if r["candidate_extraction_match"] else 0)
                    for r in completed
                ),
                comp_n * 4,
            ),
            "evidence_validity_accuracy_pct": _pct(sum(1 for r in completed if r["evidence_validation_accurate"]), comp_n),
            "resolved_sentence_association_accuracy_pct": _pct(sum(1 for r in completed if r["sentence_association_match"]), comp_n),
            "model_sentence_association_accuracy_pct": _pct(sum(1 for r in completed if r["model_sentence_association_exact"]), comp_n),
            "classification_accuracy_pct": _pct(sum(1 for r in completed if r["classification_match"]), comp_n),
        },
        "prf_metrics": {
            "candidate_skills": _aggregate_micro_macro([r["candidate_prf"] for r in completed if r["candidate_prf"]]),
            "required_skills": _aggregate_micro_macro([r["required_prf"] for r in completed if r["required_prf"]]),
            "preferred_skills": _aggregate_micro_macro([r["preferred_prf"] for r in completed if r["preferred_prf"]]),
            "overall_extraction": _aggregate_micro_macro([r["overall_extraction_prf"] for r in completed if r["overall_extraction_prf"]]),
            "end_to_end_classification": _aggregate_micro_macro([r["classification_prf"] for r in completed if r["classification_prf"]]),
        },
        "error_totals": {
            "extraction_false_positives": sum(r["extraction_false_positives"] for r in completed),
            "extraction_false_negatives": sum(r["extraction_false_negatives"] for r in completed),
            "classification_false_positives": sum(r["classification_false_positives"] for r in completed),
            "classification_false_negatives": sum(r["classification_false_negatives"] for r in completed),
            "invalid_sentence_associations": sum(r["invalid_sentence_associations"] for r in completed),
        },
        "latency": {
            "avg_request_latency_seconds": round(statistics.mean(req_latencies), 3) if req_latencies else 0.0,
            "median_request_latency_seconds": round(statistics.median(req_latencies), 3) if req_latencies else 0.0,
            "avg_pair_latency_seconds": round(statistics.mean(pair_latencies), 3) if pair_latencies else 0.0,
            "median_pair_latency_seconds": round(statistics.median(pair_latencies), 3) if pair_latencies else 0.0,
        },
    }


def _group_breakdown(records: List[Dict[str, Any]], key: str) -> Dict[str, Any]:
    buckets: Dict[Any, List[Dict[str, Any]]] = {}
    for rec in records:
        buckets.setdefault(rec[key], []).append(rec)
    return {str(k): summarize_stage25_records(v) for k, v in sorted(buckets.items(), key=lambda kv: str(kv[0]))}


def _run_with_telemetry(
    resume_text: str,
    job_text: str,
    *,
    model: str = DEFAULT_OLLAMA_MODEL,
    transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], float]:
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
    actual = run_stage24_local_ai_job_matching_pipeline(
        resume_text,
        job_text,
        ollama_url=OLLAMA_GENERATE_URL,
        model=model,
        timeout_seconds=REQUEST_TIMEOUT_SECONDS,
        ollama_transport=_wrapped,
    )
    pair_elapsed = round(time.perf_counter() - t_pair0, 3)
    return actual, request_logs, pair_elapsed


def run_stage24_regression_suite(
    model: str = DEFAULT_OLLAMA_MODEL,
    transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run unmodified Stage 2.4 regression on the original 15 scenarios (kept strictly separate)."""
    reports: List[Dict[str, Any]] = []
    req_latencies: List[float] = []
    sc_latencies: List[float] = []

    for sc in SCENARIOS:
        print(f"[Stage 2.4 Regression | {model}] Scenario {sc.id:02d}/15: {sc.name} ...", flush=True)
        actual, req_logs, sc_elapsed = _run_with_telemetry(
            sc.resume_text, sc.job_description_text, model=model, transport=transport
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
            f"cls_ok={ev['classification_match']}, elapsed={sc_elapsed}s",
            flush=True,
        )

    avg_req = round(statistics.mean(req_latencies), 3) if req_latencies else 0.0
    med_req = round(statistics.median(req_latencies), 3) if req_latencies else 0.0
    summary = _summarize_reports(model, reports, avg_req, med_req)
    return {
        "model": model,
        "summary": summary,
        "scenario_avg_latency_seconds": round(statistics.mean(sc_latencies), 3) if sc_latencies else 0.0,
        "scenario_median_latency_seconds": round(statistics.median(sc_latencies), 3) if sc_latencies else 0.0,
        "scenarios": reports,
    }


def run_stage25_benchmark(
    annotations_path: Path = ANNOTATIONS_PATH,
    results_path: Path = RESULTS_PATH,
    model: str = DEFAULT_OLLAMA_MODEL,
    transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
    max_pairs: Optional[int] = None,
) -> Dict[str, Any]:
    """Run Stage 2.4 regression + independent 110-pair Stage 2.5 validation and save results."""
    annotations = json.loads(annotations_path.read_text(encoding="utf-8"))
    resume_map = {r["id"]: r for r in annotations["resumes"]}
    job_map = {j["id"]: j for j in annotations["jobs"]}
    pairs = annotations["pairs"][:max_pairs] if max_pairs else annotations["pairs"]

    # 1. Stage 2.4 Regression (separate!)
    regression = run_stage24_regression_suite(model=model, transport=transport)
    prior_stage24 = None
    if STAGE24_BASELINE_PATH.exists():
        prior_stage24 = json.loads(STAGE24_BASELINE_PATH.read_text(encoding="utf-8")).get("summary")

    # 2. Independent Stage 2.5 Dataset (110 pairs from real PDF/DOCX/TXT files)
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
            f"[Stage 2.5 Dataset | {model}] Pair {idx:03d}/{total_n} "
            f"({pair['pair_id']}: {pair['resume_id']}[{pair['resume_format']}/{pair['experience_level']}] "
            f"x {pair['job_id']}[{pair['job_domain']}]) ...",
            flush=True,
        )
        if parse_err:
            actual = {"pipeline_status": "ERROR_DOCUMENT_PARSE", "error": parse_err}
            req_logs: List[Dict[str, Any]] = []
            pair_elapsed = 0.0
        else:
            actual, req_logs, pair_elapsed = _run_with_telemetry(
                res_text, job_text, model=model, transport=transport
            )

        ev = evaluate_stage25_pair(pair, res_meta, job_meta, actual, parse_error=parse_err)
        ev["pair_duration_seconds"] = pair_elapsed
        ev["request_logs"] = req_logs
        pair_reports.append(ev)

        c_f1 = ev["candidate_prf"]["f1"] if ev["candidate_prf"] else 0.0
        cls_f1 = ev["classification_prf"]["f1"] if ev["classification_prf"] else 0.0
        print(
            f"  -> status={ev['pipeline_status']}, passed={ev['passed']}, "
            f"cand_F1={c_f1}, cls_F1={cls_f1}, unseen={pair['contains_unseen_skills']}, "
            f"elapsed={pair_elapsed}s",
            flush=True,
        )

    dataset_summary = summarize_stage25_records(pair_reports)
    result = {
        "benchmark_stage": "Stage 2.5 - Real-World Dataset Validation",
        "baseline_pipeline": "Stage 2.4 (unmodified)",
        "model": model,
        "dataset_counts": annotations["counts"],
        "metric_definitions": METRIC_DEFINITIONS,
        "stage24_regression_baseline_summary": prior_stage24,
        "stage24_regression": regression,
        "stage25_dataset_evaluation": {
            "overall_summary": dataset_summary,
            "by_document_format": _group_breakdown(pair_reports, "resume_format"),
            "by_experience_level": _group_breakdown(pair_reports, "experience_level"),
            "by_job_domain": _group_breakdown(pair_reports, "job_domain"),
            "by_skill_visibility": _group_breakdown(pair_reports, "contains_unseen_skills"),
            "by_resume_length": _group_breakdown(pair_reports, "length_bucket"),
            "pairs": pair_reports,
        },
    }
    results_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"Saved Stage 2.5 benchmark results to {results_path}", flush=True)
    return result


if __name__ == "__main__":
    run_stage25_benchmark()
