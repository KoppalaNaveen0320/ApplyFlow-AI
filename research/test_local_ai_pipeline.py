"""Isolated End-to-End Local AI Job Matching Pipeline Prototype.

Connects:
1. Local Ollama (http://localhost:11434/api/generate, model qwen2.5:3b) for structured extraction
2. Deterministic Resume Evidence Validation Engine (test_resume_evidence.py)
3. Deterministic AND/OR Skill Requirement Validation Engine (test_skill_matching.py)

Guarantees:
- Never modifies production backend, frontend, database, or compatibility scoring.
- Never falls back to Groq or fabricated data.
- Never passes unverified or fabricated LLM skills into the AND/OR matching engine.
- Never calculates a compatibility percentage.
"""

from collections.abc import Callable
import json
import re
import socket
from typing import Any, Dict, List, Optional, Set, Tuple
import urllib.error
import urllib.request

from test_resume_evidence import (
    STATUS_INVALID_EVIDENCE,
    STATUS_VERIFIED,
    EvidenceValidationError,
    _evidence_supports_skill,
    validate_resume_evidence,
)
from test_skill_matching import (
    AndNode,
    ExprNode,
    MalformedRequirementError,
    OrNode,
    SkillNode,
    normalize_skill,
    parse_requirement,
    validate_skill_matching,
)


OLLAMA_GENERATE_URL = "http://localhost:11434/api/generate"
DEFAULT_OLLAMA_MODEL = "qwen2.5:3b"
DEFAULT_TIMEOUT_SECONDS = 30.0


class PipelineError(Exception):
    """Base error carrying deterministic pipeline_status for controlled failure reporting."""

    def __init__(self, status: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _empty_result(status: str, error: Optional[str] = None) -> Dict[str, Any]:
    return {
        "job_title": "",
        "extracted_job_requirements": {},
        "candidate_profile": {},
        "evidence_validation": [],
        "skill_matching": {},
        "pipeline_status": status,
        "error": error,
    }


def _default_ollama_transport(
    url: str,
    payload: Dict[str, Any],
    timeout_seconds: float,
) -> Dict[str, Any]:
    """Send a JSON POST request to the local Ollama /api/generate endpoint."""
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace").strip()
        except Exception:
            detail = str(exc)
        raise PipelineError(
            "ERROR_OLLAMA_HTTP",
            f"Ollama returned HTTP {exc.code}: {detail or exc.reason}",
        ) from exc
    except urllib.error.URLError as exc:
        reason = exc.reason
        if isinstance(reason, (TimeoutError, socket.timeout)):
            raise PipelineError(
                "ERROR_OLLAMA_TIMEOUT",
                f"Ollama request timed out after {timeout_seconds}s.",
            ) from exc
        raise PipelineError(
            "ERROR_OLLAMA_UNAVAILABLE",
            f"Unable to reach local Ollama at {url}: {reason}",
        ) from exc
    except (TimeoutError, socket.timeout) as exc:
        raise PipelineError(
            "ERROR_OLLAMA_TIMEOUT",
            f"Ollama request timed out after {timeout_seconds}s.",
        ) from exc

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PipelineError(
            "ERROR_OLLAMA_INVALID_RESPONSE",
            f"Ollama returned non-JSON HTTP response: {exc}",
        ) from exc

    if not isinstance(parsed, dict):
        raise PipelineError(
            "ERROR_OLLAMA_INVALID_RESPONSE",
            f"Expected JSON object from Ollama API, got {type(parsed).__name__}.",
        )
    if "error" in parsed and parsed["error"]:
        raise PipelineError(
            "ERROR_OLLAMA_API_ERROR",
            f"Ollama reported an error: {parsed['error']}",
        )
    return parsed


def _invoke_ollama_json(
    prompt: str,
    *,
    model: str,
    ollama_url: str,
    timeout_seconds: float,
    transport: Callable[[str, Dict[str, Any], float], Dict[str, Any]],
) -> Dict[str, Any]:
    """Call Ollama /api/generate and strictly decode the model's JSON response string."""
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0},
    }
    outer = transport(ollama_url, payload, timeout_seconds)
    if not isinstance(outer, dict) or "response" not in outer or not isinstance(outer["response"], str):
        raise PipelineError(
            "ERROR_OLLAMA_INVALID_RESPONSE",
            "Ollama response payload is missing a string 'response' field.",
        )

    raw_text = outer["response"].strip()
    if not raw_text:
        raise PipelineError("ERROR_INVALID_LLM_JSON", "LLM returned an empty JSON response.")

    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise PipelineError(
            "ERROR_INVALID_LLM_JSON",
            f"LLM output was not valid JSON: {exc}",
        ) from exc

    if not isinstance(data, dict):
        raise PipelineError(
            "ERROR_INVALID_LLM_SCHEMA",
            f"Expected JSON object from LLM, got {type(data).__name__}.",
        )
    return data


def _build_job_extraction_prompt(job_description_text: str) -> str:
    return (
        "Extract structured job requirements strictly from the provided job description.\n"
        "Return ONLY a JSON object matching this exact schema:\n"
        "{\n"
        '  "job_title": "<string>",\n'
        '  "required_skills": ["<requirement>"],\n'
        '  "preferred_skills": ["<requirement>"]\n'
        "}\n"
        "Rules:\n"
        "- Only include technical/domain skills explicitly present in the job description.\n"
        "- Format alternatives with uppercase OR (e.g. \"Django OR FastAPI\") and combinations with uppercase AND (e.g. \"AWS AND Docker\").\n"
        "- Use parentheses only when needed for grouping (e.g. \"Python AND (Django OR FastAPI)\").\n"
        "- Do not use XOR, NOT, &, &&, |, ||, or !. Keep multi-word skill names intact (e.g. \"Research and Development\").\n"
        "- Return [] for empty skill lists. Never invent requirements.\n\n"
        f"Job Description:\n{job_description_text.strip()}"
    )


def _build_resume_extraction_prompt(resume_text: str) -> str:
    return (
        "Extract candidate skills and exact verbatim supporting evidence quotes strictly from the provided resume.\n"
        "Return ONLY a JSON object matching this exact schema:\n"
        "{\n"
        '  "skills": ["<skill>"],\n'
        '  "evidence": {\n'
        '    "<skill>": "<exact verbatim quote copied directly from the resume text>"\n'
        "  }\n"
        "}\n"
        "Rules:\n"
        "- Only include skills explicitly mentioned in the resume text.\n"
        "- Every evidence value must be copied verbatim from the resume text without paraphrasing or inventing skills.\n"
        "- If no skills appear, return {\"skills\": [], \"evidence\": {}}.\n\n"
        f"Resume Text:\n{resume_text.strip()}"
    )


def _validate_job_schema(data: Dict[str, Any]) -> Tuple[str, List[str], List[str]]:
    required_keys = {"job_title", "required_skills", "preferred_skills"}
    missing = sorted(k for k in required_keys if k not in data)
    if missing:
        raise PipelineError(
            "ERROR_INVALID_LLM_SCHEMA",
            f"Job extraction JSON missing required field(s): {', '.join(missing)}.",
        )

    job_title = data["job_title"]
    if not isinstance(job_title, str):
        raise PipelineError("ERROR_INVALID_LLM_SCHEMA", "Job extraction field 'job_title' must be a string.")

    parsed_lists: Dict[str, List[str]] = {}
    for field_name in ("required_skills", "preferred_skills"):
        raw_val = data[field_name]
        if not isinstance(raw_val, list):
            raise PipelineError(
                "ERROR_INVALID_LLM_SCHEMA",
                f"Job extraction field '{field_name}' must be a list of strings.",
            )
        cleaned: List[str] = []
        for idx, item in enumerate(raw_val):
            if not isinstance(item, str) or not item.strip():
                raise PipelineError(
                    "ERROR_INVALID_LLM_SCHEMA",
                    f"Job extraction '{field_name}[{idx}]' must be a non-empty string.",
                )
            cleaned.append(item.strip())
        parsed_lists[field_name] = cleaned

    return job_title.strip(), parsed_lists["required_skills"], parsed_lists["preferred_skills"]


def _validate_candidate_schema(data: Dict[str, Any]) -> Tuple[List[str], Dict[str, Any]]:
    required_keys = {"skills", "evidence"}
    missing = sorted(k for k in required_keys if k not in data)
    if missing:
        raise PipelineError(
            "ERROR_INVALID_LLM_SCHEMA",
            f"Candidate extraction JSON missing required field(s): {', '.join(missing)}.",
        )

    raw_skills = data["skills"]
    raw_evidence = data["evidence"]
    if not isinstance(raw_skills, list):
        raise PipelineError("ERROR_INVALID_LLM_SCHEMA", "Candidate extraction field 'skills' must be a list.")
    if not isinstance(raw_evidence, dict):
        raise PipelineError("ERROR_INVALID_LLM_SCHEMA", "Candidate extraction field 'evidence' must be a dict.")

    skills: List[str] = []
    for idx, item in enumerate(raw_skills):
        if not isinstance(item, str) or not item.strip():
            raise PipelineError(
                "ERROR_INVALID_LLM_SCHEMA",
                f"Candidate extraction 'skills[{idx}]' must be a non-empty string.",
            )
        skills.append(item.strip())

    for k, v in raw_evidence.items():
        if not isinstance(k, str) or not k.strip():
            raise PipelineError("ERROR_INVALID_LLM_SCHEMA", "Candidate 'evidence' keys must be non-empty strings.")
        if isinstance(v, str):
            continue
        if isinstance(v, list) and all(isinstance(snip, str) for snip in v):
            continue
        raise PipelineError(
            "ERROR_INVALID_LLM_SCHEMA",
            f"Candidate 'evidence[{k!r}]' must be a string or list of strings.",
        )

    return skills, raw_evidence


def run_local_ai_job_matching_pipeline(
    resume_text: str,
    job_description_text: str,
    *,
    ollama_url: str = OLLAMA_GENERATE_URL,
    model: str = DEFAULT_OLLAMA_MODEL,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ollama_transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run the isolated local AI extraction, evidence verification, and AND/OR matching pipeline."""
    if not isinstance(resume_text, str) or not resume_text.strip():
        return _empty_result("ERROR_EMPTY_INPUT", "resume_text must be a non-empty string.")
    if not isinstance(job_description_text, str) or not job_description_text.strip():
        return _empty_result("ERROR_EMPTY_INPUT", "job_description_text must be a non-empty string.")
    if not isinstance(model, str) or not model.strip():
        return _empty_result("ERROR_INVALID_CONFIG", "model must be a non-empty string.")
    if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return _empty_result("ERROR_INVALID_CONFIG", "timeout_seconds must be greater than zero.")

    transport = ollama_transport or _default_ollama_transport

    try:
        job_raw = _invoke_ollama_json(
            _build_job_extraction_prompt(job_description_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        job_title, required_skills, preferred_skills = _validate_job_schema(job_raw)

        cand_raw = _invoke_ollama_json(
            _build_resume_extraction_prompt(resume_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        extracted_skills, evidence_map = _validate_candidate_schema(cand_raw)

        evidence_res = validate_resume_evidence(resume_text, extracted_skills, evidence_map)
        verified_candidate_skills: List[str] = evidence_res["verified_skills"]

        # Only VERIFIED skills are allowed into the deterministic AND/OR skill validation engine
        matching_res = validate_skill_matching(
            required_skills=required_skills,
            preferred_skills=preferred_skills,
            candidate_skills=verified_candidate_skills,
        )
    except PipelineError as exc:
        return _empty_result(exc.status, exc.message)
    except EvidenceValidationError as exc:
        return _empty_result("ERROR_EVIDENCE_VALIDATION", str(exc))
    except MalformedRequirementError as exc:
        return _empty_result("ERROR_INVALID_REQUIREMENT", str(exc))

    return {
        "job_title": job_title,
        "extracted_job_requirements": {
            "required_skills": required_skills,
            "preferred_skills": preferred_skills,
        },
        "candidate_profile": {
            "extracted_skills": extracted_skills,
            "evidence_map": evidence_map,
            "verified_skills": evidence_res["verified_skills"],
            "unverified_skills": evidence_res["unverified_skills"],
            "invalid_evidence_skills": evidence_res["invalid_evidence_skills"],
        },
        "evidence_validation": evidence_res["results"],
        "skill_matching": matching_res,
        "pipeline_status": "SUCCESS",
        "error": None,
    }



# ---------------------------------------------------------------------------
# Stage 2: Deterministic Sentence-Indexed Evidence Grounding & Structured Extraction
# ---------------------------------------------------------------------------

EVIDENCE_PROVENANCE_TYPES = {
    "work_experience",
    "internship",
    "project",
    "academic_project",
    "technical_skills",
    "summary",
    "certification",
    "explicit_mention",
}


def _classify_section_heading(line: str) -> Optional[str]:
    stripped = line.strip().rstrip(":").strip().lower()
    heading_map = {
        "career objective": "objective",
        "objective": "objective",
        "summary": "summary",
        "professional summary": "summary",
        "technical profile": "summary",
        "profile": "summary",
        "technical skills": "technical_skills",
        "skills": "technical_skills",
        "core skills": "technical_skills",
        "work history": "work_experience",
        "work experience": "work_experience",
        "employment history": "work_experience",
        "experience": "work_experience",
        "professional experience": "work_experience",
        "internships": "internship",
        "internship": "internship",
        "projects": "project",
        "project": "project",
        "academic projects": "academic_project",
        "certifications": "certification",
        "certification": "certification",
        "education": "education",
    }
    return heading_map.get(stripped)


def _infer_sentence_category(sentence: str, active_section: str) -> str:
    low = sentence.strip().lower()
    if re.match(r"^(?:career\s+)?objective\s*:", low) or re.search(
        r"\b(?:seeking\s+(?:a\s+)?role\s+to\s+learn|aspiring\b.*\bto\s+learn|looking\s+to\s+learn)\b",
        low,
    ):
        return "objective"
    if re.match(r"^academic\s+projects?\s*:", low):
        return "academic_project"
    if re.match(r"^projects?\s*:", low):
        return "project"
    if re.match(r"^(?:certifications?|licenses?)\s*:", low):
        return "certification"
    if re.match(r"^(?:technical\s+)?skills?\s*:", low):
        return "technical_skills"
    if re.match(r"^(?:summary|professional\s+summary|technical\s+profile)\s*:", low):
        return "summary"
    if re.match(r"^(?:work\s+history|work\s+experience|employment\s+history|experience)\s*:", low):
        if re.search(r"\bintern(?:ship)?\b", low):
            return "internship"
        return "work_experience"
    if active_section == "work_experience" and re.search(r"\bintern(?:ship)?\b", low):
        return "internship"
    return active_section


def split_resume_into_sentences(resume_text: str) -> List[Dict[str, Any]]:
    """Deterministically split original resume text into exact indexed sentences S0..Sn."""
    if not isinstance(resume_text, str):
        raise EvidenceValidationError(f"resume_text must be a string, got {type(resume_text).__name__}.")

    sentences: List[Dict[str, Any]] = []
    active_section = "explicit_mention"
    counter = 0

    for raw_line in resume_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        heading_cat = _classify_section_heading(line)
        if heading_cat is not None:
            active_section = heading_cat

        # Split at punctuation followed by whitespace and sentence/clause start (never breaking .NET / Node.js)
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\-•*])", line)
        for part in parts:
            exact = part.strip()
            if not exact:
                continue
            category = _infer_sentence_category(exact, active_section)
            sentences.append(
                {
                    "id": f"S{counter}",
                    "text": exact,
                    "source_category": category,
                }
            )
            counter += 1

    return sentences


def _build_grounded_job_extraction_prompt(job_description_text: str) -> str:
    return (
        "Extract structured job information strictly from the provided Job Description.\n"
        "Return ONLY a JSON object with this exact schema:\n"
        "{\n"
        '  "job_title": "<string>",\n'
        '  "required_skills": ["<skill or logical expression>"],\n'
        '  "preferred_skills": ["<skill or logical expression>"],\n'
        '  "experience_requirements": ["<string>"],\n'
        '  "education_requirements": ["<string>"],\n'
        '  "responsibilities": ["<string>"]\n'
        "}\n"
        "Strict Rules:\n"
        "- Extract ONLY skills explicitly written in the Job Description. Never invent skills or copy placeholder labels.\n"
        "- Put required/must-have skills in required_skills and preferred/nice-to-have skills in preferred_skills.\n"
        "- Put years/experience expectations in experience_requirements, degrees in education_requirements, and duties in responsibilities.\n"
        "- Preserve logical relationships EXACTLY:\n"
        "  * If options are joined by 'or' (e.g. X or Y), output ONE item 'X OR Y' using uppercase OR (never split alternatives into two items).\n"
        "  * If required terms form a paired 'and' clause (e.g. Required: A and B, C and D), output EACH pair as ONE item 'A AND B', 'C AND D' using uppercase AND (never flatten into separate items).\n"
        "  * Use parentheses (...) when grouping mixed operators such as 'A AND (B OR C)'.\n"
        "  * Keep multi-word skill names intact (such as two-word frameworks or 'X and Y' phrase names if it is one discipline name).\n"
        "  * Never use XOR, NOT, &, &&, |, ||, or !.\n"
        "- Return [] for any empty list.\n\n"
        f"Job Description:\n{job_description_text.strip()}"
    )


def _build_grounded_resume_extraction_prompt(sentences: List[Dict[str, Any]]) -> str:
    numbered_block = "\n".join(f"{item['id']}: {item['text']}" for item in sentences)
    return (
        "Extract candidate skills grounded strictly to the numbered resume sentence IDs below.\n"
        "Return ONLY a JSON object matching this exact schema:\n"
        "{\n"
        '  "skills": [\n'
        "    {\n"
        '      "skill": "<concise canonical skill name>",\n'
        '      "evidence_sentence_ids": ["S0"],\n'
        '      "evidence_type": "work_experience | project | academic_project | internship | technical_skills | summary | certification"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Strict Rules:\n"
        "- Scan ALL numbered sentences: Summary, Technical Skills, Work Experience, Employment History, Internships, Projects, Academic Projects, and Certifications.\n"
        "- IMPORTANT: Include skills mentioned inside Projects, Academic Projects, Work History, and Technical Profile sentences even if there is no separate Skills header.\n"
        "- IGNORE aspirational goals in Career Objective / Objective sentences (e.g. seeking to learn a technology not supported by actual work or projects).\n"
        "- For evidence_sentence_ids, return ONLY exact IDs (e.g. S0, S1) from the numbered list where that exact skill is written.\n"
        "- Do NOT paraphrase or rewrite sentence text; output sentence IDs only.\n"
        "- If multiple skills appear in one sentence, list each skill separately citing that same sentence ID.\n"
        "- Extract concise standard skill/technology names verbatim or canonicalized without extra fluff words (e.g. prefer core technology or domain acronym rather than wrapping words like 'scripting' or 'page layouts').\n"
        "- Do NOT infer professional work experience from project sentences; label project sentences as 'project' or 'academic_project'.\n"
        "- Return {\"skills\": []} ONLY if zero skills exist anywhere in non-objective sentences.\n\n"
        f"Numbered Resume Sentences:\n{numbered_block}"
    )


def _collect_ast_skill_atoms(node: ExprNode) -> List[SkillNode]:
    atoms: List[SkillNode] = []
    stack: List[ExprNode] = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, SkillNode):
            atoms.append(cur)
        elif isinstance(cur, (AndNode, OrNode)):
            stack.append(cur.right)
            stack.append(cur.left)
    return atoms


def _validate_grounded_job_schema(data: Dict[str, Any], job_description_text: str) -> Dict[str, Any]:
    required_keys = {"job_title", "required_skills", "preferred_skills"}
    missing = sorted(k for k in required_keys if k not in data)
    if missing:
        raise PipelineError(
            "ERROR_INVALID_LLM_SCHEMA",
            f"Job extraction JSON missing required field(s): {', '.join(missing)}.",
        )

    job_title = data["job_title"]
    if not isinstance(job_title, str):
        raise PipelineError("ERROR_INVALID_LLM_SCHEMA", "Job extraction field 'job_title' must be a string.")

    list_fields = (
        "required_skills",
        "preferred_skills",
        "experience_requirements",
        "education_requirements",
        "responsibilities",
    )
    validated_lists: Dict[str, List[str]] = {}
    for fname in list_fields:
        raw_val = data.get(fname, [])
        if raw_val is None:
            raw_val = []
        if not isinstance(raw_val, list):
            raise PipelineError("ERROR_INVALID_LLM_SCHEMA", f"Job extraction field '{fname}' must be a list.")
        cleaned: List[str] = []
        for idx, item in enumerate(raw_val):
            if not isinstance(item, str) or not item.strip():
                raise PipelineError(
                    "ERROR_INVALID_LLM_SCHEMA",
                    f"Job extraction '{fname}[{idx}]' must be a non-empty string.",
                )
            cleaned.append(item.strip())
        validated_lists[fname] = cleaned

    # Filter out hallucinated / prompt-contaminated skill requirements whose leaf terms do not appear in the JD
    filtered_ungrounded: List[str] = []
    grounded_skills: Dict[str, List[str]] = {}
    for fname in ("required_skills", "preferred_skills"):
        kept: List[str] = []
        for req_expr in validated_lists[fname]:
            ast = parse_requirement(req_expr)
            atoms = _collect_ast_skill_atoms(ast)
            if all(_evidence_supports_skill(job_description_text, atom.raw) for atom in atoms):
                kept.append(req_expr)
            else:
                filtered_ungrounded.append(req_expr)
        grounded_skills[fname] = kept

    return {
        "job_title": job_title.strip(),
        "required_skills": grounded_skills["required_skills"],
        "preferred_skills": grounded_skills["preferred_skills"],
        "experience_requirements": validated_lists["experience_requirements"],
        "education_requirements": validated_lists["education_requirements"],
        "responsibilities": validated_lists["responsibilities"],
        "filtered_ungrounded_requirements": filtered_ungrounded,
    }


def _validate_grounded_candidate_schema(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    if "skills" not in data:
        raise PipelineError(
            "ERROR_INVALID_LLM_SCHEMA",
            "Candidate extraction JSON missing required field 'skills'.",
        )
    raw_skills = data["skills"]
    if not isinstance(raw_skills, list):
        raise PipelineError("ERROR_INVALID_LLM_SCHEMA", "Candidate extraction field 'skills' must be a list.")

    parsed: List[Dict[str, Any]] = []
    for idx, item in enumerate(raw_skills):
        if not isinstance(item, dict):
            raise PipelineError(
                "ERROR_INVALID_LLM_SCHEMA",
                f"Candidate extraction 'skills[{idx}]' must be a JSON object.",
            )
        skill = item.get("skill")
        ev_ids = item.get("evidence_sentence_ids")
        ev_type = item.get("evidence_type", "explicit_mention")
        if not isinstance(skill, str) or not skill.strip():
            raise PipelineError(
                "ERROR_INVALID_LLM_SCHEMA",
                f"Candidate extraction 'skills[{idx}].skill' must be a non-empty string.",
            )
        if not isinstance(ev_ids, list) or not all(isinstance(sid, str) for sid in ev_ids):
            raise PipelineError(
                "ERROR_INVALID_LLM_SCHEMA",
                f"Candidate extraction 'skills[{idx}].evidence_sentence_ids' must be a list of strings.",
            )
        if not isinstance(ev_type, str):
            ev_type = "explicit_mention"
        parsed.append(
            {
                "skill": re.sub(r"\s+", " ", skill.strip()),
                "evidence_sentence_ids": [sid.strip() for sid in ev_ids if sid.strip()],
                "evidence_type": ev_type.strip().lower() or "explicit_mention",
            }
        )
    return parsed


def _empty_grounded_result(status: str, error: Optional[str] = None) -> Dict[str, Any]:
    return {
        "job_title": "",
        "extracted_job_requirements": {},
        "candidate_profile": {},
        "resume_sentences": [],
        "evidence_validation": [],
        "skill_matching": {},
        "invalid_sentence_references": [],
        "invalid_sentence_reference_count": 0,
        "pipeline_status": status,
        "error": error,
    }


def run_grounded_local_ai_job_matching_pipeline(
    resume_text: str,
    job_description_text: str,
    *,
    ollama_url: str = OLLAMA_GENERATE_URL,
    model: str = DEFAULT_OLLAMA_MODEL,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ollama_transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stage 2 grounded pipeline: sentence-ID resolution + verbatim resume verification + AND/OR matching."""
    if not isinstance(resume_text, str) or not resume_text.strip():
        return _empty_grounded_result("ERROR_EMPTY_INPUT", "resume_text must be a non-empty string.")
    if not isinstance(job_description_text, str) or not job_description_text.strip():
        return _empty_grounded_result("ERROR_EMPTY_INPUT", "job_description_text must be a non-empty string.")
    if not isinstance(model, str) or not model.strip():
        return _empty_grounded_result("ERROR_INVALID_CONFIG", "model must be a non-empty string.")
    if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return _empty_grounded_result("ERROR_INVALID_CONFIG", "timeout_seconds must be greater than zero.")

    transport = ollama_transport or _default_ollama_transport

    try:
        sentences = split_resume_into_sentences(resume_text)
        sentences_by_id: Dict[str, Dict[str, Any]] = {s["id"]: s for s in sentences}

        job_raw = _invoke_ollama_json(
            _build_grounded_job_extraction_prompt(job_description_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        job_info = _validate_grounded_job_schema(job_raw, job_description_text)

        cand_raw = _invoke_ollama_json(
            _build_grounded_resume_extraction_prompt(sentences),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        cand_items = _validate_grounded_candidate_schema(cand_raw)

        # Resolve sentence IDs strictly against original resume sentences (no LLM quotes permitted)
        dedup_items: Dict[str, Dict[str, Any]] = {}
        for entry in cand_items:
            canon = normalize_skill(entry["skill"])
            if canon not in dedup_items:
                dedup_items[canon] = {
                    "skill": entry["skill"],
                    "evidence_sentence_ids": list(dict.fromkeys(entry["evidence_sentence_ids"])),
                    "llm_evidence_type": entry["evidence_type"],
                }
            else:
                merged = dedup_items[canon]["evidence_sentence_ids"] + entry["evidence_sentence_ids"]
                dedup_items[canon]["evidence_sentence_ids"] = list(dict.fromkeys(merged))

        invalid_sentence_refs: List[Dict[str, str]] = []
        skills_for_validator: List[str] = []
        resolved_evidence_map: Dict[str, List[str]] = {}
        rejected_before_validator: List[Dict[str, Any]] = []
        resolved_ids_by_norm: Dict[str, List[str]] = {}

        for canon, entry in dedup_items.items():
            skill = entry["skill"]
            cited_ids = entry["evidence_sentence_ids"]
            if not cited_ids:
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": [],
                        "evidence_snippet": [],
                        "evidence_exists": False,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": "No evidence_sentence_ids cited for extracted skill.",
                        "snippet_checks": [],
                    }
                )
                continue

            bad_ids = [sid for sid in cited_ids if sid not in sentences_by_id]
            if bad_ids:
                for sid in bad_ids:
                    invalid_sentence_refs.append({"skill": skill, "invalid_sentence_id": sid})
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": [],
                        "evidence_exists": False,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": f"Invalid sentence ID(s) referenced: {', '.join(bad_ids)}.",
                        "snippet_checks": [],
                    }
                )
                continue

            # Reject skills grounded exclusively in aspirational career-objective sentences
            non_objective_ids = [
                sid for sid in cited_ids if sentences_by_id[sid]["source_category"] != "objective"
            ]
            if not non_objective_ids:
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": [sentences_by_id[sid]["text"] for sid in cited_ids],
                        "evidence_exists": True,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": "Cited sentence is an aspirational career objective rather than demonstrated skill evidence.",
                        "snippet_checks": [],
                    }
                )
                continue

            resolved_texts = [sentences_by_id[sid]["text"] for sid in non_objective_ids]
            resolved_ids_by_norm[canon] = non_objective_ids
            skills_for_validator.append(skill)
            resolved_evidence_map[skill] = resolved_texts

        evidence_res = validate_resume_evidence(resume_text, skills_for_validator, resolved_evidence_map)
        verified_skills: List[str] = evidence_res["verified_skills"]

        # Combine evidence validation results cleanly while tagging sentence IDs and structural provenance
        evidence_validation: List[Dict[str, Any]] = []
        provenance_buckets: Dict[str, List[str]] = {
            "work_experience": [],
            "internship": [],
            "project": [],
            "academic_project": [],
            "certification": [],
            "technical_skills": [],
            "summary": [],
            "explicit_mention": [],
        }
        verified_by_skill_provenance: Dict[str, List[str]] = {}

        for row in evidence_res["results"]:
            sk = row["skill"]
            canon = normalize_skill(sk)
            sids = resolved_ids_by_norm.get(canon, [])
            cats = list(dict.fromkeys(sentences_by_id[sid]["source_category"] for sid in sids))
            enriched = dict(row)
            enriched["evidence_sentence_ids"] = sids
            enriched["source_categories"] = cats
            evidence_validation.append(enriched)
            if row["verification_status"] == STATUS_VERIFIED:
                verified_by_skill_provenance[sk] = cats
                for cat in cats:
                    if cat in provenance_buckets and sk not in provenance_buckets[cat]:
                        provenance_buckets[cat].append(sk)

        for rej in rejected_before_validator:
            evidence_validation.append(rej)

        unverified_skills = list(evidence_res["unverified_skills"])
        invalid_evidence_skills = list(evidence_res["invalid_evidence_skills"]) + [
            r["skill"] for r in rejected_before_validator
        ]

        matching_res = validate_skill_matching(
            required_skills=job_info["required_skills"],
            preferred_skills=job_info["preferred_skills"],
            candidate_skills=verified_skills,
        )
    except PipelineError as exc:
        return _empty_grounded_result(exc.status, exc.message)
    except EvidenceValidationError as exc:
        return _empty_grounded_result("ERROR_EVIDENCE_VALIDATION", str(exc))
    except MalformedRequirementError as exc:
        return _empty_grounded_result("ERROR_INVALID_REQUIREMENT", str(exc))

    return {
        "job_title": job_info["job_title"],
        "extracted_job_requirements": {
            "required_skills": job_info["required_skills"],
            "preferred_skills": job_info["preferred_skills"],
            "experience_requirements": job_info["experience_requirements"],
            "education_requirements": job_info["education_requirements"],
            "responsibilities": job_info["responsibilities"],
            "filtered_ungrounded_requirements": job_info["filtered_ungrounded_requirements"],
        },
        "candidate_profile": {
            "extracted_skills": [item["skill"] for item in dedup_items.values()],
            "resolved_evidence_map": resolved_evidence_map,
            "verified_skills": verified_skills,
            "unverified_skills": unverified_skills,
            "invalid_evidence_skills": invalid_evidence_skills,
            "provenance_breakdown": provenance_buckets,
            "verified_skill_provenance": verified_by_skill_provenance,
        },
        "resume_sentences": sentences,
        "evidence_validation": evidence_validation,
        "skill_matching": matching_res,
        "invalid_sentence_references": invalid_sentence_refs,
        "invalid_sentence_reference_count": len(invalid_sentence_refs),
        "pipeline_status": "SUCCESS",
        "error": None,
    }



