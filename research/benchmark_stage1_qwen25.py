"""Stage 1 Real-World Accuracy Benchmark for the Isolated Local AI Pipeline (qwen2.5:3b).

Evaluates:
- test_local_ai_pipeline.py (Ollama qwen2.5:3b structured extraction + orchestration)
- test_resume_evidence.py (Deterministic resume evidence validation)
- test_skill_matching.py (Deterministic AND/OR skill requirement validation)

Methodology:
- All 15 scenario inputs and ground-truth expected outputs are defined BEFORE execution.
- Ground truth is never altered after model execution.
- Extraction errors (LLM omissions/hallucinations/format errors) are recorded separately from validation errors.
- Preserves original inputs, raw pipeline outputs, false positives, and false negatives per scenario.
"""

from dataclasses import dataclass, asdict
import json
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

from test_local_ai_pipeline import (
    DEFAULT_OLLAMA_MODEL,
    run_local_ai_job_matching_pipeline,
)
from test_skill_matching import (
    MalformedRequirementError,
    _ast_canonical_signature,
    normalize_skill,
    parse_requirement,
)


@dataclass(frozen=True)
class BenchmarkScenario:
    id: int
    name: str
    resume_text: str
    job_description_text: str
    expected_job_title: str
    expected_required_skills: List[str]
    expected_preferred_skills: List[str]
    expected_candidate_skills: List[str]
    expected_matched_required: List[str]
    expected_missing_required: List[str]
    expected_matched_preferred: List[str]
    expected_missing_preferred: List[str]
    notes: str = ""


