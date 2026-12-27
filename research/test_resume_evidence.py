"""Standalone deterministic Resume Evidence Validation Engine (Isolated Prototype).

Verifies whether LLM-extracted candidate skills are genuinely supported by verbatim
(whitespace/case-normalized) evidence snippets present in the original resume text.

Notes:
- Does NOT use an LLM for verification.
- Never invents evidence or infers missing skills.
- Confirms text presence in the resume only; does not equate mention with proficiency.
"""

from collections.abc import Iterable, Mapping
import json
import re
from typing import Any, Dict, List, Optional, Tuple, Union

from test_skill_matching import SKILL_ALIASES, normalize_skill


STATUS_VERIFIED = "VERIFIED"
STATUS_UNVERIFIED = "UNVERIFIED"
STATUS_INVALID_EVIDENCE = "INVALID_EVIDENCE"

# Reverse alias lookup: canonical skill -> all known exact normalized surface forms
_CANONICAL_SURFACE_FORMS: Dict[str, List[str]] = {}
for _alias_raw, _canonical in SKILL_ALIASES.items():
    _CANONICAL_SURFACE_FORMS.setdefault(_canonical, [_canonical])
    if _alias_raw not in _CANONICAL_SURFACE_FORMS[_canonical]:
        _CANONICAL_SURFACE_FORMS[_canonical].append(_alias_raw)


class EvidenceValidationError(ValueError):
    """Raised when input types or structures passed to resume evidence validation are invalid."""


def _normalize_text_with_span_map(text: str) -> Tuple[str, List[int]]:
    """Collapse whitespace and lowercase text while preserving a map back to original indices."""
    norm_chars: List[str] = []
    orig_indices: List[int] = []
    in_space = True  # strips leading whitespace automatically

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


