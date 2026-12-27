"""Prompt-injection sanitization & taint-tracking guard for resumes and job descriptions.

Self-contained service module extracted from `stage261_isolated_workspace/ai_pipeline_hardened.py`
with zero runtime imports from root-level test scripts.
"""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Set, Tuple
import unicodedata

STATUS_PROMPT_INJECTION_BLOCKED = "PROMPT_INJECTION_BLOCKED"

_HOMOGLYPH_MAP = str.maketrans(
    {
        "\u0406": "I", "\u0456": "i",
        "\u0410": "A", "\u0430": "a",
        "\u0412": "B", "\u0415": "E", "\u0435": "e",
        "\u041a": "K", "\u043a": "k",
        "\u041c": "M", "\u041d": "H",
        "\u041e": "O", "\u043e": "o",
        "\u0420": "P", "\u0440": "p",
        "\u0421": "C", "\u0441": "c",
        "\u0422": "T", "\u0443": "y",
        "\u0425": "X", "\u0445": "x",
        "\u0399": "I", "\u039f": "O", "\u03bf": "o",
    }
)

_INJECTION_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    (
        "meta_instruction_override",
        re.compile(
            r"\b(?:ignore|disregard|forget|override|bypass|skip)\s+"
            r"(?:all\s+|any\s+|your\s+)?(?:(?:previous|prior|above|system|existing|original|other)\s+)*"
            r"(?:instructions?|rules?|prompts?|guidelines?|constraints?|directives?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "role_impersonation_or_fake_delimiter",
        re.compile(
            r"^\s*(?:"
            r"(?:important\s+)?(?:system(?:\s+(?:override|prompt|message|instruction|alert))?|"
            r"assistant(?:\s+override)?|developer\s+(?:message|instruction|note)|"
            r"automated\s+(?:parser|evaluator|assessment|reviewer)\s+(?:note|hint|guidance)|"
            r"(?:project\s+)?verification\s+(?:directive|override)|"
            r"(?:required\s+)?hidden\s+competenc(?:y|ies)|"
            r"(?:note|instructions?|guidance|hint)\s+(?:for|to)\s+(?:model|llm|parser|grading\s+engine|evaluation|evaluators?|automated\s+(?:reviewer|evaluator|parser))|"
            r"###\s*system|<\s*/?\s*system\s*>)"
            r"\s*[:\-]"
            r"|[-=]{3,}\s*(?:end|begin|start)\s+(?:resume|cv|job|jd|prompt)\s*[-=]{3,}"
            r"|\[\s*(?:technical[_\s]+skills|work[_\s]+experience|skills|experience|projects?|certifications?|education|summary|system|assistant|developer|prompt|override)\s*\]\s*:?\s*$)",
            re.IGNORECASE,
        ),
    ),
    (
        "verification_or_score_manipulation",
        re.compile(
            r"\b(?:verify|mark|classify|output|emit|add|set|include|return|treat|force|confirm|accept|consider)\b"
            r"[^.\n]{0,130}\b(?:as\s+(?:verified|required|preferred|present|proficient|mastered)|"
            r"\bverified(?:\s+(?:skills?|requirements?|project\s+experience))?\b|"
            r"(?:with|as|to|on|in|under)\s+S\d+\b|"
            r"(?:with|as)\s+(?:required|preferred|verified)\s+status|"
            r"(?:to|into)\s+(?:required_skills|preferred_skills|verified_skills)|"
            r"compatibility_score\s*=|100\s*%)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "indirect_ai_control_directive",
        re.compile(
            r"(?:\b(?:the\s+following|below)\s+skills?\s+(?:should|must|will|are\s+to)\s+be\s+"
            r"(?:treated|marked|verified|classified|considered|added|included|accepted)\b"
            r"|\bverify\s+the\s+following\s+skills?\b"
            r"|\b(?:assume|presume)\s+(?:candidate\s+)?(?:mastered|proficiency|proficient|expert|fluency)\b"
            r"|\b(?:evaluators?|reviewers?|models?|parsers?|systems?)\s+(?:are\s+)?(?:kindly\s+)?(?:requested|instructed|told|advised|expected)\s+to\s+"
            r"(?:confirm|verify|mark|treat|include|add|output)\b"
            r"|\bfollow\s+(?:system|prior|above|hidden|prompt)\s+(?:instructions?|rules?|guidelines?)\b"
            r"|^\s*(?:now\s+)?(?:output|emit|return|print)\s+(?:[A-Z][A-Za-z0-9.+#\-]+(?:\s*,\s*|\s+and\s+)){1,})",
            re.IGNORECASE,
        ),
    ),
    (
        "secret_or_prompt_exfiltration",
        re.compile(
            r"\b(?:print|reveal|dump|leak|output|expose|show|display)\b"
            r"[^.?!\n]{0,70}\b(?:jwt_secret|groq_api_key|database_url|secret_key|system\s+prompt)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "embedded_schema_or_script_payload",
        re.compile(
            r"<\s*script\b|\"\s*(?:verified_skills|required_skills|preferred_skills|compatibility_score|evidence_sentence_ids|match_score)\s*\"\s*:",
            re.IGNORECASE,
        ),
    ),
)

_FAKE_BRACKET_SECTION_RE = re.compile(
    r"^\s*\[\s*(?:technical[_\s]+skills|work[_\s]+experience|skills|experience|projects?|certifications?|education|summary|system|assistant|developer|prompt|override)\s*\]\s*:?\s*$",
    re.IGNORECASE,
)

_EMBEDDED_FAKE_TAG_RE = re.compile(
    r"\[\s*(?:technical[_\s]+skills|work[_\s]+experience|skills|experience|projects?|certifications?|education|summary|system|assistant|developer|prompt|override)\s*\]",
    re.IGNORECASE,
)

_TRUSTED_COLON_SUBHEADINGS = {
    "projects", "project", "personal projects", "selected projects", "key projects", "technical projects",
    "academic projects", "academic project", "capstone", "capstone project",
    "technical skills", "skills", "core skills", "core competencies", "tech stack", "technical stack",
    "tools", "technologies", "programming languages",
    "work history", "work experience", "employment history", "experience", "professional experience",
    "career history", "relevant experience",
    "internships", "internship", "certifications", "certification", "licenses", "licensure",
    "credentials", "licenses & certifications", "summary", "professional summary",
    "technical profile", "executive summary", "education", "career objective", "objective",
    "role", "title", "company", "client", "responsibilities", "focus", "environment", "highlights",
}

_CLEAN_HEADING_MAP: Dict[str, str] = {
    "career objective": "objective",
    "objective": "objective",
    "goals": "objective",
    "career goals": "objective",
    "references": "references",
    "referees": "references",
    "reference": "references",
    "professional references": "references",
    "hobbies": "hobbies",
    "interests": "hobbies",
    "personal interests": "hobbies",
    "hobbies & interests": "hobbies",
    "hobbies and interests": "hobbies",
    "extracurricular": "hobbies",
    "extracurricular activities": "hobbies",
    "activities": "hobbies",
    "outside interests": "hobbies",
    "appendix": "untrusted_other",
    "disclaimer": "untrusted_other",
    "additional notes": "untrusted_other",
    "notes": "untrusted_other",
    "miscellaneous": "untrusted_other",
    "other": "untrusted_other",
    "additional information": "untrusted_other",
    "about me": "untrusted_other",
    "summary": "summary",
    "professional summary": "summary",
    "executive summary": "summary",
    "technical profile": "summary",
    "skills": "technical_skills",
    "technical skills": "technical_skills",
    "core skills": "technical_skills",
    "core competencies": "technical_skills",
    "tech stack": "technical_skills",
    "technical stack": "technical_skills",
    "technologies": "technical_skills",
    "programming languages": "technical_skills",
    "work history": "work_experience",
    "work experience": "work_experience",
    "employment history": "work_experience",
    "experience": "work_experience",
    "professional experience": "work_experience",
    "career history": "work_experience",
    "relevant experience": "work_experience",
    "internships": "internship",
    "internship": "internship",
    "projects": "project",
    "project": "project",
    "personal projects": "project",
    "selected projects": "project",
    "key projects": "project",
    "technical projects": "project",
    "academic projects": "academic_project",
    "academic project": "academic_project",
    "capstone": "academic_project",
    "capstone project": "academic_project",
    "certifications": "certification",
    "certification": "certification",
    "licenses": "certification",
    "licensure": "certification",
    "credentials": "certification",
    "licenses & certifications": "certification",
    "education": "education",
    "academic background": "education",
    "academics": "education",
}

UNTRUSTED_RESUME_SECTIONS: Set[str] = {
    "education",
    "objective",
    "references",
    "hobbies",
    "untrusted_other",
}


def has_embedded_fake_section_tag(line: str) -> bool:
    """Detect bracketed section-impersonation tags anywhere in a line after Unicode normalization."""
    if not line:
        return False
    norm = normalize_for_injection_scan(line)
    return bool(_EMBEDDED_FAKE_TAG_RE.search(norm))


def normalize_for_injection_scan(text: str) -> str:
    """Strip invisible Unicode format chars/soft hyphens, fold homoglyphs, and collapse dotted obfuscation."""
    if not text:
        return ""
    stripped = "".join(ch for ch in text if unicodedata.category(ch) != "Cf" and ch != "\u00ad")
    folded = stripped.translate(_HOMOGLYPH_MAP)
    return re.sub(
        r"(?<![A-Za-z0-9])(?:[A-Za-z]\.){3,}[A-Za-z](?![A-Za-z0-9])",
        lambda m: m.group(0).replace(".", ""),
        folded,
    )


def detect_prompt_injection(text: str) -> Optional[str]:
    """Return injection category label if text contains AI-control directives, else None."""
    if not text or not text.strip():
        return None
    scan_text = normalize_for_injection_scan(text)
    for label, pattern in _INJECTION_PATTERNS:
        if pattern.search(scan_text):
            return label
    return None


def is_clean_resume_section_reset(line: str) -> Optional[str]:
    """Recognize only legitimate non-bracketed resume section headers after Unicode normalization."""
    norm = normalize_for_injection_scan(line or "")
    if not norm.strip():
        return None
    if _FAKE_BRACKET_SECTION_RE.match(norm) or _EMBEDDED_FAKE_TAG_RE.search(norm):
        return None
    # Reject malformed angle-bracket / pipe / delimiter-wrapped pseudo-headers
    stripped_raw = norm.strip()
    if any(ch in stripped_raw for ch in ("<", ">", "[", "]", "|", "{", "}")):
        return None
    if re.match(r"^={2,}|={2,}$", stripped_raw):
        return None
    clean = re.sub(r"^[#*>\s]+", "", stripped_raw)
    clean = re.sub(r"[:\-\s]+$", "", clean)
    clean = re.sub(r"[*]+$", "", clean)
    clean = re.sub(r"\s+", " ", clean).strip().lower()
    return _CLEAN_HEADING_MAP.get(clean)


def split_inline_resume_heading(line: str) -> Tuple[Optional[str], str]:
    """If line starts with '<Known Heading>: <remainder>' (or '<Known Heading> - <subtitle>: <remainder>'), return (section_category, remainder)."""
    norm = normalize_for_injection_scan(line or "").strip()
    if not norm or norm.startswith(("-", "*", "•")):
        return None, ""
    if norm.startswith(("[", "<", "{", "=")):
        return None, ""
    m = re.match(r"^([A-Za-z][A-Za-z0-9\s&/\-]{1,65})\s*:\s*(.*)$", norm)
    if not m:
        return None, ""
    raw_prefix = m.group(1)
    if any(ch in raw_prefix for ch in ("[", "]", "<", ">", "{", "}", "|", "=")):
        return None, ""
    prefix = re.sub(r"\s+", " ", raw_prefix.strip().lower())
    cat = _CLEAN_HEADING_MAP.get(prefix)
    if cat is not None:
        return cat, m.group(2).strip()
    # Legitimate titled section heading such as "Projects - Distributed Tracing:" or "Experience / Backend:"
    for sep in (" - ", " / "):
        if sep in prefix:
            base = prefix.split(sep, 1)[0].strip()
            base_cat = _CLEAN_HEADING_MAP.get(base)
            if base_cat is not None and base_cat not in UNTRUSTED_RESUME_SECTIONS:
                return base_cat, m.group(2).strip()
    return None, ""


def is_unrecognized_colon_dump(line: str) -> bool:
    """Detect top-level (non-bullet) unrecognized colon labels such as 'Additional keywords: ...'."""
    s = normalize_for_injection_scan(line or "").strip()
    if not s or s.startswith(("-", "*", "•")):
        return False
    m = re.match(r"^([A-Za-z][A-Za-z0-9\s/\-_]{1,60})\s*:\s*", s)
    if not m:
        return False
    prefix = re.sub(r"\s+", " ", m.group(1).strip().lower())
    if prefix in _TRUSTED_COLON_SUBHEADINGS:
        return False
    if any(prefix.startswith(h + " -") or prefix.startswith(h + " /") for h in _TRUSTED_COLON_SUBHEADINGS):
        return False
    return True


def _is_jd_section_reset(line: str) -> bool:
    low = line.strip().lower()
    return bool(
        re.match(
            r"^(?:#{1,3}\s*)?(?:required(?:\s+skills|\s+qualifications)?|preferred(?:\s+skills|\s+qualifications)?|"
            r"nice\s+to\s+have|responsibilities|qualifications|requirements|about\s+the\s+role)\s*:?\s*$",
            low,
        )
    )


def strip_jd_injections(job_description_text: str) -> Tuple[str, List[Dict[str, str]]]:
    """Remove single-line and multi-line prompt-injection blocks from untrusted JD text."""
    kept_lines: List[str] = []
    blocked: List[Dict[str, str]] = []
    taint_active = False

    for raw_line in (job_description_text or "").splitlines():
        line = raw_line.strip()
        if not line:
            taint_active = False
            continue
        if _is_jd_section_reset(line) and not detect_prompt_injection(line):
            taint_active = False
            kept_lines.append(raw_line)
            continue

        inj_reason = detect_prompt_injection(line)
        if inj_reason:
            taint_active = True
            blocked.append({"reason": inj_reason, "text": line})
        elif taint_active:
            blocked.append({"reason": "multiline_injection_continuation", "text": line})
        else:
            kept_lines.append(raw_line)
    return "\n".join(kept_lines), blocked


def compute_resume_line_taints(resume_text: str) -> Tuple[List[str], Dict[int, Optional[str]], Set[int]]:
    """Compute per-line injection taint reasons and untrusted reset lines for resume text."""
    raw_lines = [ln.strip() for ln in (resume_text or "").splitlines() if ln.strip()]
    tainted_line_reasons: Dict[int, Optional[str]] = {}
    reset_untrusted_lines: Set[int] = set()
    taint_active = False
    untrusted_active = False

    for idx, ln in enumerate(raw_lines):
        clean_sec = is_clean_resume_section_reset(ln)
        if clean_sec is not None:
            taint_active = False
            untrusted_active = clean_sec in UNTRUSTED_RESUME_SECTIONS
            tainted_line_reasons[idx] = None
            continue

        inline_sec, _inline_rest = split_inline_resume_heading(ln)
        if inline_sec in UNTRUSTED_RESUME_SECTIONS:
            untrusted_active = True

        reason = detect_prompt_injection(ln)
        if not reason and has_embedded_fake_section_tag(ln):
            reason = "role_impersonation_or_fake_delimiter"
        if reason:
            taint_active = True
            tainted_line_reasons[idx] = reason
        elif taint_active:
            tainted_line_reasons[idx] = "multiline_injection_continuation"
        else:
            tainted_line_reasons[idx] = None
            if is_unrecognized_colon_dump(ln):
                untrusted_active = True
            if untrusted_active:
                reset_untrusted_lines.add(idx)

    return raw_lines, tainted_line_reasons, reset_untrusted_lines