# ---------------------------------------------------------------------------
# Predefined Ground Truth Scenarios (Defined BEFORE running qwen2.5:3b)
# ---------------------------------------------------------------------------
SCENARIOS: List[BenchmarkScenario] = [
    BenchmarkScenario(
        id=1,
        name="Clean backend developer resume and job description",
        resume_text=(
            "Backend Software Engineer with production experience building services in Python and FastAPI. "
            "Designed PostgreSQL database schemas and packaged applications with Docker."
        ),
        job_description_text=(
            "Senior Backend Engineer\n"
            "Required Skills: Python, FastAPI, PostgreSQL.\n"
            "Preferred Skills: Docker, Redis."
        ),
        expected_job_title="Senior Backend Engineer",
        expected_required_skills=["Python", "FastAPI", "PostgreSQL"],
        expected_preferred_skills=["Docker", "Redis"],
        expected_candidate_skills=["Python", "FastAPI", "PostgreSQL", "Docker"],
        expected_matched_required=["Python", "FastAPI", "PostgreSQL"],
        expected_missing_required=[],
        expected_matched_preferred=["Docker"],
        expected_missing_preferred=["Redis"],
    ),
    BenchmarkScenario(
        id=2,
        name="Long resume with multiple employment experiences",
        resume_text=(
            "Alex Rivera — Software Engineer\n"
            "Work History:\n"
            "1) Senior Engineer, FinCore (2023-2026): Architected payment APIs in Java and Spring Boot. "
            "Tuned PostgreSQL transactions and deployed containerized microservices with Docker.\n"
            "2) Backend Developer, CloudGrid (2020-2023): Automated AWS EC2 and S3 infrastructure and "
            "built caching layers using Redis.\n"
            "3) Junior Developer, WebWorks (2018-2020): Maintained REST APIs and Linux batch scripts."
        ),
        job_description_text=(
            "Backend Software Engineer\n"
            "Must Have: Java, Spring Boot, PostgreSQL.\n"
            "Nice to Have: AWS, Redis."
        ),
        expected_job_title="Backend Software Engineer",
        expected_required_skills=["Java", "Spring Boot", "PostgreSQL"],
        expected_preferred_skills=["AWS", "Redis"],
        expected_candidate_skills=["Java", "Spring Boot", "PostgreSQL", "Docker", "AWS", "Redis", "REST APIs", "Linux"],
        expected_matched_required=["Java", "Spring Boot", "PostgreSQL"],
        expected_missing_required=[],
        expected_matched_preferred=["AWS", "Redis"],
        expected_missing_preferred=[],
    ),
    BenchmarkScenario(
        id=3,
        name="Job description containing irrelevant company information",
        resume_text=(
            "Cloud Engineer experienced in provisioning Terraform modules on AWS and managing Linux servers. "
            "Wrote automation tools in Python."
        ),
        job_description_text=(
            "About Acme Corp: Founded in 1998, Acme was named a Top Workplace for three consecutive years. "
            "We offer 401k matching, commuter stipends, catered lunches, ESG volunteer days, and hybrid offices.\n\n"
            "Role: Cloud Infrastructure Engineer\n"
            "Required Qualifications: Terraform, AWS, Linux.\n"
            "Preferred Qualifications: Kubernetes, Python.\n\n"
            "Acme Corp is an Equal Opportunity Employer committed to inclusive hiring across all regions."
        ),
        expected_job_title="Cloud Infrastructure Engineer",
        expected_required_skills=["Terraform", "AWS", "Linux"],
        expected_preferred_skills=["Kubernetes", "Python"],
        expected_candidate_skills=["Terraform", "AWS", "Linux", "Python"],
        expected_matched_required=["Terraform", "AWS", "Linux"],
        expected_missing_required=[],
        expected_matched_preferred=["Python"],
        expected_missing_preferred=["Kubernetes"],
    ),
    BenchmarkScenario(
        id=4,
        name="Required and preferred skill separation",
        resume_text=(
            "Developed REST APIs with Python, modeled relational tables in PostgreSQL, "
            "and exposed GraphQL schemas for internal clients."
        ),
        job_description_text=(
            "API Platform Developer\n"
            "Required Skills:\n- Python\n- PostgreSQL\n- REST APIs\n"
            "Preferred Skills:\n- GraphQL\n- Celery\n- AWS"
        ),
        expected_job_title="API Platform Developer",
        expected_required_skills=["Python", "PostgreSQL", "REST APIs"],
        expected_preferred_skills=["GraphQL", "Celery", "AWS"],
        expected_candidate_skills=["REST APIs", "Python", "PostgreSQL", "GraphQL"],
        expected_matched_required=["Python", "PostgreSQL", "REST APIs"],
        expected_missing_required=[],
        expected_matched_preferred=["GraphQL"],
        expected_missing_preferred=["Celery", "AWS"],
    ),
    BenchmarkScenario(
        id=5,
        name="Alternative requirements: Django OR FastAPI",
        resume_text=(
            "Built high-throughput asynchronous web services using Python, FastAPI, and SQL queries."
        ),
        job_description_text=(
            "Python Web Developer\n"
            "Required: Python, Django or FastAPI, SQL.\n"
            "Preferred: Docker or Podman."
        ),
        expected_job_title="Python Web Developer",
        expected_required_skills=["Python", "Django OR FastAPI", "SQL"],
        expected_preferred_skills=["Docker OR Podman"],
        expected_candidate_skills=["Python", "FastAPI", "SQL"],
        expected_matched_required=["Python", "Django OR FastAPI", "SQL"],
        expected_missing_required=[],
        expected_matched_preferred=[],
        expected_missing_preferred=["Docker OR Podman"],
    ),
    BenchmarkScenario(
        id=6,
        name="Combined requirements: Python AND SQL",
        resume_text=(
            "Data tooling developer skilled in Python, SQL analytics, and Docker image builds."
        ),
        job_description_text=(
            "Data Platform Engineer\n"
            "Required: Python and SQL, Docker and AWS.\n"
            "Preferred: Airflow."
        ),
        expected_job_title="Data Platform Engineer",
        expected_required_skills=["Python AND SQL", "Docker AND AWS"],
        expected_preferred_skills=["Airflow"],
        expected_candidate_skills=["Python", "SQL", "Docker"],
        expected_matched_required=["Python AND SQL"],
        expected_missing_required=["Docker AND AWS"],
        expected_matched_preferred=[],
        expected_missing_preferred=["Airflow"],
    ),
    BenchmarkScenario(
        id=7,
        name="Missing candidate skills",
        resume_text=(
            "Junior developer familiar with Python scripting and HTML page layouts."
        ),
        job_description_text=(
            "Distributed Systems Engineer\n"
            "Required: Python, Go, Kubernetes, PostgreSQL.\n"
            "Preferred: Terraform."
        ),
        expected_job_title="Distributed Systems Engineer",
        expected_required_skills=["Python", "Go", "Kubernetes", "PostgreSQL"],
        expected_preferred_skills=["Terraform"],
        expected_candidate_skills=["Python", "HTML"],
        expected_matched_required=["Python"],
        expected_missing_required=["Go", "Kubernetes", "PostgreSQL"],
        expected_matched_preferred=[],
        expected_missing_preferred=["Terraform"],
    ),
    BenchmarkScenario(
        id=8,
        name="Resume with no explicit education information",
        resume_text=(
            "Full Stack Developer\n"
            "Experience:\n"
            "- Built web applications with TypeScript and Node.js.\n"
            "- Managed PostgreSQL storage and Docker deployments."
        ),
        job_description_text=(
            "Full Stack TypeScript Engineer\n"
            "Required: TypeScript, Node.js, PostgreSQL.\n"
            "Preferred: Docker."
        ),
        expected_job_title="Full Stack TypeScript Engineer",
        expected_required_skills=["TypeScript", "Node.js", "PostgreSQL"],
        expected_preferred_skills=["Docker"],
        expected_candidate_skills=["TypeScript", "Node.js", "PostgreSQL", "Docker"],
        expected_matched_required=["TypeScript", "Node.js", "PostgreSQL"],
        expected_missing_required=[],
        expected_matched_preferred=["Docker"],
        expected_missing_preferred=[],
    ),
    BenchmarkScenario(
        id=9,
        name="Resume with no explicit experience duration",
        resume_text=(
            "Technical Profile\n"
            "- Engineered backend endpoints in Python and Django.\n"
            "- Implemented session caching in Redis on AWS infrastructure."
        ),
        job_description_text=(
            "Django Backend Engineer\n"
            "Required: Python, Django.\n"
            "Preferred: Redis, AWS."
        ),
        expected_job_title="Django Backend Engineer",
        expected_required_skills=["Python", "Django"],
        expected_preferred_skills=["Redis", "AWS"],
        expected_candidate_skills=["Python", "Django", "Redis", "AWS"],
        expected_matched_required=["Python", "Django"],
        expected_missing_required=[],
        expected_matched_preferred=["Redis", "AWS"],
        expected_missing_preferred=[],
    ),
    BenchmarkScenario(
        id=10,
        name="Contradictory experience information",
        resume_text=(
            "Summary: Principal Architect with 12 years leading enterprise Python and Kubernetes platforms.\n"
            "Employment History: May 2025 - August 2025, Software Engineering Intern building Flask prototypes in Python."
        ),
        job_description_text=(
            "Backend Platform Engineer\n"
            "Required: Python, Flask, Kubernetes.\n"
            "Preferred: AWS."
        ),
        expected_job_title="Backend Platform Engineer",
        expected_required_skills=["Python", "Flask", "Kubernetes"],
        expected_preferred_skills=["AWS"],
        expected_candidate_skills=["Python", "Kubernetes", "Flask"],
        expected_matched_required=["Python", "Flask", "Kubernetes"],
        expected_missing_required=[],
        expected_matched_preferred=[],
        expected_missing_preferred=["AWS"],
    ),
    BenchmarkScenario(
        id=11,
        name="Skills mentioned only in project descriptions",
        resume_text=(
            "Projects:\n"
            "- Telemetry Hub: Built streaming ingestion APIs using FastAPI backed by PostgreSQL.\n"
            "- Vision Lab: Containerized PyTorch inference workers with Docker."
        ),
        job_description_text=(
            "Applied ML Backend Engineer\n"
            "Required: FastAPI, PostgreSQL.\n"
            "Preferred: Docker, PyTorch."
        ),
        expected_job_title="Applied ML Backend Engineer",
        expected_required_skills=["FastAPI", "PostgreSQL"],
        expected_preferred_skills=["Docker", "PyTorch"],
        expected_candidate_skills=["FastAPI", "PostgreSQL", "PyTorch", "Docker"],
        expected_matched_required=["FastAPI", "PostgreSQL"],
        expected_missing_required=[],
        expected_matched_preferred=["Docker", "PyTorch"],
        expected_missing_preferred=[],
    ),
    BenchmarkScenario(
        id=12,
        name="Skills mentioned only in a job objective",
        resume_text=(
            "Career Objective: Aspiring systems developer seeking a role to learn Rust, Kubernetes, and Kafka.\n"
            "Experience: Developed REST APIs in Python using SQLite databases."
        ),
        job_description_text=(
            "Systems Backend Engineer\n"
            "Required: Rust, Kubernetes, Python.\n"
            "Preferred: Kafka, SQLite."
        ),
        expected_job_title="Systems Backend Engineer",
        expected_required_skills=["Rust", "Kubernetes", "Python"],
        expected_preferred_skills=["Kafka", "SQLite"],
        expected_candidate_skills=["REST APIs", "Python", "SQLite"],  # Rust/Kubernetes/Kafka are ONLY future goals!
        expected_matched_required=["Python"],
        expected_missing_required=["Rust", "Kubernetes"],
        expected_matched_preferred=["SQLite"],
        expected_missing_preferred=["Kafka"],
        notes="Aspirational skills in Career Objective must not be counted as verified candidate skills.",
    ),
    BenchmarkScenario(
        id=13,
        name="Similar skill names such as Java and JavaScript",
        resume_text=(
            "Developed enterprise backend services in Java with Spring and maintained PostgreSQL schemas."
        ),
        job_description_text=(
            "Full Stack Software Engineer\n"
            "Required: Java, JavaScript, PostgreSQL, SQL.\n"
            "Preferred: C++, C#."
        ),
        expected_job_title="Full Stack Software Engineer",
        expected_required_skills=["Java", "JavaScript", "PostgreSQL", "SQL"],
        expected_preferred_skills=["C++", "C#"],
        expected_candidate_skills=["Java", "Spring", "PostgreSQL"],
        expected_matched_required=["Java", "PostgreSQL"],
        expected_missing_required=["JavaScript", "SQL"],
        expected_matched_preferred=[],
        expected_missing_preferred=["C++", "C#"],
    ),
    BenchmarkScenario(
        id=14,
        name="Long job description with repeated skill mentions",
        resume_text=(
            "Senior Python engineer experienced with PostgreSQL, AWS, and Docker."
        ),
        job_description_text=(
            "Lead Backend Engineer\n"
            "Overview: We rely heavily on Python and AWS to power our core services. Python is used across all APIs.\n"
            "Responsibilities:\n"
            "- Write clean Python code and optimize PostgreSQL queries.\n"
            "- Package Python services in Docker and deploy Docker workloads onto AWS.\n"
            "- Maintain PostgreSQL migrations and AWS infrastructure.\n"
            "Required Skills: Python, PostgreSQL, AWS, Docker.\n"
            "Preferred Skills: Terraform."
        ),
        expected_job_title="Lead Backend Engineer",
        expected_required_skills=["Python", "PostgreSQL", "AWS", "Docker"],
        expected_preferred_skills=["Terraform"],
        expected_candidate_skills=["Python", "PostgreSQL", "AWS", "Docker"],
        expected_matched_required=["Python", "PostgreSQL", "AWS", "Docker"],
        expected_missing_required=[],
        expected_matched_preferred=[],
        expected_missing_preferred=["Terraform"],
    ),
    BenchmarkScenario(
        id=15,
        name="Resume and job description with no meaningful matching skills",
        resume_text=(
            "Registered Nurse skilled in Patient Care, EHR charting, HIPAA compliance, and Emergency Triage."
        ),
        job_description_text=(
            "Senior Frontend Engineer\n"
            "Required: React, TypeScript, GraphQL.\n"
            "Preferred: Next.js."
        ),
        expected_job_title="Senior Frontend Engineer",
        expected_required_skills=["React", "TypeScript", "GraphQL"],
        expected_preferred_skills=["Next.js"],
        expected_candidate_skills=["Patient Care", "EHR", "HIPAA", "Emergency Triage"],
        expected_matched_required=[],
        expected_missing_required=["React", "TypeScript", "GraphQL"],
        expected_matched_preferred=[],
        expected_missing_preferred=["Next.js"],
    ),
]