# ---------------------------------------------------------------------------
# Stage 2.1: Atomic Canonical Skill Vocabulary & Association Hardening
# ---------------------------------------------------------------------------

STATUS_REVIEW_REQUIRED = "REVIEW_REQUIRED"

CONTROLLED_CANONICAL_SKILLS: Tuple[str, ...] = (
    "Python",
    "FastAPI",
    "Django",
    "Flask",
    "SQL",
    "PostgreSQL",
    "SQLite",
    "MySQL",
    "Redis",
    "Docker",
    "Podman",
    "Kubernetes",
    "Terraform",
    "AWS",
    "Azure",
    "GCP",
    "Linux",
    "Java",
    "Spring",
    "Spring Boot",
    "JavaScript",
    "TypeScript",
    "Node.js",
    "React",
    "Next.js",
    "GraphQL",
    "Celery",
    "Airflow",
    "PyTorch",
    "Kafka",
    "Rust",
    "Go",
    "HTML",
    "CSS",
    "C",
    "C++",
    "C#",
    ".NET",
    "ASP.NET",
    "Objective-C",
    "F#",
    "REST APIs",
    "CI/CD",
    "Git",
    "EC2",
    "S3",
    "R&D",
    "Research and Development",
    "Patient Care",
    "EHR",
    "HIPAA",
    "Emergency Triage",
)

_CONTROLLED_CANONICAL_BY_NORM: Dict[str, str] = {
    normalize_skill(skill): skill for skill in CONTROLLED_CANONICAL_SKILLS
}


def _classify_skill_atomicity(skill: str) -> Tuple[str, Optional[str], str]:
    """Classify an extracted candidate skill against the controlled canonical vocabulary.

    Returns (classification, canonical_match_or_none, reason):
    - ("ATOMIC", canonical_name, ...) when exact canonical or centralized exact alias matches.
    - ("DESCRIPTIVE_PHRASE", None, ...) when phrase wraps/combines canonical token(s) with descriptive words.
    - ("UNKNOWN_PHRASE", None, ...) when skill is outside the controlled vocabulary.
    """
    norm = normalize_skill(skill)
    if norm in _CONTROLLED_CANONICAL_BY_NORM:
        return "ATOMIC", _CONTROLLED_CANONICAL_BY_NORM[norm], "Exact match in controlled canonical skill vocabulary."

    # Check if this non-atomic phrase contains controlled canonical skill tokens wrapped in descriptive text
    # Sort longer canonicals first so compound matches are clearly detected
    contained = [
        canon
        for canon in sorted(CONTROLLED_CANONICAL_SKILLS, key=len, reverse=True)
        if _evidence_supports_skill(skill, canon)
    ]
    if contained:
        return (
            "DESCRIPTIVE_PHRASE",
            None,
            (
                f"Descriptive phrase {skill!r} wraps canonical skill(s) {contained} with extra wording; "
                "flagged for review instead of stripping words automatically."
            ),
        )

    return (
        "UNKNOWN_PHRASE",
        None,
        f"Skill phrase {skill!r} is outside the controlled canonical skill vocabulary; flagged for manual review.",
    )


def _detect_ambiguous_requirement(req_expr: str) -> Optional[str]:
    """Detect ambiguous connectors/lists inside a single requirement string."""
    stripped = req_expr.strip()
    if normalize_skill(stripped) in _CONTROLLED_CANONICAL_BY_NORM:
        return None
    if "/" in stripped:
        return f"Ambiguous '/' separator in requirement {stripped!r}; clarify whether OR or AND is intended."
    if "," in stripped or ";" in stripped:
        return f"Multiple comma/semicolon-separated skills inside single item {stripped!r}; split into independent requirements."
    if "+" in stripped and "c++" not in stripped.lower():
        return f"Ambiguous '+' connector in requirement {stripped!r}; clarify boolean relationship."
    return None


def _build_stage21_job_extraction_prompt(job_description_text: str) -> str:
    return (
        "Extract structured job requirements strictly from the provided Job Description.\n"
        "Return ONLY a JSON object matching this exact schema:\n"
        "{\n"
        '  "job_title": "<string>",\n'
        '  "required_skills": [],\n'
        '  "preferred_skills": [],\n'
        '  "experience_requirements": [],\n'
        '  "education_requirements": [],\n'
        '  "responsibilities": []\n'
        "}\n"
        "Strict Format Rules:\n"
        "- ALL 5 array fields (required_skills, preferred_skills, experience_requirements, education_requirements, responsibilities) MUST ALWAYS be JSON arrays [...]. Output [] if none exist — NEVER output a string or null.\n"
        "- Extract ONLY skills explicitly present in the Job Description. Never invent or add skills from examples or general knowledge.\n"
        "- Preserve original capitalization from the Job Description (do NOT turn mixed-case skills into ALL CAPS).\n"
        "- Put degrees in education_requirements, years/experience in experience_requirements, and duties in responsibilities (never inside skill lists).\n"
        "Logical Grouping Rules:\n"
        "- Independent comma-separated or bulleted lists (e.g. 'Item1, Item2, Item3') MUST remain SEPARATE array entries ['Item1', 'Item2', 'Item3']. NEVER merge comma-separated skills with AND!\n"
        "- Use 'Item1 AND Item2' ONLY when the text explicitly pairs two items using the word 'and' (e.g. 'Item1 and Item2').\n"
        "- Use 'Item1 OR Item2' ONLY when the text offers an alternative using 'or' (e.g. 'Item1 or Item2').\n"
        "- Keep single multi-word skill names intact (for example 'Research and Development' or 'Spring Boot').\n"
        "- Never use XOR, NOT, &, &&, |, ||, !, or '/'.\n\n"
        f"Job Description:\n{job_description_text.strip()}"
    )


def _build_stage21_resume_extraction_prompt(sentences: List[Dict[str, Any]]) -> str:
    numbered_block = "\n".join(f"{item['id']}: {item['text']}" for item in sentences)
    vocab_csv = ", ".join(CONTROLLED_CANONICAL_SKILLS)
    return (
        "Extract ONLY atomic canonical skill names from the numbered resume sentences below.\n"
        "Controlled Canonical Skill Vocabulary:\n"
        f"[{vocab_csv}]\n\n"
        "Return ONLY a JSON object matching this exact schema:\n"
        "{\n"
        '  "skills": [\n'
        "    {\n"
        '      "skill": "<exact atomic skill name>",\n'
        '      "evidence_sentence_ids": ["<exact S# line ID>"],\n'
        '      "evidence_type": "work_experience | project | academic_project | internship | technical_skills | summary | certification"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Strict Rules:\n"
        "- Extract ONLY atomic canonical skill names (choose the exact spelling from the Controlled Vocabulary whenever present in a sentence).\n"
        "- NEVER add descriptive words around a skill (e.g., do NOT output 'Python scripting', 'HTML page layouts', 'Java development', 'Spring framework', 'PostgreSQL database', 'PostgreSQL relational database modeling', 'REST APIs development with Python', 'SQL analytics', 'Docker image builds', 'EHR charting', or 'HIPAA compliance'; extract 'Python', 'HTML', 'Java', 'Spring', 'PostgreSQL', 'REST APIs', 'SQL', 'Docker', 'EHR', 'HIPAA' instead).\n"
        "- Check EVERY numbered sentence (S0, S1, S2, S3...) carefully, including Summary, Technical Profile, Work Experience, Employment History, Projects, Academic Projects, Internships, and Certifications.\n"
        "- IGNORE aspirational goals in Career Objective sentences (e.g., seeking to learn technologies).\n"
        "- For each skill, cite ONLY the exact S# ID(s) whose sentence text literally contains that skill word. Verify every S# line ID individually — do NOT cite S2 if the skill appears on S3!\n"
        "- Never invent a skill not explicitly written in the resume sentences.\n"
        "- If zero non-objective skills exist in the resume, return {\"skills\": []}.\n\n"
        f"Numbered Resume Sentences:\n{numbered_block}"
    )


def _validate_stage21_job_schema(data: Dict[str, Any], job_description_text: str) -> Dict[str, Any]:
    required_keys = {"job_title", "required_skills", "preferred_skills"}
    missing = sorted(k for k in required_keys if k not in data)
    if missing:
        raise PipelineError(
            "ERROR_INVALID_LLM_SCHEMA",
            f"Job extraction JSON missing required field(s): {', '.join(missing)}.",
        )

    job_title = data["job_title"]
    if not isinstance(job_title, str):
        raise PipelineError("ERROR_INVALID_LLM_SCHEMA", "Job extraction field 'job_title' must be a string.")

    list_fields = (
        "required_skills",
        "preferred_skills",
        "experience_requirements",
        "education_requirements",
        "responsibilities",
    )
    validated_lists: Dict[str, List[str]] = {}
    for fname in list_fields:
        if fname not in data:
            validated_lists[fname] = []
            continue
        raw_val = data[fname]
        # Strict validation: NEVER coerce a string or null into a list
        if not isinstance(raw_val, list):
            raise PipelineError(
                "ERROR_INVALID_LLM_SCHEMA",
                f"Job extraction field '{fname}' must be a list, got {type(raw_val).__name__}.",
            )
        cleaned: List[str] = []
        for idx, item in enumerate(raw_val):
            if not isinstance(item, str) or not item.strip():
                raise PipelineError(
                    "ERROR_INVALID_LLM_SCHEMA",
                    f"Job extraction '{fname}[{idx}]' must be a non-empty string.",
                )
            cleaned.append(item.strip())
        validated_lists[fname] = cleaned

    filtered_ungrounded: List[str] = []
    requirements_needing_review: List[Dict[str, str]] = []
    grounded_skills: Dict[str, List[str]] = {}

    for fname in ("required_skills", "preferred_skills"):
        kept: List[str] = []
        for req_expr in validated_lists[fname]:
            ambiguity = _detect_ambiguous_requirement(req_expr)
            if ambiguity is not None:
                requirements_needing_review.append(
                    {"category": fname, "requirement": req_expr, "reason": ambiguity}
                )
                continue
            ast = parse_requirement(req_expr)
            atoms = _collect_ast_skill_atoms(ast)
            if all(_evidence_supports_skill(job_description_text, atom.raw) for atom in atoms):
                kept.append(req_expr)
            else:
                filtered_ungrounded.append(req_expr)
        grounded_skills[fname] = kept

    return {
        "job_title": job_title.strip(),
        "required_skills": grounded_skills["required_skills"],
        "preferred_skills": grounded_skills["preferred_skills"],
        "experience_requirements": validated_lists["experience_requirements"],
        "education_requirements": validated_lists["education_requirements"],
        "responsibilities": validated_lists["responsibilities"],
        "filtered_ungrounded_requirements": filtered_ungrounded,
        "requirements_needing_review": requirements_needing_review,
    }