def _normalize_whitespace_lower(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _find_evidence_in_resume(
    resume_text: str,
    norm_resume: str,
    orig_indices: List[int],
    snippet: str,
) -> Optional[str]:
    """Return the exact slice from original resume_text if normalized snippet exists, else None."""
    norm_snippet = _normalize_whitespace_lower(snippet)
    if not norm_snippet or not norm_resume:
        return None

    pos = norm_resume.find(norm_snippet)
    if pos == -1:
        return None

    orig_start = orig_indices[pos]
    end_norm_idx = pos + len(norm_snippet) - 1
    orig_end = orig_indices[end_norm_idx] + 1
    return resume_text[orig_start:orig_end]


def _skill_surface_forms(skill: str) -> List[str]:
    """Return exact lowercase surface forms (canonical + centralized exact aliases) for a skill."""
    cleaned = _normalize_whitespace_lower(skill)
    canonical = normalize_skill(skill)
    forms: List[str] = [cleaned]
    if canonical not in forms:
        forms.append(canonical)
    for alias_form in _CANONICAL_SURFACE_FORMS.get(canonical, []):
        if alias_form not in forms:
            forms.append(alias_form)
    return forms


def _evidence_supports_skill(snippet: str, skill: str) -> bool:
    """Verify the normalized skill (or exact alias) appears with safe token boundaries inside snippet.

    Explicitly prevents false positives on punctuation-sensitive or similar skill names:
    - 'C' will NOT match inside 'C++', 'C#', 'Objective-C', or 'CI/CD'
    - 'Java' will NOT match inside 'JavaScript'
    - 'SQL' will NOT match inside 'PostgreSQL' or 'MySQL'
    - '.NET' will NOT match inside 'ASP.NET'
    - 'Node' will NOT match inside 'Node.js'
    """
    norm_snippet = _normalize_whitespace_lower(snippet)
    if not norm_snippet:
        return False

    for surface in _skill_surface_forms(skill):
        # Escape regex special characters (C++, C#, .NET, Node.js, etc.)
        escaped = re.escape(surface)
        # Allow multi-word skill whitespace normalization
        escaped = re.sub(r"\\ ", r"\\s+", escaped)
        pattern = (
            r"(?:^|(?<=[\s(\[{\"\',;:]))"
            + escaped
            + r"(?=$|[\s,;:!?)\]}\"\']|\.(?![a-z0-9]))"
        )
        if re.search(pattern, norm_snippet):
            return True
    return False


def _coerce_snippets(raw_evidence: object, skill_display: str) -> Tuple[Optional[List[str]], object]:
    """Validate and normalize raw evidence into a list of snippet strings (or None if missing)."""
    if raw_evidence is None:
        return None, None
    if isinstance(raw_evidence, str):
        return [raw_evidence], raw_evidence
    if isinstance(raw_evidence, bytes):
        raise EvidenceValidationError(f"Evidence for skill {skill_display!r} must be str or sequence of str, not bytes.")
    if isinstance(raw_evidence, Iterable) and not isinstance(raw_evidence, Mapping):
        snippets: List[str] = []
        for item in raw_evidence:
            if not isinstance(item, str):
                raise EvidenceValidationError(
                    f"Every evidence snippet for skill {skill_display!r} must be a string, got {type(item).__name__}."
                )
            snippets.append(item)
        return snippets, list(snippets)
    raise EvidenceValidationError(
        f"Evidence for skill {skill_display!r} must be a string or iterable of strings, got {type(raw_evidence).__name__}."
    )


def _lookup_evidence(skill: str, evidence_map: Mapping) -> Tuple[bool, object]:
    """Lookup evidence by exact key first, then whitespace/case-normalized key, then canonical alias key."""
    if skill in evidence_map:
        return True, evidence_map[skill]

    trimmed = skill.strip()
    if trimmed in evidence_map:
        return True, evidence_map[trimmed]

    norm_lower = _normalize_whitespace_lower(skill)
    canonical = normalize_skill(skill)

    norm_lookup: Dict[str, object] = {}
    canonical_lookup: Dict[str, object] = {}
    for k, v in evidence_map.items():
        if not isinstance(k, str):
            raise EvidenceValidationError(f"evidence_map keys must be strings, got {type(k).__name__}.")
        k_low = _normalize_whitespace_lower(k)
        k_canon = normalize_skill(k)
        norm_lookup.setdefault(k_low, v)
        canonical_lookup.setdefault(k_canon, v)

    if norm_lower in norm_lookup:
        return True, norm_lookup[norm_lower]
    if canonical in canonical_lookup:
        return True, canonical_lookup[canonical]
    return False, None


def validate_resume_evidence(
    resume_text: str,
    extracted_skills: Iterable[str],
    evidence_map: Mapping[str, Union[str, Iterable[str]]],
) -> Dict[str, Any]:
    """Deterministically verify LLM-extracted skills against original resume text using evidence snippets."""
    if not isinstance(resume_text, str):
        raise EvidenceValidationError(f"resume_text must be a string, got {type(resume_text).__name__}.")
    if extracted_skills is None or isinstance(extracted_skills, (str, bytes, Mapping)) or not isinstance(
        extracted_skills, Iterable
    ):
        raise EvidenceValidationError("extracted_skills must be a non-string iterable of skill strings.")
    if not isinstance(evidence_map, Mapping):
        raise EvidenceValidationError(f"evidence_map must be a mapping, got {type(evidence_map).__name__}.")

    # Validate all keys and values in evidence_map upfront so invalid types fail cleanly
    for k, v in evidence_map.items():
        if not isinstance(k, str):
            raise EvidenceValidationError(f"evidence_map keys must be strings, got {type(k).__name__}.")
        _coerce_snippets(v, k)

    norm_resume, orig_indices = _normalize_text_with_span_map(resume_text)
    resume_is_empty = not bool(norm_resume)

    # Deduplicate extracted skills by normalized canonical form while preserving first seen display form
    deduped_skills: List[str] = []
    seen_canonical: set = set()
    for raw_skill in extracted_skills:
        if not isinstance(raw_skill, str):
            raise EvidenceValidationError(
                f"Every item in extracted_skills must be a string, got {type(raw_skill).__name__}."
            )
        display_skill = re.sub(r"\s+", " ", raw_skill.strip())
        if not display_skill:
            raise EvidenceValidationError("extracted_skills cannot contain empty or whitespace-only skill names.")
        canon = normalize_skill(display_skill)
        if canon not in seen_canonical:
            seen_canonical.add(canon)
            deduped_skills.append(display_skill)

    results: List[Dict[str, Any]] = []
    verified_skills: List[str] = []
    unverified_skills: List[str] = []
    invalid_evidence_skills: List[str] = []

    for skill in deduped_skills:
        found_key, raw_ev = _lookup_evidence(skill, evidence_map)
        snippets, preserved_evidence = _coerce_snippets(raw_ev, skill)

        if not found_key or snippets is None or len(snippets) == 0 or any(not s.strip() for s in snippets):
            status = STATUS_INVALID_EVIDENCE
            exists = False
            reason = (
                "Missing or empty evidence snippet; extracted skill cannot be verified without verbatim resume evidence."
            )
            snippet_checks: List[Dict[str, Any]] = []
            invalid_evidence_skills.append(skill)
            results.append(
                {
                    "skill": skill,
                    "evidence_snippet": "" if preserved_evidence is None else preserved_evidence,
                    "evidence_exists": exists,
                    "verification_status": status,
                    "verification_reason": reason,
                    "snippet_checks": snippet_checks,
                }
            )
            continue

        if resume_is_empty:
            status = STATUS_UNVERIFIED
            exists = False
            reason = "Original resume text is empty; cited evidence snippet does not exist in resume."
            snippet_checks = [
                {
                    "snippet": s,
                    "exists_in_resume": False,
                    "supports_skill": _evidence_supports_skill(s, skill),
                    "matched_resume_excerpt": None,
                }
                for s in snippets
            ]
            unverified_skills.append(skill)
            results.append(
                {
                    "skill": skill,
                    "evidence_snippet": preserved_evidence,
                    "evidence_exists": exists,
                    "verification_status": status,
                    "verification_reason": reason,
                    "snippet_checks": snippet_checks,
                }
            )
            continue

        snippet_checks = []
        all_exist = True
        all_support = True
        for snip in snippets:
            matched_excerpt = _find_evidence_in_resume(resume_text, norm_resume, orig_indices, snip)
            snip_exists = matched_excerpt is not None
            snip_supports = _evidence_supports_skill(snip, skill) if snip_exists else False
            if not snip_exists:
                all_exist = False
            if not snip_supports:
                all_support = False
            snippet_checks.append(
                {
                    "snippet": snip,
                    "exists_in_resume": snip_exists,
                    "supports_skill": snip_supports,
                    "matched_resume_excerpt": matched_excerpt,
                }
            )

        if not all_exist:
            status = STATUS_UNVERIFIED
            exists = False
            reason = (
                "Evidence snippet not found in original resume text; fabricated or unsupported evidence is rejected."
            )
            unverified_skills.append(skill)
        elif not all_support:
            status = STATUS_INVALID_EVIDENCE
            exists = True
            reason = (
                f"Evidence snippet exists in resume text, but does not explicitly support claimed skill {skill!r}."
            )
            invalid_evidence_skills.append(skill)
        else:
            status = STATUS_VERIFIED
            exists = True
            reason = (
                "Evidence snippet(s) verified in original resume text and explicitly mention the skill "
                "(confirms text presence only, not proficiency)."
            )
            verified_skills.append(skill)

        results.append(
            {
                "skill": skill,
                "evidence_snippet": preserved_evidence,
                "evidence_exists": exists,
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
        "summary": {
            "total_extracted_skills": len(results),
            "verified_count": len(verified_skills),
            "unverified_count": len(unverified_skills),
            "invalid_evidence_count": len(invalid_evidence_skills),
            "note": "Evidence verification confirms mention in original resume text only; it does not verify professional proficiency.",
        },
    }


def _run_prototype_demo() -> None:
    resume = "Developed REST APIs using Python and FastAPI. Designed PostgreSQL database schemas."
    llm_skills = ["Python", "FastAPI", "PostgreSQL", "AWS"]
    evidence = {
        "Python": "Developed REST APIs using Python",
        "FastAPI": "Developed REST APIs using Python and FastAPI",
        "PostgreSQL": "Designed PostgreSQL database schemas",
        "AWS": "Experienced in AWS cloud services",
    }
    output = validate_resume_evidence(resume, llm_skills, evidence)
    assert output["verified_skills"] == ["Python", "FastAPI", "PostgreSQL"]
    assert output["unverified_skills"] == ["AWS"]
    assert output["invalid_evidence_skills"] == []
    print("Resume Evidence Validation example passed!")
    print(json.dumps(output, indent=4))


if __name__ == "__main__":
    _run_prototype_demo()