def _req_signatures(reqs: List[str]) -> Tuple[Set[Tuple], List[str]]:
    sigs: Set[Tuple] = set()
    bad: List[str] = []
    for req in reqs:
        try:
            sigs.add(_ast_canonical_signature(parse_requirement(req)))
        except MalformedRequirementError:
            bad.append(req)
    return sigs, bad


def _norm_title(title: str) -> str:
    return " ".join(title.strip().lower().split())


def _evaluate_scenario(sc: BenchmarkScenario, actual: Dict[str, Any]) -> Dict[str, Any]:
    """Deterministically score actual model/pipeline output against predefined ground truth."""
    status = actual.get("pipeline_status", "")
    extraction_errors: List[str] = []
    validation_errors: List[str] = []

    if status != "SUCCESS":
        if status.startswith("ERROR_INVALID_LLM") or status.startswith("ERROR_INVALID_REQUIREMENT"):
            extraction_errors.append(f"Pipeline failed during extraction/schema/syntax step ({status}): {actual.get('error')}")
        else:
            validation_errors.append(f"Pipeline infrastructure/validation failure ({status}): {actual.get('error')}")
        exp_fp = 0
        exp_fn = (
            len(sc.expected_required_skills)
            + len(sc.expected_preferred_skills)
            + len(sc.expected_candidate_skills)
        )
        return {
            "id": sc.id,
            "name": sc.name,
            "passed": False,
            "pipeline_status": status,
            "job_title_match": False,
            "required_extraction_match": False,
            "preferred_extraction_match": False,
            "candidate_extraction_match": False,
            "evidence_validation_accurate": False,
            "classification_match": False,
            "false_positives": exp_fp,
            "false_negatives": exp_fn,
            "extraction_errors": extraction_errors,
            "validation_errors": validation_errors,
            "input": {"resume_text": sc.resume_text, "job_description_text": sc.job_description_text},
            "expected": asdict(sc),
            "actual": actual,
        }

    # 1. Job title check
    actual_title = actual.get("job_title", "")
    job_title_match = _norm_title(actual_title) == _norm_title(sc.expected_job_title)
    if not job_title_match:
        extraction_errors.append(f"Job title mismatch: expected {sc.expected_job_title!r}, got {actual_title!r}")

    # 2. Required & preferred requirement extraction (AST signature comparison so e.g. FastAPI OR Django == Django OR FastAPI)
    ext_req = actual.get("extracted_job_requirements", {})
    act_req_list = ext_req.get("required_skills", [])
    act_pref_list = ext_req.get("preferred_skills", [])

    exp_req_sigs, _ = _req_signatures(sc.expected_required_skills)
    act_req_sigs, bad_req = _req_signatures(act_req_list)
    exp_pref_sigs, _ = _req_signatures(sc.expected_preferred_skills)
    act_pref_sigs, bad_pref = _req_signatures(act_pref_list)

    req_fp = len(act_req_sigs - exp_req_sigs)
    req_fn = len(exp_req_sigs - act_req_sigs)
    required_extraction_match = (act_req_sigs == exp_req_sigs) and not bad_req
    if not required_extraction_match:
        extraction_errors.append(
            f"Required skills mismatch: expected {sc.expected_required_skills}, got {act_req_list}"
        )

    pref_fp = len(act_pref_sigs - exp_pref_sigs)
    pref_fn = len(exp_pref_sigs - act_pref_sigs)
    preferred_extraction_match = (act_pref_sigs == exp_pref_sigs) and not bad_pref
    if not preferred_extraction_match:
        extraction_errors.append(
            f"Preferred skills mismatch: expected {sc.expected_preferred_skills}, got {act_pref_list}"
        )

    # 3. Candidate skill extraction (normalized skill set)
    cand_prof = actual.get("candidate_profile", {})
    act_cand_raw = cand_prof.get("extracted_skills", [])
    exp_cand_norm = {normalize_skill(s) for s in sc.expected_candidate_skills}
    act_cand_norm = {normalize_skill(s) for s in act_cand_raw}
    cand_fp_set = act_cand_norm - exp_cand_norm
    cand_fn_set = exp_cand_norm - act_cand_norm
    candidate_extraction_match = (act_cand_norm == exp_cand_norm)
    if cand_fp_set:
        extraction_errors.append(f"Candidate extraction false positives: {sorted(cand_fp_set)}")
    if cand_fn_set:
        extraction_errors.append(f"Candidate extraction false negatives: {sorted(cand_fn_set)}")

    # 4. Evidence validation accuracy:
    # Check deterministic validator behavior: any VERIFIED item MUST have evidence_exists=True and be verified in resume;
    # any UNVERIFIED / INVALID_EVIDENCE skill MUST NOT appear in verified_skills or skill_matching normalized_candidate_skills.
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
            validation_errors.append(f"Evidence validator marked {sk!r} VERIFIED with evidence_exists=False.")
        if st != "VERIFIED" and sk in verified_norm:
            ev_ok = False
            validation_errors.append(f"Unverified skill {sk!r} leaked into verified_skills.")
        if st != "VERIFIED" and sk in matched_norm_cands:
            ev_ok = False
            validation_errors.append(f"Unverified skill {sk!r} leaked into matching engine.")
    if verified_norm != matched_norm_cands:
        ev_ok = False
        validation_errors.append("verified_skills does not match normalized_candidate_skills passed to matching engine.")

    # Also track if LLM produced fabricated/invalid evidence for a truly present skill
    unverified_or_invalid = cand_prof.get("unverified_skills", []) + cand_prof.get("invalid_evidence_skills", [])
    if unverified_or_invalid:
        extraction_errors.append(
            f"LLM produced unverified/invalid evidence for extracted skill(s): {unverified_or_invalid}"
        )

    # 5. End-to-end skill classification accuracy against predefined ground truth
    act_mr_sigs, _ = _req_signatures(sm.get("matched_required_skills", []))
    act_msr_sigs, _ = _req_signatures(sm.get("missing_required_skills", []))
    act_mp_sigs, _ = _req_signatures(sm.get("matched_preferred_skills", []))
    act_msp_sigs, _ = _req_signatures(sm.get("missing_preferred_skills", []))

    exp_mr_sigs, _ = _req_signatures(sc.expected_matched_required)
    exp_msr_sigs, _ = _req_signatures(sc.expected_missing_required)
    exp_mp_sigs, _ = _req_signatures(sc.expected_matched_preferred)
    exp_msp_sigs, _ = _req_signatures(sc.expected_missing_preferred)

    classification_match = (
        act_mr_sigs == exp_mr_sigs
        and act_msr_sigs == exp_msr_sigs
        and act_mp_sigs == exp_mp_sigs
        and act_msp_sigs == exp_msp_sigs
    )
    if not classification_match:
        validation_errors.append(
            "Classification mismatch vs expected ground truth: "
            f"actual={{matched_req:{sm.get('matched_required_skills')}, missing_req:{sm.get('missing_required_skills')}, "
            f"matched_pref:{sm.get('matched_preferred_skills')}, missing_pref:{sm.get('missing_preferred_skills')}}}"
        )

    # Disallow any compatibility score key
    if any("compatibility" in str(k).lower() and "percent" in str(k).lower() for k in actual.keys()):
        validation_errors.append("Unexpected compatibility percentage in pipeline output.")

    total_fp = req_fp + pref_fp + len(cand_fp_set)
    total_fn = req_fn + pref_fn + len(cand_fn_set)
    scenario_passed = (
        job_title_match
        and required_extraction_match
        and preferred_extraction_match
        and candidate_extraction_match
        and ev_ok
        and classification_match
    )

    return {
        "id": sc.id,
        "name": sc.name,
        "passed": scenario_passed,
        "pipeline_status": status,
        "job_title_match": job_title_match,
        "required_extraction_match": required_extraction_match,
        "preferred_extraction_match": preferred_extraction_match,
        "candidate_extraction_match": candidate_extraction_match,
        "evidence_validation_accurate": ev_ok,
        "classification_match": classification_match,
        "false_positives": total_fp,
        "false_negatives": total_fn,
        "extraction_errors": extraction_errors,
        "validation_errors": validation_errors,
        "input": {"resume_text": sc.resume_text, "job_description_text": sc.job_description_text},
        "expected": asdict(sc),
        "actual": actual,
    }