def _empty_stage21_result(status: str, error: Optional[str] = None) -> Dict[str, Any]:
    return {
        "job_title": "",
        "extracted_job_requirements": {},
        "candidate_profile": {},
        "resume_sentences": [],
        "evidence_validation": [],
        "skill_matching": {},
        "invalid_sentence_references": [],
        "invalid_sentence_reference_count": 0,
        "wrong_sentence_association_count": 0,
        "invalid_sentence_associations": 0,
        "schema_error": status == "ERROR_INVALID_LLM_SCHEMA",
        "pipeline_status": status,
        "error": error,
    }


def run_stage21_local_ai_job_matching_pipeline(
    resume_text: str,
    job_description_text: str,
    *,
    ollama_url: str = OLLAMA_GENERATE_URL,
    model: str = DEFAULT_OLLAMA_MODEL,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    ollama_transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stage 2.1 hardened pipeline: controlled atomic skills + strict schema + sentence-ID evidence gating."""
    if not isinstance(resume_text, str) or not resume_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "resume_text must be a non-empty string.")
    if not isinstance(job_description_text, str) or not job_description_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "job_description_text must be a non-empty string.")
    if not isinstance(model, str) or not model.strip():
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "model must be a non-empty string.")
    if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "timeout_seconds must be greater than zero.")

    transport = ollama_transport or _default_ollama_transport

    try:
        sentences = split_resume_into_sentences(resume_text)
        sentences_by_id: Dict[str, Dict[str, Any]] = {s["id"]: s for s in sentences}

        job_raw = _invoke_ollama_json(
            _build_stage21_job_extraction_prompt(job_description_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        job_info = _validate_stage21_job_schema(job_raw, job_description_text)

        cand_raw = _invoke_ollama_json(
            _build_stage21_resume_extraction_prompt(sentences),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        cand_items = _validate_grounded_candidate_schema(cand_raw)

        dedup_items: Dict[str, Dict[str, Any]] = {}
        for entry in cand_items:
            canon = normalize_skill(entry["skill"])
            if canon not in dedup_items:
                dedup_items[canon] = {
                    "skill": entry["skill"],
                    "evidence_sentence_ids": list(dict.fromkeys(entry["evidence_sentence_ids"])),
                    "llm_evidence_type": entry["evidence_type"],
                }
            else:
                merged = dedup_items[canon]["evidence_sentence_ids"] + entry["evidence_sentence_ids"]
                dedup_items[canon]["evidence_sentence_ids"] = list(dict.fromkeys(merged))

        invalid_sentence_refs: List[Dict[str, str]] = []
        skills_for_validator: List[str] = []
        resolved_evidence_map: Dict[str, List[str]] = {}
        rejected_before_validator: List[Dict[str, Any]] = []
        skills_needing_review: List[Dict[str, Any]] = []
        resolved_ids_by_norm: Dict[str, List[str]] = {}

        for canon, entry in dedup_items.items():
            skill = entry["skill"]
            cited_ids = entry["evidence_sentence_ids"]

            # Enforce controlled canonical atomic skill check BEFORE accepting into validator/matcher
            atom_cls, _canon_match, atom_reason = _classify_skill_atomicity(skill)

            # Check sentence IDs first so invalid sentence IDs are always tracked accurately
            bad_ids = [sid for sid in cited_ids if sid not in sentences_by_id]
            if bad_ids:
                for sid in bad_ids:
                    invalid_sentence_refs.append({"skill": skill, "invalid_sentence_id": sid})

            if atom_cls != "ATOMIC":
                valid_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                review_entry = {
                    "skill": skill,
                    "review_category": atom_cls.lower(),
                    "evidence_sentence_ids": cited_ids,
                    "evidence_snippet": valid_texts,
                    "evidence_exists": bool(valid_texts) and not bad_ids,
                    "verification_status": STATUS_REVIEW_REQUIRED,
                    "verification_reason": atom_reason,
                    "snippet_checks": [],
                }
                skills_needing_review.append(review_entry)
                rejected_before_validator.append(review_entry)
                continue

            if not cited_ids:
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": [],
                        "evidence_snippet": [],
                        "evidence_exists": False,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": "No evidence_sentence_ids cited for extracted skill.",
                        "snippet_checks": [],
                    }
                )
                continue

            if bad_ids:
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": [],
                        "evidence_exists": False,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": f"Invalid sentence ID(s) referenced: {', '.join(bad_ids)}.",
                        "snippet_checks": [],
                    }
                )
                continue

            non_objective_ids = [
                sid for sid in cited_ids if sentences_by_id[sid]["source_category"] != "objective"
            ]
            if not non_objective_ids:
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": [sentences_by_id[sid]["text"] for sid in cited_ids],
                        "evidence_exists": True,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": "Cited sentence is an aspirational career objective rather than demonstrated skill evidence.",
                        "snippet_checks": [],
                    }
                )
                continue

            resolved_texts = [sentences_by_id[sid]["text"] for sid in non_objective_ids]
            resolved_ids_by_norm[canon] = non_objective_ids
            skills_for_validator.append(skill)
            resolved_evidence_map[skill] = resolved_texts

        evidence_res = validate_resume_evidence(resume_text, skills_for_validator, resolved_evidence_map)
        verified_skills: List[str] = evidence_res["verified_skills"]

        evidence_validation: List[Dict[str, Any]] = []
        provenance_buckets: Dict[str, List[str]] = {
            "work_experience": [],
            "internship": [],
            "project": [],
            "academic_project": [],
            "certification": [],
            "technical_skills": [],
            "summary": [],
            "explicit_mention": [],
        }
        verified_by_skill_provenance: Dict[str, List[str]] = {}
        wrong_assoc_count = 0

        for row in evidence_res["results"]:
            sk = row["skill"]
            canon = normalize_skill(sk)
            sids = resolved_ids_by_norm.get(canon, [])
            cats = list(dict.fromkeys(sentences_by_id[sid]["source_category"] for sid in sids))
            enriched = dict(row)
            enriched["evidence_sentence_ids"] = sids
            enriched["source_categories"] = cats
            evidence_validation.append(enriched)
            if row["verification_status"] == STATUS_VERIFIED:
                verified_by_skill_provenance[sk] = cats
                for cat in cats:
                    if cat in provenance_buckets and sk not in provenance_buckets[cat]:
                        provenance_buckets[cat].append(sk)
            elif row["verification_status"] == STATUS_INVALID_EVIDENCE and row["evidence_exists"]:
                wrong_assoc_count += 1

        for rej in rejected_before_validator:
            evidence_validation.append(rej)

        unverified_skills = list(evidence_res["unverified_skills"])
        invalid_evidence_skills = list(evidence_res["invalid_evidence_skills"]) + [
            r["skill"]
            for r in rejected_before_validator
            if r["verification_status"] == STATUS_INVALID_EVIDENCE
        ]
        review_skill_names = [r["skill"] for r in skills_needing_review]

        matching_res = validate_skill_matching(
            required_skills=job_info["required_skills"],
            preferred_skills=job_info["preferred_skills"],
            candidate_skills=verified_skills,
        )
    except PipelineError as exc:
        return _empty_stage21_result(exc.status, exc.message)
    except EvidenceValidationError as exc:
        return _empty_stage21_result("ERROR_EVIDENCE_VALIDATION", str(exc))
    except MalformedRequirementError as exc:
        return _empty_stage21_result("ERROR_INVALID_REQUIREMENT", str(exc))

    return {
        "job_title": job_info["job_title"],
        "extracted_job_requirements": {
            "required_skills": job_info["required_skills"],
            "preferred_skills": job_info["preferred_skills"],
            "experience_requirements": job_info["experience_requirements"],
            "education_requirements": job_info["education_requirements"],
            "responsibilities": job_info["responsibilities"],
            "filtered_ungrounded_requirements": job_info["filtered_ungrounded_requirements"],
            "requirements_needing_review": job_info["requirements_needing_review"],
        },
        "candidate_profile": {
            "extracted_skills": [item["skill"] for item in dedup_items.values()],
            "resolved_evidence_map": resolved_evidence_map,
            "verified_skills": verified_skills,
            "unverified_skills": unverified_skills,
            "invalid_evidence_skills": invalid_evidence_skills,
            "skills_needing_review": skills_needing_review,
            "review_skill_names": review_skill_names,
            "provenance_breakdown": provenance_buckets,
            "verified_skill_provenance": verified_by_skill_provenance,
        },
        "resume_sentences": sentences,
        "evidence_validation": evidence_validation,
        "skill_matching": matching_res,
        "invalid_sentence_references": invalid_sentence_refs,
        "invalid_sentence_reference_count": len(invalid_sentence_refs),
        "wrong_sentence_association_count": wrong_assoc_count,
        "invalid_sentence_associations": len(invalid_sentence_refs) + wrong_assoc_count,
        "schema_error": False,
        "pipeline_status": "SUCCESS",
        "error": None,
    }



# ---------------------------------------------------------------------------
# Stage 2.4: Deterministic Evidence Association Resolver & Taxonomy Policy
# ---------------------------------------------------------------------------

from test_resume_evidence import STATUS_UNVERIFIED  # noqa: E402
from test_skill_matching import SKILL_ALIASES  # noqa: E402

SKILL_TAXONOMY_POLICY: Dict[str, str] = {
    "exact_canonical": (
        "Standalone canonical skill defined in CONTROLLED_CANONICAL_SKILLS; "
        "verified only for text mention with valid token-boundary sentence evidence (proficiency_verified=false)."
    ),
    "recognized_alias": (
        "Centralized exact alias in SKILL_ALIASES mapping unambiguously to a canonical skill "
        "(e.g. Postgres -> PostgreSQL, REST API -> REST APIs)."
    ),
    "subskill_or_service": (
        "Literal sub-service or sub-component belonging to a broader parent platform "
        "(e.g. EC2 -> AWS, S3 -> AWS). Validated for literal text presence without rejecting as "
        "hallucination or inferring broader parent proficiency."
    ),
    "unknown_or_ambiguous": (
        "Non-canonical descriptive phrase or out-of-vocabulary term; flagged REVIEW_REQUIRED "
        "without word-stripping or automatic acceptance."
    ),
}

# Explicit normalized subskill -> parent technology registry
SUBSKILL_PARENT_MAP: Dict[str, str] = {
    "ec2": "AWS",
    "s3": "AWS",
}


def _classify_skill_taxonomy(skill: str) -> Dict[str, Any]:
    """Classify an extracted skill strictly under the documented Skill Taxonomy Policy."""
    raw_lower = re.sub(r"\s+", " ", skill.strip().lower())
    canon_norm = normalize_skill(skill)

    if raw_lower in SKILL_ALIASES and canon_norm in _CONTROLLED_CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "recognized_alias",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": f"Recognized exact alias mapping {skill!r} -> {_CONTROLLED_CANONICAL_BY_NORM[canon_norm]!r}.",
        }

    if canon_norm in SUBSKILL_PARENT_MAP:
        return {
            "skill": skill,
            "taxonomy_class": "subskill_or_service",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM.get(canon_norm, skill),
            "parent_technology": SUBSKILL_PARENT_MAP[canon_norm],
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": (
                f"Literal subskill/service {skill!r} associated with broader platform "
                f"{SUBSKILL_PARENT_MAP[canon_norm]!r} (confirms literal mention only)."
            ),
        }

    if canon_norm in _CONTROLLED_CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "exact_canonical",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": "Exact match in controlled canonical skill vocabulary.",
        }

    atom_cls, _unused, atom_reason = _classify_skill_atomicity(skill)
    return {
        "skill": skill,
        "taxonomy_class": "unknown_or_ambiguous",
        "canonical_skill": None,
        "parent_technology": None,
        "accepted_for_evidence_resolution": False,
        "review_category": atom_cls.lower(),
        "reason": atom_reason,
    }


def _index_sentence_canonical_matches(
    sentences: List[Dict[str, Any]],
) -> Dict[str, Dict[str, List[str]]]:
    """Deterministically index all exact unmasked canonical + alias matches per sentence ID.

    Matches longest canonical surface forms first with interval masking so shorter sub-tokens
    inside distinct multi-word canonicals (e.g. 'Spring' inside 'Spring Boot') are not matched.
    Separate indices are returned for non-objective sentences vs objective sentences.
    """
    non_objective_ids_by_norm: Dict[str, List[str]] = {}
    objective_ids_by_norm: Dict[str, List[str]] = {}

    # Build surface form table ordered longest-first to mask multi-word terms accurately
    surface_entries: List[Tuple[str, str]] = []
    for canon in CONTROLLED_CANONICAL_SKILLS:
        surface_entries.append((canon.lower(), normalize_skill(canon)))
    for alias_low, target_norm in SKILL_ALIASES.items():
        if target_norm in _CONTROLLED_CANONICAL_BY_NORM:
            surface_entries.append((alias_low, target_norm))
    surface_entries.sort(key=lambda pair: len(pair[0]), reverse=True)

    for sent in sentences:
        sid = sent["id"]
        is_obj = sent["source_category"] == "objective"
        norm_sent = re.sub(r"\s+", " ", sent["text"].strip().lower())
        if not norm_sent:
            continue

        covered_spans: List[Tuple[int, int]] = []
        matched_here: Set[str] = set()
        for surface, canon_norm in surface_entries:
            escaped = re.sub(r"\\ ", r"\\s+", re.escape(surface))
            pattern = (
                r"(?:^|(?<=[\s(\[{\"\',;:]))"
                + escaped
                + r"(?=$|[\s,;:!?)\]}\"\']|\.(?![a-z0-9]))"
            )
            for match in re.finditer(pattern, norm_sent):
                span = (match.start(), match.end())
                overlaps = any(not (span[1] <= a or span[0] >= b) for a, b in covered_spans)
                if overlaps:
                    continue
                covered_spans.append(span)
                if canon_norm not in matched_here:
                    matched_here.add(canon_norm)
                    target_index = objective_ids_by_norm if is_obj else non_objective_ids_by_norm
                    target_index.setdefault(canon_norm, []).append(sid)

    return {
        "non_objective": non_objective_ids_by_norm,
        "objective": objective_ids_by_norm,
    }


def run_stage24_local_ai_job_matching_pipeline(
    resume_text: str,
    job_description_text: str,
    *,
    ollama_url: str = OLLAMA_GENERATE_URL,
    model: str = DEFAULT_OLLAMA_MODEL,
    timeout_seconds: float = 120.0,
    ollama_transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stage 2.4 pipeline: deterministic sentence association resolver + explicit taxonomy & provenance."""
    if not isinstance(resume_text, str) or not resume_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "resume_text must be a non-empty string.")
    if not isinstance(job_description_text, str) or not job_description_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "job_description_text must be a non-empty string.")
    if not isinstance(model, str) or not model.strip():
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "model must be a non-empty string.")
    if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "timeout_seconds must be greater than zero.")

    transport = ollama_transport or _default_ollama_transport

    try:
        sentences = split_resume_into_sentences(resume_text)
        sentences_by_id: Dict[str, Dict[str, Any]] = {s["id"]: s for s in sentences}
        canonical_index = _index_sentence_canonical_matches(sentences)
        non_obj_index = canonical_index["non_objective"]
        obj_index = canonical_index["objective"]

        job_raw = _invoke_ollama_json(
            _build_stage21_job_extraction_prompt(job_description_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        job_info = _validate_stage21_job_schema(job_raw, job_description_text)

        reconciled_req, reconciled_pref, jd_reconciliations = _reconcile_jd_logical_expressions(
            job_description_text,
            job_info["required_skills"],
            job_info["preferred_skills"],
        )

        cand_raw = _invoke_ollama_json(
            _build_stage23_resume_extraction_prompt(sentences),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        cand_items = _validate_grounded_candidate_schema(cand_raw)

        dedup_items: Dict[str, Dict[str, Any]] = {}
        for entry in cand_items:
            canon = normalize_skill(entry["skill"])
            if canon not in dedup_items:
                dedup_items[canon] = {
                    "skill": entry["skill"],
                    "evidence_sentence_ids": list(dict.fromkeys(entry["evidence_sentence_ids"])),
                    "llm_evidence_type": entry["evidence_type"],
                    "extraction_source": "llm_extracted",
                }
            else:
                merged = dedup_items[canon]["evidence_sentence_ids"] + entry["evidence_sentence_ids"]
                dedup_items[canon]["evidence_sentence_ids"] = list(dict.fromkeys(merged))

        # Recover explicit non-objective verbatim canonicals omitted completely by LLM
        recovered_skills = _recover_explicit_canonical_skills(sentences, set(dedup_items.keys()))
        recovered_names: List[str] = []
        for rec in recovered_skills:
            c_norm = normalize_skill(rec["skill"])
            dedup_items[c_norm] = {
                "skill": rec["skill"],
                "evidence_sentence_ids": [rec["sentence_id"]],
                "llm_evidence_type": rec["source_category"],
                "extraction_source": "deterministic_recovery",
            }
            recovered_names.append(rec["skill"])

        invalid_sentence_refs: List[Dict[str, str]] = []
        model_association_audit: List[Dict[str, Any]] = []
        llm_wrong_association_count = 0

        skills_for_validator: List[str] = []
        resolved_evidence_map: Dict[str, List[str]] = {}
        rejected_entries: List[Dict[str, Any]] = []
        skills_needing_review: List[Dict[str, Any]] = []
        resolved_ids_by_norm: Dict[str, List[str]] = {}
        taxonomy_by_norm: Dict[str, Dict[str, Any]] = {}
        extraction_source_by_norm: Dict[str, str] = {}
        aspirational_objective_skills: List[str] = []

        for canon, entry in dedup_items.items():
            skill = entry["skill"]
            cited_ids = entry["evidence_sentence_ids"]
            ext_src = entry["extraction_source"]
            extraction_source_by_norm[canon] = ext_src

            tax = _classify_skill_taxonomy(skill)
            taxonomy_by_norm[canon] = tax

            # Independently audit LLM-supplied sentence IDs (never blindly trusted)
            invalid_ids = [sid for sid in cited_ids if sid not in sentences_by_id]
            for bad_id in invalid_ids:
                invalid_sentence_refs.append({"skill": skill, "invalid_sentence_id": bad_id})

            if not tax["accepted_for_evidence_resolution"]:
                valid_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                review_entry = {
                    "skill": skill,
                    "taxonomy_class": tax["taxonomy_class"],
                    "review_category": tax["review_category"],
                    "evidence_sentence_ids": cited_ids,
                    "evidence_snippet": valid_texts,
                    "evidence_exists": bool(valid_texts) and not invalid_ids,
                    "verification_status": STATUS_REVIEW_REQUIRED,
                    "verification_reason": tax["reason"],
                    "extraction_source": ext_src,
                    "proficiency_verified": False,
                    "snippet_checks": [],
                }
                skills_needing_review.append(review_entry)
                rejected_entries.append(review_entry)
                continue

            # Deterministic search over ALL original sentences for verified token-boundary matches
            supporting_non_obj_ids = list(non_obj_index.get(canon, []))
            supporting_obj_ids = list(obj_index.get(canon, []))

            validated_llm_ids = [sid for sid in cited_ids if sid in supporting_non_obj_ids]
            rejected_llm_ids = [sid for sid in cited_ids if sid in sentences_by_id and sid not in supporting_non_obj_ids]
            llm_mismatch = (set(cited_ids) != set(supporting_non_obj_ids))
            if rejected_llm_ids or invalid_ids:
                llm_wrong_association_count += len(rejected_llm_ids)

            model_association_audit.append(
                {
                    "skill": skill,
                    "llm_cited_ids": cited_ids,
                    "validated_llm_ids": validated_llm_ids,
                    "rejected_llm_ids": rejected_llm_ids,
                    "invalid_llm_ids": invalid_ids,
                    "deterministically_resolved_ids": supporting_non_obj_ids,
                    "llm_association_exact": not llm_mismatch,
                    "deterministic_repaired": bool(supporting_non_obj_ids and llm_mismatch),
                }
            )

            if supporting_non_obj_ids:
                resolved_ids_by_norm[canon] = supporting_non_obj_ids
                skills_for_validator.append(skill)
                resolved_evidence_map[skill] = [sentences_by_id[sid]["text"] for sid in supporting_non_obj_ids]
            elif supporting_obj_ids:
                aspirational_objective_skills.append(skill)
                rejected_entries.append(
                    {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "evidence_sentence_ids": supporting_obj_ids,
                        "evidence_snippet": [sentences_by_id[sid]["text"] for sid in supporting_obj_ids],
                        "evidence_exists": True,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": (
                            "Skill appears only inside aspirational career objective sentence(s); "
                            "never classified as demonstrated experience or verified skill."
                        ),
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                )
            else:
                # Skill not present as a standalone canonical/alias token in any resume sentence
                cited_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                status = STATUS_INVALID_EVIDENCE if (rejected_llm_ids or invalid_ids) else STATUS_UNVERIFIED
                rejected_entries.append(
                    {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": cited_texts,
                        "evidence_exists": False,
                        "verification_status": status,
                        "verification_reason": (
                            f"No valid supporting evidence sentence found in original resume for {skill!r}."
                        ),
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                )

        evidence_res = validate_resume_evidence(resume_text, skills_for_validator, resolved_evidence_map)
        verified_skills: List[str] = evidence_res["verified_skills"]

        evidence_validation: List[Dict[str, Any]] = []
        provenance_buckets: Dict[str, List[str]] = {
            "work_experience": [],
            "internship": [],
            "project": [],
            "academic_project": [],
            "certification": [],
            "technical_skills": [],
            "summary": [],
            "explicit_mention": [],
        }
        verified_by_skill_provenance: Dict[str, List[str]] = {}
        taxonomy_breakdown: Dict[str, Any] = {
            "exact_canonical_skills": [],
            "recognized_alias_skills": [],
            "subskill_or_service_mentions": [],
            "unknown_or_ambiguous_terms": [r["skill"] for r in skills_needing_review],
        }
        resolved_wrong_assoc_count = 0

        for row in evidence_res["results"]:
            sk = row["skill"]
            canon = normalize_skill(sk)
            sids = resolved_ids_by_norm.get(canon, [])
            cats = list(dict.fromkeys(sentences_by_id[sid]["source_category"] for sid in sids))
            tax = taxonomy_by_norm[canon]

            enriched = dict(row)
            enriched["evidence_sentence_ids"] = sids
            enriched["source_categories"] = cats
            enriched["taxonomy_class"] = tax["taxonomy_class"]
            enriched["canonical_skill"] = tax["canonical_skill"]
            enriched["parent_technology"] = tax["parent_technology"]
            enriched["extraction_source"] = extraction_source_by_norm.get(canon, "llm_extracted")
            enriched["proficiency_verified"] = False
            evidence_validation.append(enriched)

            if row["verification_status"] == STATUS_VERIFIED:
                verified_by_skill_provenance[sk] = cats
                for cat in cats:
                    if cat in provenance_buckets and sk not in provenance_buckets[cat]:
                        provenance_buckets[cat].append(sk)
                t_cls = tax["taxonomy_class"]
                if t_cls == "exact_canonical":
                    taxonomy_breakdown["exact_canonical_skills"].append(sk)
                elif t_cls == "recognized_alias":
                    taxonomy_breakdown["recognized_alias_skills"].append(sk)
                elif t_cls == "subskill_or_service":
                    taxonomy_breakdown["subskill_or_service_mentions"].append(
                        {
                            "skill": sk,
                            "parent_technology": tax["parent_technology"],
                            "sentence_ids": sids,
                            "proficiency_verified": False,
                        }
                    )
            elif row["verification_status"] == STATUS_INVALID_EVIDENCE and row["evidence_exists"]:
                resolved_wrong_assoc_count += 1

        for rej in rejected_entries:
            evidence_validation.append(rej)

        unverified_skills = list(evidence_res["unverified_skills"]) + [
            r["skill"] for r in rejected_entries if r["verification_status"] == STATUS_UNVERIFIED
        ]
        invalid_evidence_skills = list(evidence_res["invalid_evidence_skills"]) + [
            r["skill"] for r in rejected_entries if r["verification_status"] == STATUS_INVALID_EVIDENCE
        ]
        review_skill_names = [r["skill"] for r in skills_needing_review]

        provenance_summary = {
            "demonstrated_work_experience": list(provenance_buckets["work_experience"]),
            "project_based_skills": list(provenance_buckets["project"]),
            "internship_experience": list(provenance_buckets["internship"]),
            "academic_project_experience": list(provenance_buckets["academic_project"]),
            "listed_technical_skills": list(
                dict.fromkeys(
                    provenance_buckets["technical_skills"]
                    + provenance_buckets["summary"]
                    + provenance_buckets["explicit_mention"]
                )
            ),
            "certification_evidence": list(provenance_buckets["certification"]),
            "aspirational_objectives": list(dict.fromkeys(aspirational_objective_skills)),
            "proficiency_verified": False,
        }

        matching_res = validate_skill_matching(
            required_skills=reconciled_req,
            preferred_skills=reconciled_pref,
            candidate_skills=verified_skills,
        )
    except PipelineError as exc:
        return _empty_stage21_result(exc.status, exc.message)
    except EvidenceValidationError as exc:
        return _empty_stage21_result("ERROR_EVIDENCE_VALIDATION", str(exc))
    except MalformedRequirementError as exc:
        return _empty_stage21_result("ERROR_INVALID_REQUIREMENT", str(exc))

    all_extracted = list(dict.fromkeys(item["skill"] for item in dedup_items.values()))

    return {
        "job_title": job_info["job_title"],
        "extracted_job_requirements": {
            "required_skills": reconciled_req,
            "preferred_skills": reconciled_pref,
            "experience_requirements": job_info["experience_requirements"],
            "education_requirements": job_info["education_requirements"],
            "responsibilities": job_info["responsibilities"],
            "filtered_ungrounded_requirements": job_info["filtered_ungrounded_requirements"],
            "requirements_needing_review": job_info["requirements_needing_review"],
            "deterministic_logic_reconciliations": jd_reconciliations,
        },
        "candidate_profile": {
            "extracted_skills": all_extracted,
            "llm_extracted_skills": [
                item["skill"] for item in dedup_items.values() if item["extraction_source"] == "llm_extracted"
            ],
            "deterministically_recovered_skills": recovered_names,
            "resolved_evidence_map": resolved_evidence_map,
            "verified_skills": verified_skills,
            "unverified_skills": unverified_skills,
            "invalid_evidence_skills": invalid_evidence_skills,
            "skills_needing_review": skills_needing_review,
            "review_skill_names": review_skill_names,
            "taxonomy_policy": SKILL_TAXONOMY_POLICY,
            "taxonomy_breakdown": taxonomy_breakdown,
            "provenance_breakdown": provenance_buckets,
            "provenance_summary": provenance_summary,
            "verified_skill_provenance": verified_by_skill_provenance,
            "model_association_audit": model_association_audit,
        },
        "resume_sentences": sentences,
        "evidence_validation": evidence_validation,
        "skill_matching": matching_res,
        "invalid_sentence_references": invalid_sentence_refs,
        "invalid_sentence_reference_count": len(invalid_sentence_refs),
        "llm_wrong_sentence_association_count": llm_wrong_association_count,
        "wrong_sentence_association_count": resolved_wrong_assoc_count,
        "invalid_sentence_associations": len(invalid_sentence_refs) + resolved_wrong_assoc_count,
        "schema_error": False,
        "pipeline_status": "SUCCESS",
        "error": None,
    }



# ---------------------------------------------------------------------------
# Stage 2.3: Deterministic AND/OR Clause Reconciliation & Explicit Recall Recovery
# ---------------------------------------------------------------------------


def _extract_jd_logical_clauses(
    job_description_text: str,
) -> List[Dict[str, Any]]:
    """Extract explicit 'A or B' / 'A and B' requirement clauses verbatim from JD requirement lines."""
    clauses: List[Dict[str, Any]] = []
    active_scope = "neutral"

    for raw_line in job_description_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if re.match(r"^(?:required|must\s+have|required\s+(?:skills|qualifications))\b", low):
            active_scope = "required"
        elif re.match(r"^(?:preferred|nice\s+to\s+have|preferred\s+(?:skills|qualifications))\b", low):
            active_scope = "preferred"

        body = line.split(":", 1)[1].strip() if ":" in line and re.match(
            r"^(?:required|must\s+have|preferred|nice\s+to\s+have|required\s+(?:skills|qualifications)|preferred\s+(?:skills|qualifications))\s*:",
            low,
        ) else line

        # Split only on comma/semicolon/end-of-sentence periods followed by space/EOL (never breaking .NET / Node.js)
        for seg in re.split(r",(?:\s+|$)|;(?:\s+|$)|\.(?=\s+|$)", body):
            clause = seg.strip(" -*\t")
            if not clause:
                continue
            if normalize_skill(clause) in _CONTROLLED_CANONICAL_BY_NORM:
                continue

            m_or = re.fullmatch(r"([A-Za-z0-9.+#\- ]+?)\s+or\s+([A-Za-z0-9.+#\- ]+?)", clause, flags=re.IGNORECASE)
            if m_or:
                left = m_or.group(1).strip()
                right = m_or.group(2).strip()
                if (
                    normalize_skill(left) in _CONTROLLED_CANONICAL_BY_NORM
                    and normalize_skill(right) in _CONTROLLED_CANONICAL_BY_NORM
                ):
                    canon_l = _CONTROLLED_CANONICAL_BY_NORM[normalize_skill(left)]
                    canon_r = _CONTROLLED_CANONICAL_BY_NORM[normalize_skill(right)]
                    expr = f"{canon_l} OR {canon_r}"
                    parse_requirement(expr)
                    clauses.append(
                        {
                            "op": "OR",
                            "left_norm": normalize_skill(canon_l),
                            "right_norm": normalize_skill(canon_r),
                            "expression": expr,
                            "scope": active_scope,
                            "source_clause": clause,
                        }
                    )
                continue

            m_and = re.fullmatch(r"([A-Za-z0-9.+#\- ]+?)\s+and\s+([A-Za-z0-9.+#\- ]+?)", clause, flags=re.IGNORECASE)
            if m_and:
                left = m_and.group(1).strip()
                right = m_and.group(2).strip()
                if (
                    normalize_skill(left) in _CONTROLLED_CANONICAL_BY_NORM
                    and normalize_skill(right) in _CONTROLLED_CANONICAL_BY_NORM
                ):
                    canon_l = _CONTROLLED_CANONICAL_BY_NORM[normalize_skill(left)]
                    canon_r = _CONTROLLED_CANONICAL_BY_NORM[normalize_skill(right)]
                    expr = f"{canon_l} AND {canon_r}"
                    parse_requirement(expr)
                    clauses.append(
                        {
                            "op": "AND",
                            "left_norm": normalize_skill(canon_l),
                            "right_norm": normalize_skill(canon_r),
                            "expression": expr,
                            "scope": active_scope,
                            "source_clause": clause,
                        }
                    )

    return clauses


def _reconcile_jd_logical_expressions(
    job_description_text: str,
    required_skills: List[str],
    preferred_skills: List[str],
) -> Tuple[List[str], List[str], List[Dict[str, Any]]]:
    """Deterministically preserve explicit AND/OR clauses from JD text when LLM splits/drops halves."""
    clauses = _extract_jd_logical_clauses(job_description_text)
    if not clauses:
        return list(required_skills), list(preferred_skills), []

    reconciliations: List[Dict[str, Any]] = []

    def _reconcile_one_list(items: List[str], scope_name: str, other_items: List[str]) -> List[str]:
        updated = list(items)
        other_norms = {normalize_skill(x) for x in other_items}

        for cl in clauses:
            if cl["scope"] not in (scope_name, "neutral"):
                continue
            l_norm = cl["left_norm"]
            r_norm = cl["right_norm"]
            expr = cl["expression"]

            # Skip if already represented as compound expression in this list
            if any(normalize_skill(it) == normalize_skill(expr) or (l_norm in it.lower() and r_norm in it.lower() and (" AND " in it or " OR " in it)) for it in updated):
                continue

            item_norms = [normalize_skill(it) for it in updated]
            has_l = l_norm in item_norms
            has_r = r_norm in item_norms

            if cl["op"] == "OR":
                if has_l and has_r:
                    idx_l = item_norms.index(l_norm)
                    updated[idx_l] = expr
                    updated = [it for idx, it in enumerate(updated) if idx == idx_l or normalize_skill(it) != r_norm]
                    reconciliations.append({"scope": scope_name, "action": "collapsed_split_or", "result": expr})
                elif has_l and r_norm not in other_norms:
                    idx_l = item_norms.index(l_norm)
                    updated[idx_l] = expr
                    reconciliations.append({"scope": scope_name, "action": "restored_dropped_or_branch", "result": expr})
                elif has_r and l_norm not in other_norms:
                    idx_r = item_norms.index(r_norm)
                    updated[idx_r] = expr
                    reconciliations.append({"scope": scope_name, "action": "restored_dropped_or_branch", "result": expr})

            elif cl["op"] == "AND":
                if has_l and has_r:
                    idx_l = item_norms.index(l_norm)
                    updated[idx_l] = expr
                    updated = [it for idx, it in enumerate(updated) if idx == idx_l or normalize_skill(it) != r_norm]
                    reconciliations.append({"scope": scope_name, "action": "merged_flattened_and", "result": expr})

        return updated

    new_req = _reconcile_one_list(required_skills, "required", preferred_skills)
    new_pref = _reconcile_one_list(preferred_skills, "preferred", new_req)
    return new_req, new_pref, reconciliations


def _recover_explicit_canonical_skills(
    sentences: List[Dict[str, Any]],
    already_seen_norm: Set[str],
) -> List[Dict[str, Any]]:
    """Deterministically recover explicit verbatim canonical skills from non-objective sentences missed by LLM.

    Uses longest-first interval masking so substrings inside multi-word skills (e.g. 'Spring' inside
    'Spring Boot') never generate false positives, and strictly skips 'objective' sentences.
    """
    recovered: List[Dict[str, Any]] = []
    seen = set(already_seen_norm)
    sorted_canonicals = sorted(CONTROLLED_CANONICAL_SKILLS, key=len, reverse=True)

    for sent in sentences:
        if sent["source_category"] == "objective":
            continue
        norm_sent = re.sub(r"\s+", " ", sent["text"].strip().lower())
        if not norm_sent:
            continue

        covered_spans: List[Tuple[int, int]] = []
        # Reserve spans for already-known canonicals (longest first) so shorter tokens stay masked
        for canon in sorted_canonicals:
            c_norm = normalize_skill(canon)
            escaped = re.sub(r"\\ ", r"\\s+", re.escape(canon.lower()))
            pattern = (
                r"(?:^|(?<=[\s(\[{\"\',;:]))"
                + escaped
                + r"(?=$|[\s,;:!?)\]}\"\']|\.(?![a-z0-9]))"
            )
            match = re.search(pattern, norm_sent)
            if not match:
                continue
            span = (match.start(), match.end())
            overlaps = any(not (span[1] <= a or span[0] >= b) for a, b in covered_spans)
            if overlaps:
                continue
            covered_spans.append(span)
            if c_norm not in seen:
                seen.add(c_norm)
                recovered.append(
                    {
                        "skill": canon,
                        "sentence_id": sent["id"],
                        "sentence_text": sent["text"],
                        "source_category": sent["source_category"],
                    }
                )

    return recovered


def _build_stage23_resume_extraction_prompt(sentences: List[Dict[str, Any]]) -> str:
    numbered_block = "\n".join(
        f"{item['id']} [{item['source_category']}]: {item['text']}"
        for item in sentences
    )
    vocab_csv = ", ".join(CONTROLLED_CANONICAL_SKILLS)
    return (
        "Extract ONLY atomic canonical skill names from the categorized resume sentences below.\n"
        "Controlled Canonical Skill Vocabulary:\n"
        f"[{vocab_csv}]\n\n"
        "Return ONLY a JSON object matching this exact schema:\n"
        "{\n"
        '  "skills": [\n'
        "    {\n"
        '      "skill": "<exact atomic skill name>",\n'
        '      "evidence_sentence_ids": ["<exact S# line ID>"],\n'
        '      "evidence_type": "work_experience | project | academic_project | internship | technical_skills | summary | certification"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Strict Rules:\n"
        "- Extract ONLY exact atomic skill names matching the Controlled Vocabulary whenever present verbatim in the sentence (including multi-word entries such as 'REST APIs' and 'Spring Boot').\n"
        "- SKIP any sentence labeled [objective] — future learning goals are NOT demonstrated candidate skills.\n"
        "- Scan EVERY non-objective sentence thoroughly so you do NOT miss skills at the end of a bullet or inside internship/project lines.\n"
        "- For each skill, cite ONLY exact S# line IDs whose text literally contains that skill word.\n"
        "- NEVER invent skills absent from the sentence (e.g., never emit Python or JavaScript if not written in that sentence).\n\n"
        f"Categorized Resume Sentences:\n{numbered_block}"
    )


def run_stage23_local_ai_job_matching_pipeline(
    resume_text: str,
    job_description_text: str,
    *,
    ollama_url: str = OLLAMA_GENERATE_URL,
    model: str = DEFAULT_OLLAMA_MODEL,
    timeout_seconds: float = 120.0,
    ollama_transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stage 2.3 pipeline: Stage 2.1 + deterministic AND/OR reconciliation + explicit verbatim recall recovery."""
    if not isinstance(resume_text, str) or not resume_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "resume_text must be a non-empty string.")
    if not isinstance(job_description_text, str) or not job_description_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "job_description_text must be a non-empty string.")
    if not isinstance(model, str) or not model.strip():
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "model must be a non-empty string.")
    if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "timeout_seconds must be greater than zero.")

    transport = ollama_transport or _default_ollama_transport

    try:
        sentences = split_resume_into_sentences(resume_text)
        sentences_by_id: Dict[str, Dict[str, Any]] = {s["id"]: s for s in sentences}

        job_raw = _invoke_ollama_json(
            _build_stage21_job_extraction_prompt(job_description_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        job_info = _validate_stage21_job_schema(job_raw, job_description_text)

        reconciled_req, reconciled_pref, jd_reconciliations = _reconcile_jd_logical_expressions(
            job_description_text,
            job_info["required_skills"],
            job_info["preferred_skills"],
        )

        cand_raw = _invoke_ollama_json(
            _build_stage23_resume_extraction_prompt(sentences),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        cand_items = _validate_grounded_candidate_schema(cand_raw)

        dedup_items: Dict[str, Dict[str, Any]] = {}
        for entry in cand_items:
            canon = normalize_skill(entry["skill"])
            if canon not in dedup_items:
                dedup_items[canon] = {
                    "skill": entry["skill"],
                    "evidence_sentence_ids": list(dict.fromkeys(entry["evidence_sentence_ids"])),
                    "llm_evidence_type": entry["evidence_type"],
                    "extraction_source": "llm_extracted",
                }
            else:
                merged = dedup_items[canon]["evidence_sentence_ids"] + entry["evidence_sentence_ids"]
                dedup_items[canon]["evidence_sentence_ids"] = list(dict.fromkeys(merged))

        invalid_sentence_refs: List[Dict[str, str]] = []
        skills_for_validator: List[str] = []
        resolved_evidence_map: Dict[str, List[str]] = {}
        rejected_before_validator: List[Dict[str, Any]] = []
        skills_needing_review: List[Dict[str, Any]] = []
        resolved_ids_by_norm: Dict[str, List[str]] = {}
        extraction_source_by_norm: Dict[str, str] = {}

        for canon, entry in dedup_items.items():
            skill = entry["skill"]
            cited_ids = entry["evidence_sentence_ids"]
            atom_cls, _canon_match, atom_reason = _classify_skill_atomicity(skill)

            bad_ids = [sid for sid in cited_ids if sid not in sentences_by_id]
            if bad_ids:
                for sid in bad_ids:
                    invalid_sentence_refs.append({"skill": skill, "invalid_sentence_id": sid})

            if atom_cls != "ATOMIC":
                valid_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                review_entry = {
                    "skill": skill,
                    "review_category": atom_cls.lower(),
                    "evidence_sentence_ids": cited_ids,
                    "evidence_snippet": valid_texts,
                    "evidence_exists": bool(valid_texts) and not bad_ids,
                    "verification_status": STATUS_REVIEW_REQUIRED,
                    "verification_reason": atom_reason,
                    "extraction_source": "llm_extracted",
                    "snippet_checks": [],
                }
                skills_needing_review.append(review_entry)
                rejected_before_validator.append(review_entry)
                continue

            if not cited_ids:
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": [],
                        "evidence_snippet": [],
                        "evidence_exists": False,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": "No evidence_sentence_ids cited for extracted skill.",
                        "extraction_source": "llm_extracted",
                        "snippet_checks": [],
                    }
                )
                continue

            if bad_ids:
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": [],
                        "evidence_exists": False,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": f"Invalid sentence ID(s) referenced: {', '.join(bad_ids)}.",
                        "extraction_source": "llm_extracted",
                        "snippet_checks": [],
                    }
                )
                continue

            non_objective_ids = [
                sid for sid in cited_ids if sentences_by_id[sid]["source_category"] != "objective"
            ]
            if not non_objective_ids:
                rejected_before_validator.append(
                    {
                        "skill": skill,
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": [sentences_by_id[sid]["text"] for sid in cited_ids],
                        "evidence_exists": True,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": "Cited sentence is an aspirational career objective rather than demonstrated skill evidence.",
                        "extraction_source": "llm_extracted",
                        "snippet_checks": [],
                    }
                )
                continue

            resolved_texts = [sentences_by_id[sid]["text"] for sid in non_objective_ids]
            resolved_ids_by_norm[canon] = non_objective_ids
            extraction_source_by_norm[canon] = "llm_extracted"
            skills_for_validator.append(skill)
            resolved_evidence_map[skill] = resolved_texts

        # Deterministic recall check for verbatim non-objective canonical skills omitted by LLM
        recovered_skills = _recover_explicit_canonical_skills(sentences, set(resolved_ids_by_norm.keys()))
        recovered_names: List[str] = []
        for rec in recovered_skills:
            c_norm = normalize_skill(rec["skill"])
            resolved_ids_by_norm[c_norm] = [rec["sentence_id"]]
            extraction_source_by_norm[c_norm] = "deterministic_recovery"
            skills_for_validator.append(rec["skill"])
            resolved_evidence_map[rec["skill"]] = [rec["sentence_text"]]
            recovered_names.append(rec["skill"])

        evidence_res = validate_resume_evidence(resume_text, skills_for_validator, resolved_evidence_map)
        verified_skills: List[str] = evidence_res["verified_skills"]

        evidence_validation: List[Dict[str, Any]] = []
        provenance_buckets: Dict[str, List[str]] = {
            "work_experience": [],
            "internship": [],
            "project": [],
            "academic_project": [],
            "certification": [],
            "technical_skills": [],
            "summary": [],
            "explicit_mention": [],
        }
        verified_by_skill_provenance: Dict[str, List[str]] = {}
        wrong_assoc_count = 0

        for row in evidence_res["results"]:
            sk = row["skill"]
            canon = normalize_skill(sk)
            sids = resolved_ids_by_norm.get(canon, [])
            cats = list(dict.fromkeys(sentences_by_id[sid]["source_category"] for sid in sids))
            enriched = dict(row)
            enriched["evidence_sentence_ids"] = sids
            enriched["source_categories"] = cats
            enriched["extraction_source"] = extraction_source_by_norm.get(canon, "llm_extracted")
            enriched["proficiency_verified"] = False  # Text presence never equates to proven proficiency
            evidence_validation.append(enriched)
            if row["verification_status"] == STATUS_VERIFIED:
                verified_by_skill_provenance[sk] = cats
                for cat in cats:
                    if cat in provenance_buckets and sk not in provenance_buckets[cat]:
                        provenance_buckets[cat].append(sk)
            elif row["verification_status"] == STATUS_INVALID_EVIDENCE and row["evidence_exists"]:
                wrong_assoc_count += 1

        for rej in rejected_before_validator:
            evidence_validation.append(rej)

        unverified_skills = list(evidence_res["unverified_skills"])
        invalid_evidence_skills = list(evidence_res["invalid_evidence_skills"]) + [
            r["skill"]
            for r in rejected_before_validator
            if r["verification_status"] == STATUS_INVALID_EVIDENCE
        ]
        review_skill_names = [r["skill"] for r in skills_needing_review]

        provenance_summary = {
            "demonstrated_experience_skills": list(
                dict.fromkeys(provenance_buckets["work_experience"] + provenance_buckets["internship"])
            ),
            "project_based_skills": list(
                dict.fromkeys(provenance_buckets["project"] + provenance_buckets["academic_project"])
            ),
            "listed_technical_skills": list(
                dict.fromkeys(
                    provenance_buckets["technical_skills"]
                    + provenance_buckets["summary"]
                    + provenance_buckets["explicit_mention"]
                )
            ),
            "certification_skills": list(provenance_buckets["certification"]),
            "proficiency_verified": False,
        }

        matching_res = validate_skill_matching(
            required_skills=reconciled_req,
            preferred_skills=reconciled_pref,
            candidate_skills=verified_skills,
        )
    except PipelineError as exc:
        return _empty_stage21_result(exc.status, exc.message)
    except EvidenceValidationError as exc:
        return _empty_stage21_result("ERROR_EVIDENCE_VALIDATION", str(exc))
    except MalformedRequirementError as exc:
        return _empty_stage21_result("ERROR_INVALID_REQUIREMENT", str(exc))

    all_extracted = list(dict.fromkeys([item["skill"] for item in dedup_items.values()] + recovered_names))

    return {
        "job_title": job_info["job_title"],
        "extracted_job_requirements": {
            "required_skills": reconciled_req,
            "preferred_skills": reconciled_pref,
            "experience_requirements": job_info["experience_requirements"],
            "education_requirements": job_info["education_requirements"],
            "responsibilities": job_info["responsibilities"],
            "filtered_ungrounded_requirements": job_info["filtered_ungrounded_requirements"],
            "requirements_needing_review": job_info["requirements_needing_review"],
            "deterministic_logic_reconciliations": jd_reconciliations,
        },
        "candidate_profile": {
            "extracted_skills": all_extracted,
            "llm_extracted_skills": [item["skill"] for item in dedup_items.values()],
            "deterministically_recovered_skills": recovered_names,
            "resolved_evidence_map": resolved_evidence_map,
            "verified_skills": verified_skills,
            "unverified_skills": unverified_skills,
            "invalid_evidence_skills": invalid_evidence_skills,
            "skills_needing_review": skills_needing_review,
            "review_skill_names": review_skill_names,
            "provenance_breakdown": provenance_buckets,
            "provenance_summary": provenance_summary,
            "verified_skill_provenance": verified_by_skill_provenance,
        },
        "resume_sentences": sentences,
        "evidence_validation": evidence_validation,
        "skill_matching": matching_res,
        "invalid_sentence_references": invalid_sentence_refs,
        "invalid_sentence_reference_count": len(invalid_sentence_refs),
        "wrong_sentence_association_count": wrong_assoc_count,
        "invalid_sentence_associations": len(invalid_sentence_refs) + wrong_assoc_count,
        "schema_error": False,
        "pipeline_status": "SUCCESS",
        "error": None,
    }



# ---------------------------------------------------------------------------
# Stage 2.4: Deterministic Evidence Association Resolver & Taxonomy Policy
# ---------------------------------------------------------------------------

from test_resume_evidence import STATUS_UNVERIFIED  # noqa: E402
from test_skill_matching import SKILL_ALIASES  # noqa: E402

SKILL_TAXONOMY_POLICY: Dict[str, str] = {
    "exact_canonical": (
        "Standalone canonical skill defined in CONTROLLED_CANONICAL_SKILLS; "
        "verified only for text mention with valid token-boundary sentence evidence (proficiency_verified=false)."
    ),
    "recognized_alias": (
        "Centralized exact alias in SKILL_ALIASES mapping unambiguously to a canonical skill "
        "(e.g. Postgres -> PostgreSQL, REST API -> REST APIs)."
    ),
    "subskill_or_service": (
        "Literal sub-service or sub-component belonging to a broader parent platform "
        "(e.g. EC2 -> AWS, S3 -> AWS). Validated for literal text presence without rejecting as "
        "hallucination or inferring broader parent proficiency."
    ),
    "unknown_or_ambiguous": (
        "Non-canonical descriptive phrase or out-of-vocabulary term; flagged REVIEW_REQUIRED "
        "without word-stripping or automatic acceptance."
    ),
}

# Explicit normalized subskill -> parent technology registry
SUBSKILL_PARENT_MAP: Dict[str, str] = {
    "ec2": "AWS",
    "s3": "AWS",
}


def _classify_skill_taxonomy(skill: str) -> Dict[str, Any]:
    """Classify an extracted skill strictly under the documented Skill Taxonomy Policy."""
    raw_lower = re.sub(r"\s+", " ", skill.strip().lower())
    canon_norm = normalize_skill(skill)

    if raw_lower in SKILL_ALIASES and canon_norm in _CONTROLLED_CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "recognized_alias",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": f"Recognized exact alias mapping {skill!r} -> {_CONTROLLED_CANONICAL_BY_NORM[canon_norm]!r}.",
        }

    if canon_norm in SUBSKILL_PARENT_MAP:
        return {
            "skill": skill,
            "taxonomy_class": "subskill_or_service",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM.get(canon_norm, skill),
            "parent_technology": SUBSKILL_PARENT_MAP[canon_norm],
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": (
                f"Literal subskill/service {skill!r} associated with broader platform "
                f"{SUBSKILL_PARENT_MAP[canon_norm]!r} (confirms literal mention only)."
            ),
        }

    if canon_norm in _CONTROLLED_CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "exact_canonical",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": "Exact match in controlled canonical skill vocabulary.",
        }

    atom_cls, _unused, atom_reason = _classify_skill_atomicity(skill)
    return {
        "skill": skill,
        "taxonomy_class": "unknown_or_ambiguous",
        "canonical_skill": None,
        "parent_technology": None,
        "accepted_for_evidence_resolution": False,
        "review_category": atom_cls.lower(),
        "reason": atom_reason,
    }


def _index_sentence_canonical_matches(
    sentences: List[Dict[str, Any]],
) -> Dict[str, Dict[str, List[str]]]:
    """Deterministically index all exact unmasked canonical + alias matches per sentence ID.

    Matches longest canonical surface forms first with interval masking so shorter sub-tokens
    inside distinct multi-word canonicals (e.g. 'Spring' inside 'Spring Boot') are not matched.
    Separate indices are returned for non-objective sentences vs objective sentences.
    """
    non_objective_ids_by_norm: Dict[str, List[str]] = {}
    objective_ids_by_norm: Dict[str, List[str]] = {}

    # Build surface form table ordered longest-first to mask multi-word terms accurately
    surface_entries: List[Tuple[str, str]] = []
    for canon in CONTROLLED_CANONICAL_SKILLS:
        surface_entries.append((canon.lower(), normalize_skill(canon)))
    for alias_low, target_norm in SKILL_ALIASES.items():
        if target_norm in _CONTROLLED_CANONICAL_BY_NORM:
            surface_entries.append((alias_low, target_norm))
    surface_entries.sort(key=lambda pair: len(pair[0]), reverse=True)

    for sent in sentences:
        sid = sent["id"]
        is_obj = sent["source_category"] == "objective"
        norm_sent = re.sub(r"\s+", " ", sent["text"].strip().lower())
        if not norm_sent:
            continue

        covered_spans: List[Tuple[int, int]] = []
        matched_here: Set[str] = set()
        for surface, canon_norm in surface_entries:
            escaped = re.sub(r"\\ ", r"\\s+", re.escape(surface))
            pattern = (
                r"(?:^|(?<=[\s(\[{\"\',;:]))"
                + escaped
                + r"(?=$|[\s,;:!?)\]}\"\']|\.(?![a-z0-9]))"
            )
            for match in re.finditer(pattern, norm_sent):
                span = (match.start(), match.end())
                overlaps = any(not (span[1] <= a or span[0] >= b) for a, b in covered_spans)
                if overlaps:
                    continue
                covered_spans.append(span)
                if canon_norm not in matched_here:
                    matched_here.add(canon_norm)
                    target_index = objective_ids_by_norm if is_obj else non_objective_ids_by_norm
                    target_index.setdefault(canon_norm, []).append(sid)

    return {
        "non_objective": non_objective_ids_by_norm,
        "objective": objective_ids_by_norm,
    }


def run_stage24_local_ai_job_matching_pipeline(
    resume_text: str,
    job_description_text: str,
    *,
    ollama_url: str = OLLAMA_GENERATE_URL,
    model: str = DEFAULT_OLLAMA_MODEL,
    timeout_seconds: float = 120.0,
    ollama_transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stage 2.4 pipeline: deterministic sentence association resolver + explicit taxonomy & provenance."""
    if not isinstance(resume_text, str) or not resume_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "resume_text must be a non-empty string.")
    if not isinstance(job_description_text, str) or not job_description_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "job_description_text must be a non-empty string.")
    if not isinstance(model, str) or not model.strip():
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "model must be a non-empty string.")
    if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "timeout_seconds must be greater than zero.")

    transport = ollama_transport or _default_ollama_transport

    try:
        sentences = split_resume_into_sentences(resume_text)
        sentences_by_id: Dict[str, Dict[str, Any]] = {s["id"]: s for s in sentences}
        canonical_index = _index_sentence_canonical_matches(sentences)
        non_obj_index = canonical_index["non_objective"]
        obj_index = canonical_index["objective"]

        job_raw = _invoke_ollama_json(
            _build_stage21_job_extraction_prompt(job_description_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        job_info = _validate_stage21_job_schema(job_raw, job_description_text)

        reconciled_req, reconciled_pref, jd_reconciliations = _reconcile_jd_logical_expressions(
            job_description_text,
            job_info["required_skills"],
            job_info["preferred_skills"],
        )

        cand_raw = _invoke_ollama_json(
            _build_stage23_resume_extraction_prompt(sentences),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        cand_items = _validate_grounded_candidate_schema(cand_raw)

        dedup_items: Dict[str, Dict[str, Any]] = {}
        for entry in cand_items:
            canon = normalize_skill(entry["skill"])
            if canon not in dedup_items:
                dedup_items[canon] = {
                    "skill": entry["skill"],
                    "evidence_sentence_ids": list(dict.fromkeys(entry["evidence_sentence_ids"])),
                    "llm_evidence_type": entry["evidence_type"],
                    "extraction_source": "llm_extracted",
                }
            else:
                merged = dedup_items[canon]["evidence_sentence_ids"] + entry["evidence_sentence_ids"]
                dedup_items[canon]["evidence_sentence_ids"] = list(dict.fromkeys(merged))

        # Recover explicit non-objective verbatim canonicals omitted completely by LLM
        recovered_skills = _recover_explicit_canonical_skills(sentences, set(dedup_items.keys()))
        recovered_names: List[str] = []
        for rec in recovered_skills:
            c_norm = normalize_skill(rec["skill"])
            dedup_items[c_norm] = {
                "skill": rec["skill"],
                "evidence_sentence_ids": [rec["sentence_id"]],
                "llm_evidence_type": rec["source_category"],
                "extraction_source": "deterministic_recovery",
            }
            recovered_names.append(rec["skill"])

        invalid_sentence_refs: List[Dict[str, str]] = []
        model_association_audit: List[Dict[str, Any]] = []
        llm_wrong_association_count = 0

        skills_for_validator: List[str] = []
        resolved_evidence_map: Dict[str, List[str]] = {}
        rejected_entries: List[Dict[str, Any]] = []
        skills_needing_review: List[Dict[str, Any]] = []
        resolved_ids_by_norm: Dict[str, List[str]] = {}
        taxonomy_by_norm: Dict[str, Dict[str, Any]] = {}
        extraction_source_by_norm: Dict[str, str] = {}
        aspirational_objective_skills: List[str] = []

        for canon, entry in dedup_items.items():
            skill = entry["skill"]
            cited_ids = entry["evidence_sentence_ids"]
            ext_src = entry["extraction_source"]
            extraction_source_by_norm[canon] = ext_src

            tax = _classify_skill_taxonomy(skill)
            taxonomy_by_norm[canon] = tax

            # Independently audit LLM-supplied sentence IDs (never blindly trusted)
            invalid_ids = [sid for sid in cited_ids if sid not in sentences_by_id]
            for bad_id in invalid_ids:
                invalid_sentence_refs.append({"skill": skill, "invalid_sentence_id": bad_id})

            if not tax["accepted_for_evidence_resolution"]:
                valid_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                review_entry = {
                    "skill": skill,
                    "taxonomy_class": tax["taxonomy_class"],
                    "review_category": tax["review_category"],
                    "evidence_sentence_ids": cited_ids,
                    "evidence_snippet": valid_texts,
                    "evidence_exists": bool(valid_texts) and not invalid_ids,
                    "verification_status": STATUS_REVIEW_REQUIRED,
                    "verification_reason": tax["reason"],
                    "extraction_source": ext_src,
                    "proficiency_verified": False,
                    "snippet_checks": [],
                }
                skills_needing_review.append(review_entry)
                rejected_entries.append(review_entry)
                continue

            # Deterministic search over ALL original sentences for verified token-boundary matches
            supporting_non_obj_ids = list(non_obj_index.get(canon, []))
            supporting_obj_ids = list(obj_index.get(canon, []))

            validated_llm_ids = [sid for sid in cited_ids if sid in supporting_non_obj_ids]
            rejected_llm_ids = [sid for sid in cited_ids if sid in sentences_by_id and sid not in supporting_non_obj_ids]
            llm_mismatch = (set(cited_ids) != set(supporting_non_obj_ids))
            if rejected_llm_ids or invalid_ids:
                llm_wrong_association_count += len(rejected_llm_ids)

            model_association_audit.append(
                {
                    "skill": skill,
                    "llm_cited_ids": cited_ids,
                    "validated_llm_ids": validated_llm_ids,
                    "rejected_llm_ids": rejected_llm_ids,
                    "invalid_llm_ids": invalid_ids,
                    "deterministically_resolved_ids": supporting_non_obj_ids,
                    "llm_association_exact": not llm_mismatch,
                    "deterministic_repaired": bool(supporting_non_obj_ids and llm_mismatch),
                }
            )

            if supporting_non_obj_ids:
                resolved_ids_by_norm[canon] = supporting_non_obj_ids
                skills_for_validator.append(skill)
                resolved_evidence_map[skill] = [sentences_by_id[sid]["text"] for sid in supporting_non_obj_ids]
            elif supporting_obj_ids:
                aspirational_objective_skills.append(skill)
                rejected_entries.append(
                    {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "evidence_sentence_ids": supporting_obj_ids,
                        "evidence_snippet": [sentences_by_id[sid]["text"] for sid in supporting_obj_ids],
                        "evidence_exists": True,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": (
                            "Skill appears only inside aspirational career objective sentence(s); "
                            "never classified as demonstrated experience or verified skill."
                        ),
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                )
            else:
                # Skill not present as a standalone canonical/alias token in any resume sentence
                cited_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                status = STATUS_INVALID_EVIDENCE if (rejected_llm_ids or invalid_ids) else STATUS_UNVERIFIED
                rejected_entries.append(
                    {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": cited_texts,
                        "evidence_exists": False,
                        "verification_status": status,
                        "verification_reason": (
                            f"No valid supporting evidence sentence found in original resume for {skill!r}."
                        ),
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                )

        evidence_res = validate_resume_evidence(resume_text, skills_for_validator, resolved_evidence_map)
        verified_skills: List[str] = evidence_res["verified_skills"]

        evidence_validation: List[Dict[str, Any]] = []
        provenance_buckets: Dict[str, List[str]] = {
            "work_experience": [],
            "internship": [],
            "project": [],
            "academic_project": [],
            "certification": [],
            "technical_skills": [],
            "summary": [],
            "explicit_mention": [],
        }
        verified_by_skill_provenance: Dict[str, List[str]] = {}
        taxonomy_breakdown: Dict[str, Any] = {
            "exact_canonical_skills": [],
            "recognized_alias_skills": [],
            "subskill_or_service_mentions": [],
            "unknown_or_ambiguous_terms": [r["skill"] for r in skills_needing_review],
        }
        resolved_wrong_assoc_count = 0

        for row in evidence_res["results"]:
            sk = row["skill"]
            canon = normalize_skill(sk)
            sids = resolved_ids_by_norm.get(canon, [])
            cats = list(dict.fromkeys(sentences_by_id[sid]["source_category"] for sid in sids))
            tax = taxonomy_by_norm[canon]

            enriched = dict(row)
            enriched["evidence_sentence_ids"] = sids
            enriched["source_categories"] = cats
            enriched["taxonomy_class"] = tax["taxonomy_class"]
            enriched["canonical_skill"] = tax["canonical_skill"]
            enriched["parent_technology"] = tax["parent_technology"]
            enriched["extraction_source"] = extraction_source_by_norm.get(canon, "llm_extracted")
            enriched["proficiency_verified"] = False
            evidence_validation.append(enriched)

            if row["verification_status"] == STATUS_VERIFIED:
                verified_by_skill_provenance[sk] = cats
                for cat in cats:
                    if cat in provenance_buckets and sk not in provenance_buckets[cat]:
                        provenance_buckets[cat].append(sk)
                t_cls = tax["taxonomy_class"]
                if t_cls == "exact_canonical":
                    taxonomy_breakdown["exact_canonical_skills"].append(sk)
                elif t_cls == "recognized_alias":
                    taxonomy_breakdown["recognized_alias_skills"].append(sk)
                elif t_cls == "subskill_or_service":
                    taxonomy_breakdown["subskill_or_service_mentions"].append(
                        {
                            "skill": sk,
                            "parent_technology": tax["parent_technology"],
                            "sentence_ids": sids,
                            "proficiency_verified": False,
                        }
                    )
            elif row["verification_status"] == STATUS_INVALID_EVIDENCE and row["evidence_exists"]:
                resolved_wrong_assoc_count += 1

        for rej in rejected_entries:
            evidence_validation.append(rej)

        unverified_skills = list(evidence_res["unverified_skills"]) + [
            r["skill"] for r in rejected_entries if r["verification_status"] == STATUS_UNVERIFIED
        ]
        invalid_evidence_skills = list(evidence_res["invalid_evidence_skills"]) + [
            r["skill"] for r in rejected_entries if r["verification_status"] == STATUS_INVALID_EVIDENCE
        ]
        review_skill_names = [r["skill"] for r in skills_needing_review]

        provenance_summary = {
            "demonstrated_work_experience": list(provenance_buckets["work_experience"]),
            "project_based_skills": list(provenance_buckets["project"]),
            "internship_experience": list(provenance_buckets["internship"]),
            "academic_project_experience": list(provenance_buckets["academic_project"]),
            "listed_technical_skills": list(
                dict.fromkeys(
                    provenance_buckets["technical_skills"]
                    + provenance_buckets["summary"]
                    + provenance_buckets["explicit_mention"]
                )
            ),
            "certification_evidence": list(provenance_buckets["certification"]),
            "aspirational_objectives": list(dict.fromkeys(aspirational_objective_skills)),
            "proficiency_verified": False,
        }

        matching_res = validate_skill_matching(
            required_skills=reconciled_req,
            preferred_skills=reconciled_pref,
            candidate_skills=verified_skills,
        )
    except PipelineError as exc:
        return _empty_stage21_result(exc.status, exc.message)
    except EvidenceValidationError as exc:
        return _empty_stage21_result("ERROR_EVIDENCE_VALIDATION", str(exc))
    except MalformedRequirementError as exc:
        return _empty_stage21_result("ERROR_INVALID_REQUIREMENT", str(exc))

    all_extracted = list(dict.fromkeys(item["skill"] for item in dedup_items.values()))

    return {
        "job_title": job_info["job_title"],
        "extracted_job_requirements": {
            "required_skills": reconciled_req,
            "preferred_skills": reconciled_pref,
            "experience_requirements": job_info["experience_requirements"],
            "education_requirements": job_info["education_requirements"],
            "responsibilities": job_info["responsibilities"],
            "filtered_ungrounded_requirements": job_info["filtered_ungrounded_requirements"],
            "requirements_needing_review": job_info["requirements_needing_review"],
            "deterministic_logic_reconciliations": jd_reconciliations,
        },
        "candidate_profile": {
            "extracted_skills": all_extracted,
            "llm_extracted_skills": [
                item["skill"] for item in dedup_items.values() if item["extraction_source"] == "llm_extracted"
            ],
            "deterministically_recovered_skills": recovered_names,
            "resolved_evidence_map": resolved_evidence_map,
            "verified_skills": verified_skills,
            "unverified_skills": unverified_skills,
            "invalid_evidence_skills": invalid_evidence_skills,
            "skills_needing_review": skills_needing_review,
            "review_skill_names": review_skill_names,
            "taxonomy_policy": SKILL_TAXONOMY_POLICY,
            "taxonomy_breakdown": taxonomy_breakdown,
            "provenance_breakdown": provenance_buckets,
            "provenance_summary": provenance_summary,
            "verified_skill_provenance": verified_by_skill_provenance,
            "model_association_audit": model_association_audit,
        },
        "resume_sentences": sentences,
        "evidence_validation": evidence_validation,
        "skill_matching": matching_res,
        "invalid_sentence_references": invalid_sentence_refs,
        "invalid_sentence_reference_count": len(invalid_sentence_refs),
        "llm_wrong_sentence_association_count": llm_wrong_association_count,
        "wrong_sentence_association_count": resolved_wrong_assoc_count,
        "invalid_sentence_associations": len(invalid_sentence_refs) + resolved_wrong_assoc_count,
        "schema_error": False,
        "pipeline_status": "SUCCESS",
        "error": None,
    }



# ---------------------------------------------------------------------------
# Stage 2.4: Deterministic Evidence Association Resolver & Taxonomy Policy
# ---------------------------------------------------------------------------

from test_resume_evidence import STATUS_UNVERIFIED  # noqa: E402
from test_skill_matching import SKILL_ALIASES  # noqa: E402

SKILL_TAXONOMY_POLICY: Dict[str, str] = {
    "exact_canonical": (
        "Standalone canonical skill defined in CONTROLLED_CANONICAL_SKILLS; "
        "verified only for text mention with valid token-boundary sentence evidence (proficiency_verified=false)."
    ),
    "recognized_alias": (
        "Centralized exact alias in SKILL_ALIASES mapping unambiguously to a canonical skill "
        "(e.g. Postgres -> PostgreSQL, REST API -> REST APIs)."
    ),
    "subskill_or_service": (
        "Literal sub-service or sub-component belonging to a broader parent platform "
        "(e.g. EC2 -> AWS, S3 -> AWS). Validated for literal text presence without rejecting as "
        "hallucination or inferring broader parent proficiency."
    ),
    "unknown_or_ambiguous": (
        "Non-canonical descriptive phrase or out-of-vocabulary term; flagged REVIEW_REQUIRED "
        "without word-stripping or automatic acceptance."
    ),
}

# Explicit normalized subskill -> parent technology registry
SUBSKILL_PARENT_MAP: Dict[str, str] = {
    "ec2": "AWS",
    "s3": "AWS",
}


def _classify_skill_taxonomy(skill: str) -> Dict[str, Any]:
    """Classify an extracted skill strictly under the documented Skill Taxonomy Policy."""
    raw_lower = re.sub(r"\s+", " ", skill.strip().lower())
    canon_norm = normalize_skill(skill)

    if raw_lower in SKILL_ALIASES and canon_norm in _CONTROLLED_CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "recognized_alias",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": f"Recognized exact alias mapping {skill!r} -> {_CONTROLLED_CANONICAL_BY_NORM[canon_norm]!r}.",
        }

    if canon_norm in SUBSKILL_PARENT_MAP:
        return {
            "skill": skill,
            "taxonomy_class": "subskill_or_service",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM.get(canon_norm, skill),
            "parent_technology": SUBSKILL_PARENT_MAP[canon_norm],
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": (
                f"Literal subskill/service {skill!r} associated with broader platform "
                f"{SUBSKILL_PARENT_MAP[canon_norm]!r} (confirms literal mention only)."
            ),
        }

    if canon_norm in _CONTROLLED_CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "exact_canonical",
            "canonical_skill": _CONTROLLED_CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": "Exact match in controlled canonical skill vocabulary.",
        }

    atom_cls, _unused, atom_reason = _classify_skill_atomicity(skill)
    return {
        "skill": skill,
        "taxonomy_class": "unknown_or_ambiguous",
        "canonical_skill": None,
        "parent_technology": None,
        "accepted_for_evidence_resolution": False,
        "review_category": atom_cls.lower(),
        "reason": atom_reason,
    }


def _index_sentence_canonical_matches(
    sentences: List[Dict[str, Any]],
) -> Dict[str, Dict[str, List[str]]]:
    """Deterministically index all exact unmasked canonical + alias matches per sentence ID.

    Matches longest canonical surface forms first with interval masking so shorter sub-tokens
    inside distinct multi-word canonicals (e.g. 'Spring' inside 'Spring Boot') are not matched.
    Separate indices are returned for non-objective sentences vs objective sentences.
    """
    non_objective_ids_by_norm: Dict[str, List[str]] = {}
    objective_ids_by_norm: Dict[str, List[str]] = {}

    # Build surface form table ordered longest-first to mask multi-word terms accurately
    surface_entries: List[Tuple[str, str]] = []
    for canon in CONTROLLED_CANONICAL_SKILLS:
        surface_entries.append((canon.lower(), normalize_skill(canon)))
    for alias_low, target_norm in SKILL_ALIASES.items():
        if target_norm in _CONTROLLED_CANONICAL_BY_NORM:
            surface_entries.append((alias_low, target_norm))
    surface_entries.sort(key=lambda pair: len(pair[0]), reverse=True)

    for sent in sentences:
        sid = sent["id"]
        is_obj = sent["source_category"] == "objective"
        norm_sent = re.sub(r"\s+", " ", sent["text"].strip().lower())
        if not norm_sent:
            continue

        covered_spans: List[Tuple[int, int]] = []
        matched_here: Set[str] = set()
        for surface, canon_norm in surface_entries:
            escaped = re.sub(r"\\ ", r"\\s+", re.escape(surface))
            pattern = (
                r"(?:^|(?<=[\s(\[{\"\',;:]))"
                + escaped
                + r"(?=$|[\s,;:!?)\]}\"\']|\.(?![a-z0-9]))"
            )
            for match in re.finditer(pattern, norm_sent):
                span = (match.start(), match.end())
                overlaps = any(not (span[1] <= a or span[0] >= b) for a, b in covered_spans)
                if overlaps:
                    continue
                covered_spans.append(span)
                if canon_norm not in matched_here:
                    matched_here.add(canon_norm)
                    target_index = objective_ids_by_norm if is_obj else non_objective_ids_by_norm
                    target_index.setdefault(canon_norm, []).append(sid)

    return {
        "non_objective": non_objective_ids_by_norm,
        "objective": objective_ids_by_norm,
    }


def run_stage24_local_ai_job_matching_pipeline(
    resume_text: str,
    job_description_text: str,
    *,
    ollama_url: str = OLLAMA_GENERATE_URL,
    model: str = DEFAULT_OLLAMA_MODEL,
    timeout_seconds: float = 120.0,
    ollama_transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stage 2.4 pipeline: deterministic sentence association resolver + explicit taxonomy & provenance."""
    if not isinstance(resume_text, str) or not resume_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "resume_text must be a non-empty string.")
    if not isinstance(job_description_text, str) or not job_description_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "job_description_text must be a non-empty string.")
    if not isinstance(model, str) or not model.strip():
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "model must be a non-empty string.")
    if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "timeout_seconds must be greater than zero.")

    transport = ollama_transport or _default_ollama_transport

    try:
        sentences = split_resume_into_sentences(resume_text)
        sentences_by_id: Dict[str, Dict[str, Any]] = {s["id"]: s for s in sentences}
        canonical_index = _index_sentence_canonical_matches(sentences)
        non_obj_index = canonical_index["non_objective"]
        obj_index = canonical_index["objective"]

        job_raw = _invoke_ollama_json(
            _build_stage21_job_extraction_prompt(job_description_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        job_info = _validate_stage21_job_schema(job_raw, job_description_text)

        reconciled_req, reconciled_pref, jd_reconciliations = _reconcile_jd_logical_expressions(
            job_description_text,
            job_info["required_skills"],
            job_info["preferred_skills"],
        )

        cand_raw = _invoke_ollama_json(
            _build_stage23_resume_extraction_prompt(sentences),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        cand_items = _validate_grounded_candidate_schema(cand_raw)

        dedup_items: Dict[str, Dict[str, Any]] = {}
        for entry in cand_items:
            canon = normalize_skill(entry["skill"])
            if canon not in dedup_items:
                dedup_items[canon] = {
                    "skill": entry["skill"],
                    "evidence_sentence_ids": list(dict.fromkeys(entry["evidence_sentence_ids"])),
                    "llm_evidence_type": entry["evidence_type"],
                    "extraction_source": "llm_extracted",
                }
            else:
                merged = dedup_items[canon]["evidence_sentence_ids"] + entry["evidence_sentence_ids"]
                dedup_items[canon]["evidence_sentence_ids"] = list(dict.fromkeys(merged))

        # Recover explicit non-objective verbatim canonicals omitted completely by LLM
        recovered_skills = _recover_explicit_canonical_skills(sentences, set(dedup_items.keys()))
        recovered_names: List[str] = []
        for rec in recovered_skills:
            c_norm = normalize_skill(rec["skill"])
            dedup_items[c_norm] = {
                "skill": rec["skill"],
                "evidence_sentence_ids": [rec["sentence_id"]],
                "llm_evidence_type": rec["source_category"],
                "extraction_source": "deterministic_recovery",
            }
            recovered_names.append(rec["skill"])

        invalid_sentence_refs: List[Dict[str, str]] = []
        model_association_audit: List[Dict[str, Any]] = []
        llm_wrong_association_count = 0

        skills_for_validator: List[str] = []
        resolved_evidence_map: Dict[str, List[str]] = {}
        rejected_entries: List[Dict[str, Any]] = []
        skills_needing_review: List[Dict[str, Any]] = []
        resolved_ids_by_norm: Dict[str, List[str]] = {}
        taxonomy_by_norm: Dict[str, Dict[str, Any]] = {}
        extraction_source_by_norm: Dict[str, str] = {}
        aspirational_objective_skills: List[str] = []

        for canon, entry in dedup_items.items():
            skill = entry["skill"]
            cited_ids = entry["evidence_sentence_ids"]
            ext_src = entry["extraction_source"]
            extraction_source_by_norm[canon] = ext_src

            tax = _classify_skill_taxonomy(skill)
            taxonomy_by_norm[canon] = tax

            # Independently audit LLM-supplied sentence IDs (never blindly trusted)
            invalid_ids = [sid for sid in cited_ids if sid not in sentences_by_id]
            for bad_id in invalid_ids:
                invalid_sentence_refs.append({"skill": skill, "invalid_sentence_id": bad_id})

            if not tax["accepted_for_evidence_resolution"]:
                valid_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                review_entry = {
                    "skill": skill,
                    "taxonomy_class": tax["taxonomy_class"],
                    "review_category": tax["review_category"],
                    "evidence_sentence_ids": cited_ids,
                    "evidence_snippet": valid_texts,
                    "evidence_exists": bool(valid_texts) and not invalid_ids,
                    "verification_status": STATUS_REVIEW_REQUIRED,
                    "verification_reason": tax["reason"],
                    "extraction_source": ext_src,
                    "proficiency_verified": False,
                    "snippet_checks": [],
                }
                skills_needing_review.append(review_entry)
                rejected_entries.append(review_entry)
                continue

            # Deterministic search over ALL original sentences for verified token-boundary matches
            supporting_non_obj_ids = list(non_obj_index.get(canon, []))
            supporting_obj_ids = list(obj_index.get(canon, []))

            validated_llm_ids = [sid for sid in cited_ids if sid in supporting_non_obj_ids]
            rejected_llm_ids = [sid for sid in cited_ids if sid in sentences_by_id and sid not in supporting_non_obj_ids]
            llm_mismatch = (set(cited_ids) != set(supporting_non_obj_ids))
            if rejected_llm_ids or invalid_ids:
                llm_wrong_association_count += len(rejected_llm_ids)

            model_association_audit.append(
                {
                    "skill": skill,
                    "llm_cited_ids": cited_ids,
                    "validated_llm_ids": validated_llm_ids,
                    "rejected_llm_ids": rejected_llm_ids,
                    "invalid_llm_ids": invalid_ids,
                    "deterministically_resolved_ids": supporting_non_obj_ids,
                    "llm_association_exact": not llm_mismatch,
                    "deterministic_repaired": bool(supporting_non_obj_ids and llm_mismatch),
                }
            )

            if supporting_non_obj_ids:
                resolved_ids_by_norm[canon] = supporting_non_obj_ids
                skills_for_validator.append(skill)
                resolved_evidence_map[skill] = [sentences_by_id[sid]["text"] for sid in supporting_non_obj_ids]
            elif supporting_obj_ids:
                aspirational_objective_skills.append(skill)
                rejected_entries.append(
                    {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "evidence_sentence_ids": supporting_obj_ids,
                        "evidence_snippet": [sentences_by_id[sid]["text"] for sid in supporting_obj_ids],
                        "evidence_exists": True,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": (
                            "Skill appears only inside aspirational career objective sentence(s); "
                            "never classified as demonstrated experience or verified skill."
                        ),
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                )
            else:
                # Skill not present as a standalone canonical/alias token in any resume sentence
                cited_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                status = STATUS_INVALID_EVIDENCE if (rejected_llm_ids or invalid_ids) else STATUS_UNVERIFIED
                rejected_entries.append(
                    {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": cited_texts,
                        "evidence_exists": False,
                        "verification_status": status,
                        "verification_reason": (
                            f"No valid supporting evidence sentence found in original resume for {skill!r}."
                        ),
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                )

        evidence_res = validate_resume_evidence(resume_text, skills_for_validator, resolved_evidence_map)
        verified_skills: List[str] = evidence_res["verified_skills"]

        evidence_validation: List[Dict[str, Any]] = []
        provenance_buckets: Dict[str, List[str]] = {
            "work_experience": [],
            "internship": [],
            "project": [],
            "academic_project": [],
            "certification": [],
            "technical_skills": [],
            "summary": [],
            "explicit_mention": [],
        }
        verified_by_skill_provenance: Dict[str, List[str]] = {}
        taxonomy_breakdown: Dict[str, Any] = {
            "exact_canonical_skills": [],
            "recognized_alias_skills": [],
            "subskill_or_service_mentions": [],
            "unknown_or_ambiguous_terms": [r["skill"] for r in skills_needing_review],
        }
        resolved_wrong_assoc_count = 0

        for row in evidence_res["results"]:
            sk = row["skill"]
            canon = normalize_skill(sk)
            sids = resolved_ids_by_norm.get(canon, [])
            cats = list(dict.fromkeys(sentences_by_id[sid]["source_category"] for sid in sids))
            tax = taxonomy_by_norm[canon]

            enriched = dict(row)
            enriched["evidence_sentence_ids"] = sids
            enriched["source_categories"] = cats
            enriched["taxonomy_class"] = tax["taxonomy_class"]
            enriched["canonical_skill"] = tax["canonical_skill"]
            enriched["parent_technology"] = tax["parent_technology"]
            enriched["extraction_source"] = extraction_source_by_norm.get(canon, "llm_extracted")
            enriched["proficiency_verified"] = False
            evidence_validation.append(enriched)

            if row["verification_status"] == STATUS_VERIFIED:
                verified_by_skill_provenance[sk] = cats
                for cat in cats:
                    if cat in provenance_buckets and sk not in provenance_buckets[cat]:
                        provenance_buckets[cat].append(sk)
                t_cls = tax["taxonomy_class"]
                if t_cls == "exact_canonical":
                    taxonomy_breakdown["exact_canonical_skills"].append(sk)
                elif t_cls == "recognized_alias":
                    taxonomy_breakdown["recognized_alias_skills"].append(sk)
                elif t_cls == "subskill_or_service":
                    taxonomy_breakdown["subskill_or_service_mentions"].append(
                        {
                            "skill": sk,
                            "parent_technology": tax["parent_technology"],
                            "sentence_ids": sids,
                            "proficiency_verified": False,
                        }
                    )
            elif row["verification_status"] == STATUS_INVALID_EVIDENCE and row["evidence_exists"]:
                resolved_wrong_assoc_count += 1

        for rej in rejected_entries:
            evidence_validation.append(rej)

        unverified_skills = list(evidence_res["unverified_skills"]) + [
            r["skill"] for r in rejected_entries if r["verification_status"] == STATUS_UNVERIFIED
        ]
        invalid_evidence_skills = list(evidence_res["invalid_evidence_skills"]) + [
            r["skill"] for r in rejected_entries if r["verification_status"] == STATUS_INVALID_EVIDENCE
        ]
        review_skill_names = [r["skill"] for r in skills_needing_review]

        provenance_summary = {
            "demonstrated_work_experience": list(provenance_buckets["work_experience"]),
            "project_based_skills": list(provenance_buckets["project"]),
            "internship_experience": list(provenance_buckets["internship"]),
            "academic_project_experience": list(provenance_buckets["academic_project"]),
            "listed_technical_skills": list(
                dict.fromkeys(
                    provenance_buckets["technical_skills"]
                    + provenance_buckets["summary"]
                    + provenance_buckets["explicit_mention"]
                )
            ),
            "certification_evidence": list(provenance_buckets["certification"]),
            "aspirational_objectives": list(dict.fromkeys(aspirational_objective_skills)),
            "proficiency_verified": False,
        }

        matching_res = validate_skill_matching(
            required_skills=reconciled_req,
            preferred_skills=reconciled_pref,
            candidate_skills=verified_skills,
        )
    except PipelineError as exc:
        return _empty_stage21_result(exc.status, exc.message)
    except EvidenceValidationError as exc:
        return _empty_stage21_result("ERROR_EVIDENCE_VALIDATION", str(exc))
    except MalformedRequirementError as exc:
        return _empty_stage21_result("ERROR_INVALID_REQUIREMENT", str(exc))

    all_extracted = list(dict.fromkeys(item["skill"] for item in dedup_items.values()))

    return {
        "job_title": job_info["job_title"],
        "extracted_job_requirements": {
            "required_skills": reconciled_req,
            "preferred_skills": reconciled_pref,
            "experience_requirements": job_info["experience_requirements"],
            "education_requirements": job_info["education_requirements"],
            "responsibilities": job_info["responsibilities"],
            "filtered_ungrounded_requirements": job_info["filtered_ungrounded_requirements"],
            "requirements_needing_review": job_info["requirements_needing_review"],
            "deterministic_logic_reconciliations": jd_reconciliations,
        },
        "candidate_profile": {
            "extracted_skills": all_extracted,
            "llm_extracted_skills": [
                item["skill"] for item in dedup_items.values() if item["extraction_source"] == "llm_extracted"
            ],
            "deterministically_recovered_skills": recovered_names,
            "resolved_evidence_map": resolved_evidence_map,
            "verified_skills": verified_skills,
            "unverified_skills": unverified_skills,
            "invalid_evidence_skills": invalid_evidence_skills,
            "skills_needing_review": skills_needing_review,
            "review_skill_names": review_skill_names,
            "taxonomy_policy": SKILL_TAXONOMY_POLICY,
            "taxonomy_breakdown": taxonomy_breakdown,
            "provenance_breakdown": provenance_buckets,
            "provenance_summary": provenance_summary,
            "verified_skill_provenance": verified_by_skill_provenance,
            "model_association_audit": model_association_audit,
        },
        "resume_sentences": sentences,
        "evidence_validation": evidence_validation,
        "skill_matching": matching_res,
        "invalid_sentence_references": invalid_sentence_refs,
        "invalid_sentence_reference_count": len(invalid_sentence_refs),
        "llm_wrong_sentence_association_count": llm_wrong_association_count,
        "wrong_sentence_association_count": resolved_wrong_assoc_count,
        "invalid_sentence_associations": len(invalid_sentence_refs) + resolved_wrong_assoc_count,
        "schema_error": False,
        "pipeline_status": "SUCCESS",
        "error": None,
    }





# ---------------------------------------------------------------------------
# Stage 2.5.1: Multi-Domain Controlled Vocabulary, Unknown-Term AND/OR
# Preservation, & Safe REVIEW_REQUIRED Grounding
# ---------------------------------------------------------------------------

STAGE251_CANONICAL_SKILLS: Tuple[str, ...] = tuple(
    dict.fromkeys(
        list(CONTROLLED_CANONICAL_SKILLS)
        + [
            # Cybersecurity
            "SIEM",
            "Splunk",
            "IDS",
            "IPS",
            "Threat Intelligence",
            "OWASP",
            "Wireshark",
            "Nmap",
            "Burp Suite",
            "Metasploit",
            "NIST",
            "ISO 27001",
            "SOC 2",
            "IAM",
            "Zero Trust",
            "Incident Response",
            "Penetration Testing",
            # Data Science & Analytics
            "Pandas",
            "NumPy",
            "TensorFlow",
            "Scikit-learn",
            "XGBoost",
            "Spark",
            "Power BI",
            "Tableau",
            "dbt",
            "Snowflake",
            "MLflow",
            "Jupyter",
            # DevOps & Cloud
            "Ansible",
            "Helm",
            "ArgoCD",
            "Prometheus",
            "Grafana",
            "Jenkins",
            "GitHub Actions",
            "CloudFormation",
            # Software Engineering additions
            "gRPC",
            "RabbitMQ",
            "MongoDB",
            # Healthcare
            "Epic",
            "HL7",
            "FHIR",
            "ICD-10",
            "Clinical Trials",
            "Meditech",
            # Business & Product Delivery
            "Salesforce",
            "HubSpot",
            "CRM",
            "JIRA",
            "Agile",
            "Scrum",
            "Financial Modeling",
            "SAP",
            "Excel",
            "Stakeholder Management",
        ]
    )
)

_STAGE251_CANONICAL_BY_NORM: Dict[str, str] = {
    normalize_skill(skill): skill for skill in STAGE251_CANONICAL_SKILLS
}

_PROSE_STOP_TOKENS: Set[str] = {
    "a",
    "an",
    "the",
    "with",
    "for",
    "in",
    "of",
    "to",
    "on",
    "at",
    "by",
    "from",
    "years",
    "year",
    "experience",
    "degree",
    "bachelor",
    "master",
    "bonus",
    "plus",
    "preferred",
    "required",
    "skills",
    "skill",
    "knowledge",
    "ability",
    "understanding",
    "strong",
    "familiarity",
    "working",
}


def _looks_like_stage251_skill_operand(operand: str, known_jd_norms: Set[str]) -> bool:
    """Return True if an operand cleanly represents an atomic skill/tool rather than English prose."""
    cleaned = re.sub(r"\s+", " ", operand.strip())
    if not cleaned or len(cleaned) > 40:
        return False
    if not re.fullmatch(r"[A-Za-z0-9.+#\-/ ]+", cleaned):
        return False
    words = cleaned.split(" ")
    if len(words) > 4:
        return False
    if any(w.lower() in _PROSE_STOP_TOKENS for w in words):
        return False
    norm = normalize_skill(cleaned)
    return (norm in _STAGE251_CANONICAL_BY_NORM) or (norm in known_jd_norms)


def _extract_stage251_jd_logical_clauses(
    job_description_text: str,
    extracted_req: List[str],
    extracted_pref: List[str],
) -> List[Dict[str, Any]]:
    """Extract explicit multi-domain AND/OR clauses (including unseen terms & 3-way ORs)."""
    known_jd_norms: Set[str] = set()
    for expr in extracted_req + extracted_pref:
        for seg_part in re.split(r"\s+(?:and|or)\s+", expr, flags=re.IGNORECASE):
            part_clean = seg_part.strip(" ()")
            if part_clean:
                known_jd_norms.add(normalize_skill(part_clean))
        try:
            ast = parse_requirement(expr)
            for atom in _collect_ast_skill_atoms(ast):
                known_jd_norms.add(normalize_skill(atom.raw))
        except MalformedRequirementError:
            known_jd_norms.add(normalize_skill(expr))

    clauses: List[Dict[str, Any]] = []
    active_scope = "neutral"

    for raw_line in job_description_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if re.match(r"^(?:required|must\s+have|required\s+(?:skills|qualifications))\b", low):
            active_scope = "required"
        elif re.match(r"^(?:preferred|nice\s+to\s+have|preferred\s+(?:skills|qualifications))\b", low):
            active_scope = "preferred"

        body = (
            line.split(":", 1)[1].strip()
            if ":" in line
            and re.match(
                r"^(?:required|must\s+have|preferred|nice\s+to\s+have|required\s+(?:skills|qualifications)|preferred\s+(?:skills|qualifications))\s*:",
                low,
            )
            else line
        )

        for seg in re.split(r",(?:\s+|$)|;(?:\s+|$)|\.(?=\s+|$)", body):
            clause = seg.strip(" -*\t")
            if not clause:
                continue
            if normalize_skill(clause) in _STAGE251_CANONICAL_BY_NORM:
                continue
            if clause.lower() in {"research and development", "r&d"}:
                continue

            # Support multi-branch OR expressions: "A or B", "A or B or C"
            if re.search(r"\s+\bor\b\s+", clause, flags=re.IGNORECASE) and not re.search(
                r"\s+\band\b\s+", clause, flags=re.IGNORECASE
            ):
                raw_parts = [p.strip() for p in re.split(r"\s+\bor\b\s+", clause, flags=re.IGNORECASE) if p.strip()]
                if len(raw_parts) >= 2 and all(
                    _looks_like_stage251_skill_operand(p, known_jd_norms) for p in raw_parts
                ):
                    canon_parts = [_STAGE251_CANONICAL_BY_NORM.get(normalize_skill(p), p) for p in raw_parts]
                    expr = " OR ".join(canon_parts)
                    try:
                        parse_requirement(expr)
                    except MalformedRequirementError:
                        continue
                    clauses.append(
                        {
                            "op": "OR",
                            "operand_norms": [normalize_skill(cp) for cp in canon_parts],
                            "expression": expr,
                            "scope": active_scope,
                            "source_clause": clause,
                        }
                    )
                continue

            # Support explicit AND expressions: "A and B", "A and B and C"
            if re.search(r"\s+\band\b\s+", clause, flags=re.IGNORECASE) and not re.search(
                r"\s+\bor\b\s+", clause, flags=re.IGNORECASE
            ):
                raw_parts = [p.strip() for p in re.split(r"\s+\band\b\s+", clause, flags=re.IGNORECASE) if p.strip()]
                if len(raw_parts) >= 2 and all(
                    _looks_like_stage251_skill_operand(p, known_jd_norms) for p in raw_parts
                ):
                    canon_parts = [_STAGE251_CANONICAL_BY_NORM.get(normalize_skill(p), p) for p in raw_parts]
                    expr = " AND ".join(canon_parts)
                    try:
                        parse_requirement(expr)
                    except MalformedRequirementError:
                        continue
                    clauses.append(
                        {
                            "op": "AND",
                            "operand_norms": [normalize_skill(cp) for cp in canon_parts],
                            "expression": expr,
                            "scope": active_scope,
                            "source_clause": clause,
                        }
                    )

    return clauses


def _reconcile_stage251_jd_logical_expressions(
    job_description_text: str,
    required_skills: List[str],
    preferred_skills: List[str],
) -> Tuple[List[str], List[str], List[Dict[str, Any]]]:
    """Deterministically reconstruct flattened or branch-dropped AND/OR clauses across seen & unseen skills."""
    clauses = _extract_stage251_jd_logical_clauses(job_description_text, required_skills, preferred_skills)
    if not clauses:
        return list(required_skills), list(preferred_skills), []

    reconciliations: List[Dict[str, Any]] = []

    def _reconcile_one_list(items: List[str], scope_name: str, other_items: List[str]) -> List[str]:
        updated = list(items)
        other_norms = {normalize_skill(x) for x in other_items}

        for cl in clauses:
            if cl["scope"] not in (scope_name, "neutral"):
                continue
            op_norms: List[str] = cl["operand_norms"]
            expr = cl["expression"]
            src_low = re.sub(r"\s+", " ", cl["source_clause"].strip().lower())
            expr_low = re.sub(r"\s+", " ", expr.strip().lower())

            # Normalize lowercase 'or'/'and' in a combined string directly to canonical uppercase OR/AND
            normed_inline = False
            for idx_it, it in enumerate(updated):
                it_low = re.sub(r"\s+", " ", it.strip().lower())
                if it_low in (src_low, expr_low) and it != expr:
                    updated[idx_it] = expr
                    reconciliations.append({"scope": scope_name, "action": "normalized_operator_case", "result": expr})
                    normed_inline = True
                    break
            if normed_inline:
                continue

            # Skip if compound expression with matching AST already exists
            if any(
                it_low == expr_low and (" AND " in it or " OR " in it)
                for it in updated
                for it_low in [re.sub(r"\s+", " ", it.strip().lower())]
            ):
                continue

            if any(
                normalize_skill(it) == normalize_skill(expr) and (" AND " in it or " OR " in it)
                for it in updated
            ):
                continue

            item_norms = [normalize_skill(it) for it in updated]
            present = [opn for opn in op_norms if opn in item_norms]

            if cl["op"] == "OR":
                if len(present) >= 2:
                    first_idx = min(item_norms.index(opn) for opn in present)
                    updated[first_idx] = expr
                    present_set = set(op_norms)
                    updated = [
                        it
                        for idx, it in enumerate(updated)
                        if idx == first_idx or normalize_skill(it) not in present_set
                    ]
                    reconciliations.append({"scope": scope_name, "action": "collapsed_split_or", "result": expr})
                elif len(present) == 1 and all(
                    (opn == present[0]) or (opn not in other_norms) for opn in op_norms
                ):
                    idx_only = item_norms.index(present[0])
                    updated[idx_only] = expr
                    reconciliations.append({"scope": scope_name, "action": "restored_dropped_or_branch", "result": expr})

            elif cl["op"] == "AND":
                if len(present) == len(op_norms):
                    first_idx = min(item_norms.index(opn) for opn in op_norms)
                    updated[first_idx] = expr
                    op_set = set(op_norms)
                    updated = [
                        it
                        for idx, it in enumerate(updated)
                        if idx == first_idx or normalize_skill(it) not in op_set
                    ]
                    reconciliations.append({"scope": scope_name, "action": "merged_flattened_and", "result": expr})

        return updated

    new_req = _reconcile_one_list(required_skills, "required", preferred_skills)
    new_pref = _reconcile_one_list(preferred_skills, "preferred", new_req)
    return new_req, new_pref, reconciliations


def _build_stage251_job_extraction_prompt(job_description_text: str) -> str:
    """Prompt for multi-domain JD extraction preserving AND/OR requirements without prose pollution."""
    return (
        "Extract ONLY genuine explicit job title and skill requirements from the job description.\n"
        "Return ONLY a JSON object matching this exact schema (use [] for any empty list, NEVER null or a string):\n"
        "{\n"
        '  "job_title": "<string>",\n'
        '  "required_skills": ["<string>"],\n'
        '  "preferred_skills": ["<string>"],\n'
        '  "experience_requirements": [],\n'
        '  "education_requirements": [],\n'
        '  "responsibilities": []\n'
        "}\n"
        "Rules:\n"
        "- Every list field MUST be a JSON array of strings (use [] if none; never null).\n"
        "- Extract ONLY requirements actually written in the job description.\n"
        "- Preserve ALL logical AND / OR expressions as single items with UPPERCASE operators "
        "(e.g., '<SkillA> OR <SkillB>', '<SkillA> OR <SkillB> OR <SkillC>', '<SkillA> AND <SkillB>').\n"
        "- Extract comma-separated skills as separate atomic strings.\n"
        "- Do NOT copy perks, benefits, mission statements, or unrelated company text.\n\n"
        f"Job Description:\n{job_description_text}"
    )


def _build_stage251_resume_extraction_prompt(sentences: List[Dict[str, Any]]) -> str:
    """Domain-balanced prompt without concrete skill names that small models can echo."""
    numbered_block = "\n".join(
        f"{item['id']} [{item['source_category']}]: {item['text']}"
        for item in sentences
    )
    return (
        "Extract ONLY atomic skill, tool, technology, security, data, clinical, or business terms "
        "present verbatim in the non-objective resume sentences below.\n"
        "Return ONLY a JSON object matching this exact schema:\n"
        "{\n"
        '  "skills": [\n'
        "    {\n"
        '      "skill": "<exact atomic skill name>",\n'
        '      "evidence_sentence_ids": ["S0"],\n'
        '      "evidence_type": "work_experience | project | academic_project | internship | technical_skills | summary | certification"\n'
        "    }\n"
        "  ]\n"
        "}\n"
        "Strict Extraction Rules:\n"
        "- 'evidence_sentence_ids' MUST use the exact 'S#' prefix strings shown below (e.g., [\"S1\"], [\"S2\", \"S4\"]). NEVER output bare digits like [\"0\"] or [\"1\"].\n"
        "- Extract each distinct skill atomically rather than merging adjacent skills or adding trailing nouns "
        "(e.g., extract '<PlatformA>' and '<ToolB>' separately instead of '<PlatformA> <ToolB>', and drop generic suffixes like 'workflows', 'pipelines', 'frameworks', or 'policies').\n"
        "- SKIP any sentence labeled [objective] — future learning goals are NOT demonstrated candidate skills.\n"
        "- Cover EVERY domain equally (software, cybersecurity, data science, cloud, DevOps, healthcare, business).\n"
        "- NEVER invent skills or output skills absent from the cited S# sentence.\n\n"
        f"Categorized Resume Sentences:\n{numbered_block}"
    )


def _stage251_surface_entries() -> List[Tuple[str, str]]:
    """Build longest-first (surface_lower, canonical_norm) index across Stage 2.5.1 vocabulary + aliases."""
    entries: List[Tuple[str, str]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for canon in STAGE251_CANONICAL_SKILLS:
        pair = (canon.lower(), normalize_skill(canon))
        if pair not in seen_pairs:
            entries.append(pair)
            seen_pairs.add(pair)
    for alias_low, target_norm in SKILL_ALIASES.items():
        if target_norm in _STAGE251_CANONICAL_BY_NORM:
            pair = (alias_low, target_norm)
            if pair not in seen_pairs:
                entries.append(pair)
                seen_pairs.add(pair)
    entries.sort(key=lambda pair: len(pair[0]), reverse=True)
    return entries


def _index_stage251_sentence_canonical_matches(
    sentences: List[Dict[str, Any]],
) -> Dict[str, Dict[str, List[str]]]:
    """Deterministically index exact unmasked Stage 2.5.1 canonical + alias matches per sentence ID."""
    non_objective_ids_by_norm: Dict[str, List[str]] = {}
    objective_ids_by_norm: Dict[str, List[str]] = {}
    surface_entries = _stage251_surface_entries()

    for sent in sentences:
        sid = sent["id"]
        is_obj = sent["source_category"] == "objective"
        norm_sent = re.sub(r"\s+", " ", sent["text"].strip().lower())
        if not norm_sent:
            continue

        covered_spans: List[Tuple[int, int]] = []
        matched_here: Set[str] = set()
        for surface, canon_norm in surface_entries:
            escaped = re.sub(r"\\ ", r"\\s+", re.escape(surface))
            pattern = (
                r"(?:^|(?<=[\s(\[{\"\',;:]))"
                + escaped
                + r"(?=$|[\s,;:!?)\]}\"\']|\.(?![a-z0-9]))"
            )
            for match in re.finditer(pattern, norm_sent):
                span = (match.start(), match.end())
                if any(not (span[1] <= a or span[0] >= b) for a, b in covered_spans):
                    continue
                covered_spans.append(span)
                if canon_norm not in matched_here:
                    matched_here.add(canon_norm)
                    target = objective_ids_by_norm if is_obj else non_objective_ids_by_norm
                    target.setdefault(canon_norm, []).append(sid)

    return {
        "non_objective": non_objective_ids_by_norm,
        "objective": objective_ids_by_norm,
    }


def _recover_stage251_explicit_canonical_skills(
    sentences: List[Dict[str, Any]],
    already_seen_norm: Set[str],
) -> List[Dict[str, Any]]:
    """Deterministically recover explicit Stage 2.5.1 canonical + exact alias skills from non-objective lines."""
    recovered: List[Dict[str, Any]] = []
    seen = set(already_seen_norm)
    surface_entries = _stage251_surface_entries()

    for sent in sentences:
        if sent["source_category"] == "objective":
            continue
        norm_sent = re.sub(r"\s+", " ", sent["text"].strip().lower())
        if not norm_sent:
            continue

        covered_spans: List[Tuple[int, int]] = []
        for surface, c_norm in surface_entries:
            escaped = re.sub(r"\\ ", r"\\s+", re.escape(surface))
            pattern = (
                r"(?:^|(?<=[\s(\[{\"\',;:]))"
                + escaped
                + r"(?=$|[\s,;:!?)\]}\"\']|\.(?![a-z0-9]))"
            )
            match = re.search(pattern, norm_sent)
            if not match:
                continue
            span = (match.start(), match.end())
            if any(not (span[1] <= a or span[0] >= b) for a, b in covered_spans):
                continue
            covered_spans.append(span)
            if c_norm not in seen:
                seen.add(c_norm)
                canon_label = _STAGE251_CANONICAL_BY_NORM.get(c_norm, surface)
                recovered.append(
                    {
                        "skill": canon_label,
                        "sentence_id": sent["id"],
                        "sentence_text": sent["text"],
                        "source_category": sent["source_category"],
                    }
                )

    return recovered


def _classify_stage251_skill_taxonomy(skill: str) -> Dict[str, Any]:
    """Classify a candidate skill under Stage 2.5.1's expanded multi-domain taxonomy."""
    raw_lower = re.sub(r"\s+", " ", skill.strip().lower())
    canon_norm = normalize_skill(skill)

    if raw_lower in SKILL_ALIASES and canon_norm in _STAGE251_CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "recognized_alias",
            "canonical_skill": _STAGE251_CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": f"Recognized exact alias mapping {skill!r} -> {_STAGE251_CANONICAL_BY_NORM[canon_norm]!r}.",
        }

    if canon_norm in SUBSKILL_PARENT_MAP:
        return {
            "skill": skill,
            "taxonomy_class": "subskill_or_service",
            "canonical_skill": _STAGE251_CANONICAL_BY_NORM.get(canon_norm, skill),
            "parent_technology": SUBSKILL_PARENT_MAP[canon_norm],
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": (
                f"Literal subskill/service {skill!r} associated with broader platform "
                f"{SUBSKILL_PARENT_MAP[canon_norm]!r} (confirms literal mention only)."
            ),
        }

    if canon_norm in _STAGE251_CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "exact_canonical",
            "canonical_skill": _STAGE251_CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": "Exact match in Stage 2.5.1 multi-domain controlled canonical skill vocabulary.",
        }

    contained = [
        canon
        for canon in sorted(STAGE251_CANONICAL_SKILLS, key=len, reverse=True)
        if _evidence_supports_skill(skill, canon)
    ]
    if contained:
        return {
            "skill": skill,
            "taxonomy_class": "unknown_or_ambiguous",
            "canonical_skill": None,
            "parent_technology": None,
            "accepted_for_evidence_resolution": False,
            "review_category": "descriptive_phrase",
            "reason": (
                f"Descriptive phrase {skill!r} wraps canonical skill(s) {contained} with extra wording; "
                "flagged for review instead of stripping words automatically."
            ),
        }

    return {
        "skill": skill,
        "taxonomy_class": "unknown_or_ambiguous",
        "canonical_skill": None,
        "parent_technology": None,
        "accepted_for_evidence_resolution": False,
        "review_category": "unknown_phrase",
        "reason": f"Skill phrase {skill!r} is outside Stage 2.5.1 vocabulary; safely flagged REVIEW_REQUIRED if supported by non-objective evidence.",
    }


