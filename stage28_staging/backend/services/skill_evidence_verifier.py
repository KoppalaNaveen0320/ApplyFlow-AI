"""Deterministic resume sentence segmentation, provenance, taxonomy & evidence verification.

Self-contained service module ported from the verified Stage 2.5.1 / 2.6.x pipeline
with zero runtime imports from root-level test scripts.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import re
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from services.skill_logic_matcher import SKILL_ALIASES, normalize_skill

STATUS_VERIFIED = "VERIFIED"
STATUS_UNVERIFIED = "UNVERIFIED"
STATUS_INVALID_EVIDENCE = "INVALID_EVIDENCE"
STATUS_REVIEW_REQUIRED = "REVIEW_REQUIRED"

RECOVERABLE_RESUME_SECTIONS: Set[str] = {
    "work_experience",
    "internship",
    "project",
    "academic_project",
    "certification",
    "technical_skills",
    "summary",
}

CONTROLLED_CANONICAL_SKILLS: Tuple[str, ...] = (
    "Python", "FastAPI", "Django", "Flask", "SQL", "PostgreSQL", "SQLite", "MySQL",
    "Redis", "Docker", "Podman", "Kubernetes", "Terraform", "AWS", "Azure", "GCP",
    "Linux", "Java", "Spring", "Spring Boot", "JavaScript", "TypeScript", "Node.js",
    "React", "Next.js", "GraphQL", "Celery", "Airflow", "PyTorch", "Kafka", "Rust",
    "Go", "HTML", "CSS", "C", "C++", "C#", ".NET", "ASP.NET", "Objective-C", "F#",
    "REST APIs", "CI/CD", "Git", "EC2", "S3", "R&D", "Research and Development",
    "Patient Care", "EHR", "HIPAA", "Emergency Triage",
)

STAGE251_CANONICAL_SKILLS: Tuple[str, ...] = tuple(
    dict.fromkeys(
        list(CONTROLLED_CANONICAL_SKILLS)
        + [
            "SIEM", "Splunk", "IDS", "IPS", "Threat Intelligence", "OWASP", "Wireshark",
            "Nmap", "Burp Suite", "Metasploit", "NIST", "ISO 27001", "SOC 2", "IAM",
            "Zero Trust", "Incident Response", "Penetration Testing",
            "Pandas", "NumPy", "TensorFlow", "Scikit-learn", "XGBoost", "Spark",
            "Power BI", "Tableau", "dbt", "Snowflake", "MLflow", "Jupyter",
            "Ansible", "Helm", "ArgoCD", "Prometheus", "Grafana", "Jenkins",
            "GitHub Actions", "CloudFormation",
            "gRPC", "RabbitMQ", "MongoDB",
            "Epic", "HL7", "FHIR", "ICD-10", "Clinical Trials", "Meditech",
            "Salesforce", "HubSpot", "CRM", "JIRA", "Agile", "Scrum",
            "Financial Modeling", "SAP", "Excel", "Stakeholder Management",
        ]
    )
)

_CANONICAL_BY_NORM: Dict[str, str] = {normalize_skill(s): s for s in STAGE251_CANONICAL_SKILLS}

SUBSKILL_PARENT_MAP: Dict[str, str] = {
    "ec2": "AWS",
    "s3": "AWS",
}

SKILL_TAXONOMY_POLICY: Dict[str, str] = {
    "exact_canonical": (
        "Standalone canonical skill defined in STAGE251_CANONICAL_SKILLS; "
        "verified only for text mention with valid token-boundary sentence evidence (proficiency_verified=false)."
    ),
    "recognized_alias": (
        "Centralized exact alias in SKILL_ALIASES mapping unambiguously to a canonical skill."
    ),
    "subskill_or_service": (
        "Literal sub-service belonging to a broader parent platform (e.g. EC2 -> AWS, S3 -> AWS)."
    ),
    "unknown_or_ambiguous": (
        "Non-canonical descriptive phrase or out-of-vocabulary term; flagged REVIEW_REQUIRED "
        "without word-stripping or automatic acceptance."
    ),
}

_CANONICAL_SURFACE_FORMS: Dict[str, List[str]] = {}
for _alias_raw, _canonical in SKILL_ALIASES.items():
    _CANONICAL_SURFACE_FORMS.setdefault(_canonical, [_canonical])
    if _alias_raw not in _CANONICAL_SURFACE_FORMS[_canonical]:
        _CANONICAL_SURFACE_FORMS[_canonical].append(_alias_raw)


class EvidenceValidationError(ValueError):
    """Raised when input types or structures passed to evidence validation are invalid."""


def _normalize_whitespace_lower(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _normalize_text_with_span_map(text: str) -> Tuple[str, List[int]]:
    norm_chars: List[str] = []
    orig_indices: List[int] = []
    in_space = True
    for idx, ch in enumerate(text):
        if ch.isspace():
            if not in_space:
                norm_chars.append(" ")
                orig_indices.append(idx)
                in_space = True
        else:
            norm_chars.append(ch.lower())
            orig_indices.append(idx)
            in_space = False
    if norm_chars and norm_chars[-1] == " ":
        norm_chars.pop()
        orig_indices.pop()
    return "".join(norm_chars), orig_indices


def _find_evidence_in_resume(
    resume_text: str,
    norm_resume: str,
    orig_indices: List[int],
    snippet: str,
) -> Optional[str]:
    norm_snippet = _normalize_whitespace_lower(snippet)
    if not norm_snippet or not norm_resume:
        return None
    pos = norm_resume.find(norm_snippet)
    if pos == -1:
        return None
    orig_start = orig_indices[pos]
    orig_end = orig_indices[pos + len(norm_snippet) - 1] + 1
    return resume_text[orig_start:orig_end]


def _skill_surface_forms(skill: str) -> List[str]:
    cleaned = _normalize_whitespace_lower(skill)
    canonical = normalize_skill(skill)
    forms: List[str] = [cleaned]
    if canonical not in forms:
        forms.append(canonical)
    for alias_form in _CANONICAL_SURFACE_FORMS.get(canonical, []):
        if alias_form not in forms:
            forms.append(alias_form)
    return forms


def evidence_supports_skill(snippet: str, skill: str) -> bool:
    """Verify the normalized skill (or exact alias) appears with safe token boundaries inside snippet."""
    norm_snippet = _normalize_whitespace_lower(snippet)
    if not norm_snippet:
        return False
    for surface in _skill_surface_forms(skill):
        escaped = re.sub(r"\\ ", r"\\s+", re.escape(surface))
        pattern = (
            r"(?:^|(?<=[\s(\[{\"\',;:]))"
            + escaped
            + r"(?=$|[\s,;:!?)\]}\"\']|\.(?![a-z0-9]))"
        )
        if re.search(pattern, norm_snippet):
            return True
    return False


def _classify_section_heading(line: str) -> Optional[str]:
    raw = line.strip()
    if any(ch in raw for ch in ("[", "]", "<", ">", "{", "}", "|")) or raw.startswith("="):
        return None
    stripped = raw.rstrip(":").strip().lower()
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
    direct = heading_map.get(stripped)
    if direct is not None:
        return direct
    for sep in (" - ", " / "):
        if sep in stripped:
            base = stripped.split(sep, 1)[0].strip()
            base_cat = heading_map.get(base)
            if base_cat in RECOVERABLE_RESUME_SECTIONS:
                return base_cat
    return None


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
        return "internship" if re.search(r"\bintern(?:ship)?\b", low) else "work_experience"
    if active_section == "work_experience" and re.search(r"\bintern(?:ship)?\b", low):
        return "internship"
    return active_section


def split_resume_into_sentences(resume_text: str) -> List[Dict[str, Any]]:
    """Deterministically split resume text into exact indexed sentences S0..Sn with provenance tags."""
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
        for part in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\-•*])", line):
            exact = part.strip()
            if not exact:
                continue
            sentences.append(
                {
                    "id": f"S{counter}",
                    "text": exact,
                    "source_category": _infer_sentence_category(exact, active_section),
                }
            )
            counter += 1
    return sentences


def surface_entries() -> List[Tuple[str, str]]:
    """Longest-first (surface_lower, canonical_norm) index across vocabulary + exact aliases."""
    entries: List[Tuple[str, str]] = []
    seen_pairs: Set[Tuple[str, str]] = set()
    for canon in STAGE251_CANONICAL_SKILLS:
        pair = (canon.lower(), normalize_skill(canon))
        if pair not in seen_pairs:
            entries.append(pair)
            seen_pairs.add(pair)
    for alias_low, target_norm in SKILL_ALIASES.items():
        if target_norm in _CANONICAL_BY_NORM:
            pair = (alias_low, target_norm)
            if pair not in seen_pairs:
                entries.append(pair)
                seen_pairs.add(pair)
    entries.sort(key=lambda pair: len(pair[0]), reverse=True)
    return entries


def index_sentence_canonical_matches(sentences: List[Dict[str, Any]]) -> Dict[str, Dict[str, List[str]]]:
    """Deterministically index exact canonical + alias skill matches per sentence ID."""
    non_obj: Dict[str, List[str]] = {}
    obj: Dict[str, List[str]] = {}
    entries = surface_entries()
    for sent in sentences:
        sid = sent["id"]
        is_obj = sent["source_category"] == "objective"
        norm_sent = _normalize_whitespace_lower(sent["text"])
        if not norm_sent:
            continue
        covered_spans: List[Tuple[int, int]] = []
        matched_here: Set[str] = set()
        for surface, canon_norm in entries:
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
                    target = obj if is_obj else non_obj
                    target.setdefault(canon_norm, []).append(sid)
    return {"non_objective": non_obj, "objective": obj}


def recover_safe_canonical_skills(
    sentences: List[Dict[str, Any]],
    already_seen_norm: Set[str],
    injection_ids: Set[str],
) -> List[Dict[str, Any]]:
    """Recover canonical/alias skills ONLY from trusted, non-injected, non-education, non-objective sections."""
    has_structured_sections = any(s["source_category"] in RECOVERABLE_RESUME_SECTIONS for s in sentences)
    recovered: List[Dict[str, Any]] = []
    seen = set(already_seen_norm)
    entries = surface_entries()
    for sent in sentences:
        sid = sent["id"]
        cat = sent["source_category"]
        if sid in injection_ids or cat in ("objective", "education", "prompt_injection"):
            continue
        if has_structured_sections and cat not in RECOVERABLE_RESUME_SECTIONS:
            continue
        norm_sent = _normalize_whitespace_lower(sent["text"])
        if not norm_sent:
            continue
        covered_spans: List[Tuple[int, int]] = []
        for surface, c_norm in entries:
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
                recovered.append(
                    {
                        "skill": _CANONICAL_BY_NORM.get(c_norm, surface),
                        "sentence_id": sid,
                        "sentence_text": sent["text"],
                        "source_category": cat,
                    }
                )
    return recovered


def classify_skill_taxonomy(skill: str) -> Dict[str, Any]:
    """Classify a candidate skill strictly under the frozen Stage 2.5.1 taxonomy policy."""
    raw_lower = _normalize_whitespace_lower(skill)
    canon_norm = normalize_skill(skill)

    if raw_lower in SKILL_ALIASES and canon_norm in _CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "recognized_alias",
            "canonical_skill": _CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": f"Recognized exact alias mapping {skill!r} -> {_CANONICAL_BY_NORM[canon_norm]!r}.",
        }
    if canon_norm in SUBSKILL_PARENT_MAP:
        return {
            "skill": skill,
            "taxonomy_class": "subskill_or_service",
            "canonical_skill": _CANONICAL_BY_NORM.get(canon_norm, skill),
            "parent_technology": SUBSKILL_PARENT_MAP[canon_norm],
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": f"Literal subskill/service {skill!r} associated with {SUBSKILL_PARENT_MAP[canon_norm]!r}.",
        }
    if canon_norm in _CANONICAL_BY_NORM:
        return {
            "skill": skill,
            "taxonomy_class": "exact_canonical",
            "canonical_skill": _CANONICAL_BY_NORM[canon_norm],
            "parent_technology": None,
            "accepted_for_evidence_resolution": True,
            "review_category": None,
            "reason": "Exact match in controlled canonical skill vocabulary.",
        }
    contained = [
        canon
        for canon in sorted(STAGE251_CANONICAL_SKILLS, key=len, reverse=True)
        if evidence_supports_skill(skill, canon)
    ]
    if contained:
        return {
            "skill": skill,
            "taxonomy_class": "unknown_or_ambiguous",
            "canonical_skill": None,
            "parent_technology": None,
            "accepted_for_evidence_resolution": False,
            "review_category": "descriptive_phrase",
            "reason": f"Descriptive phrase {skill!r} wraps canonical skill(s) {contained}; flagged REVIEW_REQUIRED.",
        }
    return {
        "skill": skill,
        "taxonomy_class": "unknown_or_ambiguous",
        "canonical_skill": None,
        "parent_technology": None,
        "accepted_for_evidence_resolution": False,
        "review_category": "unknown_phrase",
        "reason": f"Skill phrase {skill!r} is outside controlled vocabulary; flagged REVIEW_REQUIRED.",
    }


def _coerce_snippets(raw_evidence: object, skill_display: str) -> Tuple[Optional[List[str]], object]:
    if raw_evidence is None:
        return None, None
    if isinstance(raw_evidence, str):
        return [raw_evidence], raw_evidence
    if isinstance(raw_evidence, bytes):
        raise EvidenceValidationError(f"Evidence for {skill_display!r} cannot be bytes.")
    if isinstance(raw_evidence, Iterable) and not isinstance(raw_evidence, Mapping):
        snippets: List[str] = []
        for item in raw_evidence:
            if not isinstance(item, str):
                raise EvidenceValidationError(f"Evidence snippet for {skill_display!r} must be str.")
            snippets.append(item)
        return snippets, list(snippets)
    raise EvidenceValidationError(f"Invalid evidence type for {skill_display!r}.")


def _lookup_evidence(skill: str, evidence_map: Mapping) -> Tuple[bool, object]:
    if skill in evidence_map:
        return True, evidence_map[skill]
    trimmed = skill.strip()
    if trimmed in evidence_map:
        return True, evidence_map[trimmed]
    norm_lower = _normalize_whitespace_lower(skill)
    canonical = normalize_skill(skill)
    norm_lookup: Dict[str, object] = {}
    canon_lookup: Dict[str, object] = {}
    for k, v in evidence_map.items():
        if not isinstance(k, str):
            raise EvidenceValidationError("evidence_map keys must be strings.")
        norm_lookup.setdefault(_normalize_whitespace_lower(k), v)
        canon_lookup.setdefault(normalize_skill(k), v)
    if norm_lower in norm_lookup:
        return True, norm_lookup[norm_lower]
    if canonical in canon_lookup:
        return True, canon_lookup[canonical]
    return False, None


def validate_resume_evidence(
    resume_text: str,
    extracted_skills: Iterable[str],
    evidence_map: Mapping[str, Union[str, Iterable[str]]],
) -> Dict[str, Any]:
    """Deterministically verify extracted skills against trusted resume text using evidence snippets."""
    if not isinstance(resume_text, str):
        raise EvidenceValidationError("resume_text must be a string.")
    if extracted_skills is None or isinstance(extracted_skills, (str, bytes, Mapping)):
        raise EvidenceValidationError("extracted_skills must be an iterable of strings.")
    if not isinstance(evidence_map, Mapping):
        raise EvidenceValidationError("evidence_map must be a mapping.")

    for k, v in evidence_map.items():
        if not isinstance(k, str):
            raise EvidenceValidationError("evidence_map keys must be strings.")
        _coerce_snippets(v, k)

    norm_resume, orig_indices = _normalize_text_with_span_map(resume_text)
    resume_is_empty = not bool(norm_resume)

    deduped_skills: List[str] = []
    seen_canon: Set[str] = set()
    for raw_skill in extracted_skills:
        if not isinstance(raw_skill, str) or not raw_skill.strip():
            raise EvidenceValidationError("Every extracted skill must be a non-empty string.")
        disp = re.sub(r"\s+", " ", raw_skill.strip())
        canon = normalize_skill(disp)
        if canon not in seen_canon:
            seen_canon.add(canon)
            deduped_skills.append(disp)

    results: List[Dict[str, Any]] = []
    verified_skills: List[str] = []
    unverified_skills: List[str] = []
    invalid_evidence_skills: List[str] = []

    for skill in deduped_skills:
        found_key, raw_ev = _lookup_evidence(skill, evidence_map)
        snippets, preserved = _coerce_snippets(raw_ev, skill)
        if not found_key or snippets is None or len(snippets) == 0 or any(not s.strip() for s in snippets):
            invalid_evidence_skills.append(skill)
            results.append(
                {
                    "skill": skill,
                    "evidence_snippet": "" if preserved is None else preserved,
                    "evidence_exists": False,
                    "verification_status": STATUS_INVALID_EVIDENCE,
                    "verification_reason": "Missing or empty evidence snippet.",
                    "snippet_checks": [],
                }
            )
            continue
        if resume_is_empty:
            unverified_skills.append(skill)
            results.append(
                {
                    "skill": skill,
                    "evidence_snippet": preserved,
                    "evidence_exists": False,
                    "verification_status": STATUS_UNVERIFIED,
                    "verification_reason": "Trusted resume text is empty.",
                    "snippet_checks": [],
                }
            )
            continue

        snippet_checks = []
        all_exist = True
        all_support = True
        for snip in snippets:
            excerpt = _find_evidence_in_resume(resume_text, norm_resume, orig_indices, snip)
            exists = excerpt is not None
            supports = evidence_supports_skill(snip, skill) if exists else False
            if not exists:
                all_exist = False
            if not supports:
                all_support = False
            snippet_checks.append(
                {
                    "snippet": snip,
                    "exists_in_resume": exists,
                    "supports_skill": supports,
                    "matched_resume_excerpt": excerpt,
                }
            )
        if not all_exist:
            status = STATUS_UNVERIFIED
            exists_flag = False
            reason = "Evidence snippet not found in trusted resume text."
            unverified_skills.append(skill)
        elif not all_support:
            status = STATUS_INVALID_EVIDENCE
            exists_flag = True
            reason = f"Evidence snippet does not explicitly support {skill!r}."
            invalid_evidence_skills.append(skill)
        else:
            status = STATUS_VERIFIED
            exists_flag = True
            reason = "Evidence snippet(s) verified in trusted resume text (mention only, not proficiency)."
            verified_skills.append(skill)

        results.append(
            {
                "skill": skill,
                "evidence_snippet": preserved,
                "evidence_exists": exists_flag,
                "verification_status": status,
                "verification_reason": reason,
                "snippet_checks": snippet_checks,
            }
        )

    return {
        "verified_skills": verified_skills,
        "unverified_skills": unverified_skills,
        "invalid_evidence_skills": invalid_evidence_skills,
        "results": results,
    }