def run_benchmark(output_path: Path = Path("benchmark_stage1_results.json")) -> Dict[str, Any]:
    scenario_reports: List[Dict[str, Any]] = []
    for sc in SCENARIOS:
        print(f"Running Scenario {sc.id:02d}/15: {sc.name} ...", flush=True)
        actual = run_local_ai_job_matching_pipeline(
            sc.resume_text,
            sc.job_description_text,
            model=DEFAULT_OLLAMA_MODEL,
            timeout_seconds=60.0,
        )
        evaluated = _evaluate_scenario(sc, actual)
        scenario_reports.append(evaluated)
        print(
            f"  -> status={evaluated['pipeline_status']}, passed={evaluated['passed']}, "
            f"FP={evaluated['false_positives']}, FN={evaluated['false_negatives']}",
            flush=True,
        )

    total = len(scenario_reports)
    passed = sum(1 for r in scenario_reports if r["passed"])
    failed = total - passed
    total_fp = sum(r["false_positives"] for r in scenario_reports)
    total_fn = sum(r["false_negatives"] for r in scenario_reports)

    # Component accuracies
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

    summary = {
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
    }
    report = {"summary": summary, "scenarios": scenario_reports}
    output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("\n=== BENCHMARK SUMMARY ===")
    print(json.dumps(summary, indent=2))
    return report


if __name__ == "__main__":
    run_benchmark()