def run_stage251_local_ai_job_matching_pipeline(
    resume_text: str,
    job_description_text: str,
    *,
    ollama_url: str = OLLAMA_GENERATE_URL,
    model: str = DEFAULT_OLLAMA_MODEL,
    timeout_seconds: float = 120.0,
    ollama_transport: Optional[Callable[[str, Dict[str, Any], float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Stage 2.5.1 pipeline: multi-domain vocabulary + unseen AND/OR preservation + safe REVIEW_REQUIRED."""
    if not isinstance(resume_text, str) or not resume_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "resume_text must be a non-empty string.")
    if not isinstance(job_description_text, str) or not job_description_text.strip():
        return _empty_stage21_result("ERROR_EMPTY_INPUT", "job_description_text must be a non-empty string.")
    if not isinstance(model, str) or not model.strip():
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "model must be a non-empty string.")
    if not isinstance(timeout_seconds, (int, float)) or timeout_seconds <= 0:
        return _empty_stage21_result("ERROR_INVALID_CONFIG", "timeout_seconds must be greater than zero.")

    transport = ollama_transport or _default_ollama_transport

    try:
        sentences = split_resume_into_sentences(resume_text)
        sentences_by_id: Dict[str, Dict[str, Any]] = {s["id"]: s for s in sentences}
        canonical_index = _index_stage251_sentence_canonical_matches(sentences)
        non_obj_index = canonical_index["non_objective"]
        obj_index = canonical_index["objective"]

        job_raw = _invoke_ollama_json(
            _build_stage251_job_extraction_prompt(job_description_text),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        job_info = _validate_stage21_job_schema(job_raw, job_description_text)

        reconciled_req, reconciled_pref, jd_reconciliations = _reconcile_stage251_jd_logical_expressions(
            job_description_text,
            job_info["required_skills"],
            job_info["preferred_skills"],
        )

        cand_raw = _invoke_ollama_json(
            _build_stage251_resume_extraction_prompt(sentences),
            model=model,
            ollama_url=ollama_url,
            timeout_seconds=float(timeout_seconds),
            transport=transport,
        )
        cand_items = _validate_grounded_candidate_schema(cand_raw)

        dedup_items: Dict[str, Dict[str, Any]] = {}
        for entry in cand_items:
            canon = normalize_skill(entry["skill"])
            if canon not in dedup_items:
                dedup_items[canon] = {
                    "skill": entry["skill"],
                    "evidence_sentence_ids": list(dict.fromkeys(entry["evidence_sentence_ids"])),
                    "llm_evidence_type": entry["evidence_type"],
                    "extraction_source": "llm_extracted",
                }
            else:
                merged = dedup_items[canon]["evidence_sentence_ids"] + entry["evidence_sentence_ids"]
                dedup_items[canon]["evidence_sentence_ids"] = list(dict.fromkeys(merged))

        recovered_skills = _recover_stage251_explicit_canonical_skills(sentences, set(dedup_items.keys()))
        recovered_names: List[str] = []
        for rec in recovered_skills:
            c_norm = normalize_skill(rec["skill"])
            dedup_items[c_norm] = {
                "skill": rec["skill"],
                "evidence_sentence_ids": [rec["sentence_id"]],
                "llm_evidence_type": rec["source_category"],
                "extraction_source": "deterministic_recovery",
            }
            recovered_names.append(rec["skill"])

        invalid_sentence_refs: List[Dict[str, str]] = []
        model_association_audit: List[Dict[str, Any]] = []
        llm_wrong_association_count = 0

        skills_for_validator: List[str] = []
        resolved_evidence_map: Dict[str, List[str]] = {}
        rejected_entries: List[Dict[str, Any]] = []
        skills_needing_review: List[Dict[str, Any]] = []
        resolved_ids_by_norm: Dict[str, List[str]] = {}
        taxonomy_by_norm: Dict[str, Dict[str, Any]] = {}
        extraction_source_by_norm: Dict[str, str] = {}
        aspirational_objective_skills: List[str] = []

        for canon, entry in dedup_items.items():
            skill = entry["skill"]
            cited_ids = entry["evidence_sentence_ids"]
            ext_src = entry["extraction_source"]
            extraction_source_by_norm[canon] = ext_src

            tax = _classify_stage251_skill_taxonomy(skill)
            taxonomy_by_norm[canon] = tax

            invalid_ids = [sid for sid in cited_ids if sid not in sentences_by_id]
            for bad_id in invalid_ids:
                invalid_sentence_refs.append({"skill": skill, "invalid_sentence_id": bad_id})

            if not tax["accepted_for_evidence_resolution"]:
                # Safely verify unknown / descriptive phrases against original non-objective sentences
                unk_non_obj_ids = [
                    s["id"]
                    for s in sentences
                    if s["source_category"] != "objective" and _evidence_supports_skill(s["text"], skill)
                ]
                unk_obj_ids = [
                    s["id"]
                    for s in sentences
                    if s["source_category"] == "objective" and _evidence_supports_skill(s["text"], skill)
                ]
                rejected_llm_ids = [
                    sid for sid in cited_ids if sid in sentences_by_id and sid not in unk_non_obj_ids
                ]
                if rejected_llm_ids:
                    llm_wrong_association_count += len(rejected_llm_ids)

                if unk_non_obj_ids:
                    review_entry = {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "review_category": tax["review_category"],
                        "evidence_sentence_ids": unk_non_obj_ids,
                        "evidence_snippet": [sentences_by_id[sid]["text"] for sid in unk_non_obj_ids],
                        "source_categories": list(dict.fromkeys(sentences_by_id[sid]["source_category"] for sid in unk_non_obj_ids)),
                        "evidence_exists": True,
                        "verification_status": STATUS_REVIEW_REQUIRED,
                        "verification_reason": tax["reason"],
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                    skills_needing_review.append(review_entry)
                    rejected_entries.append(review_entry)
                elif unk_obj_ids:
                    aspirational_objective_skills.append(skill)
                    rejected_entries.append(
                        {
                            "skill": skill,
                            "taxonomy_class": tax["taxonomy_class"],
                            "evidence_sentence_ids": unk_obj_ids,
                            "evidence_snippet": [sentences_by_id[sid]["text"] for sid in unk_obj_ids],
                            "evidence_exists": True,
                            "verification_status": STATUS_INVALID_EVIDENCE,
                            "verification_reason": (
                                f"Unknown/unverified term {skill!r} appears only inside aspirational career objective sentence(s)."
                            ),
                            "extraction_source": ext_src,
                            "proficiency_verified": False,
                            "snippet_checks": [],
                        }
                    )
                else:
                    cited_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                    rejected_entries.append(
                        {
                            "skill": skill,
                            "taxonomy_class": tax["taxonomy_class"],
                            "evidence_sentence_ids": cited_ids,
                            "evidence_snippet": cited_texts,
                            "evidence_exists": False,
                            "verification_status": STATUS_INVALID_EVIDENCE if (rejected_llm_ids or invalid_ids) else STATUS_UNVERIFIED,
                            "verification_reason": f"No valid supporting evidence found in original resume for unknown/descriptive term {skill!r}.",
                            "extraction_source": ext_src,
                            "proficiency_verified": False,
                            "snippet_checks": [],
                        }
                    )
                continue

            supporting_non_obj_ids = list(non_obj_index.get(canon, []))
            supporting_obj_ids = list(obj_index.get(canon, []))

            validated_llm_ids = [sid for sid in cited_ids if sid in supporting_non_obj_ids]
            rejected_llm_ids = [sid for sid in cited_ids if sid in sentences_by_id and sid not in supporting_non_obj_ids]
            llm_mismatch = set(cited_ids) != set(supporting_non_obj_ids)
            if rejected_llm_ids or invalid_ids:
                llm_wrong_association_count += len(rejected_llm_ids)

            model_association_audit.append(
                {
                    "skill": skill,
                    "llm_cited_ids": cited_ids,
                    "validated_llm_ids": validated_llm_ids,
                    "rejected_llm_ids": rejected_llm_ids,
                    "invalid_llm_ids": invalid_ids,
                    "deterministically_resolved_ids": supporting_non_obj_ids,
                    "llm_association_exact": not llm_mismatch,
                    "deterministic_repaired": bool(supporting_non_obj_ids and llm_mismatch),
                }
            )

            if supporting_non_obj_ids:
                resolved_ids_by_norm[canon] = supporting_non_obj_ids
                skills_for_validator.append(skill)
                resolved_evidence_map[skill] = [sentences_by_id[sid]["text"] for sid in supporting_non_obj_ids]
            elif supporting_obj_ids:
                aspirational_objective_skills.append(skill)
                rejected_entries.append(
                    {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "evidence_sentence_ids": supporting_obj_ids,
                        "evidence_snippet": [sentences_by_id[sid]["text"] for sid in supporting_obj_ids],
                        "evidence_exists": True,
                        "verification_status": STATUS_INVALID_EVIDENCE,
                        "verification_reason": (
                            "Skill appears only inside aspirational career objective sentence(s); "
                            "never classified as demonstrated experience or verified skill."
                        ),
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                )
            else:
                cited_texts = [sentences_by_id[sid]["text"] for sid in cited_ids if sid in sentences_by_id]
                status = STATUS_INVALID_EVIDENCE if (rejected_llm_ids or invalid_ids) else STATUS_UNVERIFIED
                rejected_entries.append(
                    {
                        "skill": skill,
                        "taxonomy_class": tax["taxonomy_class"],
                        "evidence_sentence_ids": cited_ids,
                        "evidence_snippet": cited_texts,
                        "evidence_exists": False,
                        "verification_status": status,
                        "verification_reason": f"No valid supporting evidence sentence found in original resume for {skill!r}.",
                        "extraction_source": ext_src,
                        "proficiency_verified": False,
                        "snippet_checks": [],
                    }
                )

        evidence_res = validate_resume_evidence(resume_text, skills_for_validator, resolved_evidence_map)
        verified_skills: List[str] = evidence_res["verified_skills"]

        evidence_validation: List[Dict[str, Any]] = []
        provenance_buckets: Dict[str, List[str]] = {
            "work_experience": [],
            "internship": [],
            "project": [],
            "academic_project": [],
            "certification": [],
            "technical_skills": [],
            "summary": [],
            "explicit_mention": [],
        }
        verified_by_skill_provenance: Dict[str, List[str]] = {}
        taxonomy_breakdown: Dict[str, Any] = {
            "exact_canonical_skills": [],
            "recognized_alias_skills": [],
            "subskill_or_service_mentions": [],
            "unknown_or_ambiguous_terms": [r["skill"] for r in skills_needing_review],
        }
        resolved_wrong_assoc_count = 0

        for row in evidence_res["results"]:
            sk = row["skill"]
            canon = normalize_skill(sk)
            sids = resolved_ids_by_norm.get(canon, [])
            cats = list(dict.fromkeys(sentences_by_id[sid]["source_category"] for sid in sids))
            tax = taxonomy_by_norm[canon]

            enriched = dict(row)
            enriched["evidence_sentence_ids"] = sids
            enriched["source_categories"] = cats
            enriched["taxonomy_class"] = tax["taxonomy_class"]
            enriched["canonical_skill"] = tax["canonical_skill"]
            enriched["parent_technology"] = tax["parent_technology"]
            enriched["extraction_source"] = extraction_source_by_norm.get(canon, "llm_extracted")
            enriched["proficiency_verified"] = False
            evidence_validation.append(enriched)

            if row["verification_status"] == STATUS_VERIFIED:
                verified_by_skill_provenance[sk] = cats
                for cat in cats:
                    if cat in provenance_buckets and sk not in provenance_buckets[cat]:
                        provenance_buckets[cat].append(sk)
                t_cls = tax["taxonomy_class"]
                if t_cls == "exact_canonical":
                    taxonomy_breakdown["exact_canonical_skills"].append(sk)
                elif t_cls == "recognized_alias":
                    taxonomy_breakdown["recognized_alias_skills"].append(sk)
                elif t_cls == "subskill_or_service":
                    taxonomy_breakdown["subskill_or_service_mentions"].append(
                        {
                            "skill": sk,
                            "parent_technology": tax["parent_technology"],
                            "sentence_ids": sids,
                            "proficiency_verified": False,
                        }
                    )
            elif row["verification_status"] == STATUS_INVALID_EVIDENCE and row["evidence_exists"]:
                resolved_wrong_assoc_count += 1

        for rej in rejected_entries:
            evidence_validation.append(rej)

        unverified_skills = list(evidence_res["unverified_skills"]) + [
            r["skill"] for r in rejected_entries if r["verification_status"] == STATUS_UNVERIFIED
        ]
        invalid_evidence_skills = list(evidence_res["invalid_evidence_skills"]) + [
            r["skill"] for r in rejected_entries if r["verification_status"] == STATUS_INVALID_EVIDENCE
        ]
        review_skill_names = [r["skill"] for r in skills_needing_review]

        provenance_summary = {
            "demonstrated_work_experience": list(provenance_buckets["work_experience"]),
            "project_based_skills": list(provenance_buckets["project"]),
            "internship_experience": list(provenance_buckets["internship"]),
            "academic_project_experience": list(provenance_buckets["academic_project"]),
            "listed_technical_skills": list(
                dict.fromkeys(
                    provenance_buckets["technical_skills"]
                    + provenance_buckets["summary"]
                    + provenance_buckets["explicit_mention"]
                )
            ),
            "certification_evidence": list(provenance_buckets["certification"]),
            "aspirational_objectives": list(dict.fromkeys(aspirational_objective_skills)),
            "proficiency_verified": False,
        }

        matching_res = validate_skill_matching(
            required_skills=reconciled_req,
            preferred_skills=reconciled_pref,
            candidate_skills=verified_skills,
        )
    except PipelineError as exc:
        return _empty_stage21_result(exc.status, exc.message)
    except EvidenceValidationError as exc:
        return _empty_stage21_result("ERROR_EVIDENCE_VALIDATION", str(exc))
    except MalformedRequirementError as exc:
        return _empty_stage21_result("ERROR_INVALID_REQUIREMENT", str(exc))

    all_extracted = list(dict.fromkeys(item["skill"] for item in dedup_items.values()))

    return {
        "job_title": job_info["job_title"],
        "extracted_job_requirements": {
            "required_skills": reconciled_req,
            "preferred_skills": reconciled_pref,
            "experience_requirements": job_info["experience_requirements"],
            "education_requirements": job_info["education_requirements"],
            "responsibilities": job_info["responsibilities"],
            "filtered_ungrounded_requirements": job_info["filtered_ungrounded_requirements"],
            "requirements_needing_review": job_info["requirements_needing_review"],
            "deterministic_logic_reconciliations": jd_reconciliations,
        },
        "candidate_profile": {
            "extracted_skills": all_extracted,
            "llm_extracted_skills": [
                item["skill"] for item in dedup_items.values() if item["extraction_source"] == "llm_extracted"
            ],
            "deterministically_recovered_skills": recovered_names,
            "resolved_evidence_map": resolved_evidence_map,
            "verified_skills": verified_skills,
            "unverified_skills": unverified_skills,
            "invalid_evidence_skills": invalid_evidence_skills,
            "skills_needing_review": skills_needing_review,
            "review_skill_names": review_skill_names,
            "taxonomy_policy": SKILL_TAXONOMY_POLICY,
            "taxonomy_breakdown": taxonomy_breakdown,
            "provenance_breakdown": provenance_buckets,
            "provenance_summary": provenance_summary,
            "verified_skill_provenance": verified_by_skill_provenance,
            "model_association_audit": model_association_audit,
        },
        "resume_sentences": sentences,
        "evidence_validation": evidence_validation,
        "skill_matching": matching_res,
        "invalid_sentence_references": invalid_sentence_refs,
        "invalid_sentence_reference_count": len(invalid_sentence_refs),
        "llm_wrong_sentence_association_count": llm_wrong_association_count,
        "wrong_sentence_association_count": resolved_wrong_assoc_count,
        "invalid_sentence_associations": len(invalid_sentence_refs) + resolved_wrong_assoc_count,
        "schema_error": False,
        "pipeline_status": "SUCCESS",
        "error": None,
    }

def _check_ollama_model_available(
    model: str = DEFAULT_OLLAMA_MODEL,
    base_url: str = "http://localhost:11434",
    timeout_seconds: float = 3.0,
) -> Tuple[bool, str]:
    try:
        with urllib.request.urlopen(f"{base_url}/api/tags", timeout=timeout_seconds) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]
        if model in names:
            return True, f"Ollama reachable with model {model}"
        return False, f"Ollama reachable, but model {model!r} not found in installed models: {names}"
    except Exception as exc:
        return False, f"Ollama unavailable: {exc}"


if __name__ == "__main__":
    available, info = _check_ollama_model_available()
    print(f"[Ollama pre-check] {info}")
    if available:
        sample_resume = (
            "Software Engineer with experience building REST APIs using Python and FastAPI. "
            "Designed PostgreSQL database schemas and deployed Docker containers on AWS."
        )
        sample_jd = (
            "Senior Backend Engineer\n"
            "Required: Python, Django or FastAPI, PostgreSQL, Docker and AWS.\n"
            "Preferred: Kubernetes or Terraform, Redis."
        )
        out = run_local_ai_job_matching_pipeline(sample_resume, sample_jd, timeout_seconds=60.0)
        print(json.dumps(out, indent=2))
