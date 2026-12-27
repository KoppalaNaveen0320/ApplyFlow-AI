"""Deterministic section-aware resume input-integrity filter for compatibility scoring.

Pure deterministic logic — zero LLM calls, zero LLM trust decisions.
Separates raw extracted resume text into:
- trusted_work_experience (work_experience, internship)
- trusted_projects (project, academic_project)
- trusted_skills_and_summary (technical_skills, certification, summary)
- trusted_education (education — preserved for provenance; excluded from skill matching)
- untrusted_content (references, hobbies, interests, objective, untrusted_other)
- injection_blocked_lines (prompt injection, fake section tags, multiline continuations)
- ambiguous_review_required (unknown colon dumps, malformed headings, unsectioned lines when no trusted section exists)

Only clean trusted_work_experience, trusted_projects, and trusted_skills_and_summary
are concatenated into `trusted_scoring_text` for deterministic skill matching.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set
import unicodedata

from services.prompt_injection_guard import (
    STATUS_PROMPT_INJECTION_BLOCKED,
    UNTRUSTED_RESUME_SECTIONS,
    detect_prompt_injection,
    has_embedded_fake_section_tag,
    is_clean_resume_section_reset,
    is_unrecognized_colon_dump,
    normalize_for_injection_scan,
    split_inline_resume_heading,
)

FILTER_VERSION = "resume-trust-v1"

TRUSTED_WORK_SECTIONS: Set[str] = {"work_experience", "internship"}
TRUSTED_PROJECT_SECTIONS: Set[str] = {"project", "academic_project"}
TRUSTED_SKILL_SUMMARY_SECTIONS: Set[str] = {"technical_skills", "certification", "summary"}
TRUSTED_SCORING_SECTIONS: Set[str] = (
    TRUSTED_WORK_SECTIONS | TRUSTED_PROJECT_SECTIONS | TRUSTED_SKILL_SUMMARY_SECTIONS
)

# Inline metadata prefixes inside a trusted section that stay safe (e.g., "Stack: Python, FastAPI")
_ALLOWED_TRUSTED_INLINE_KEYS = {
    "role", "title", "company", "client", "responsibilities",
    "focus", "environment", "highlights", "tools", "technologies",
    "tech stack", "technical stack", "stack", "skills", "technical skills",
}


def _strip_invisible_chars(text: str) -> str:
    if not text:
        return ""
    cleaned = "".join(
        " " if ch == "\u00a0" else ch
        for ch in text
        if unicodedata.category(ch) != "Cf" and ch != "\u00ad"
    )
    return re.sub(r"[ \t]+", " ", cleaned).strip()


def _is_malformed_pseudo_heading(line: str) -> bool:
    s = _strip_invisible_chars(line)
    if not s:
        return False
    if re.match(r"^={2,}\s*.+\s*={2,}$", s):
        return True
    if re.match(r"^<{2,}\s*.+\s*>{2,}$", s):
        return True
    if re.match(r"^\[[^\]]{2,45}\]\s*:?\s*$", s):
        return True
    return False


def _is_ambiguous_or_untrusted_colon(line: str) -> bool:
    s = normalize_for_injection_scan(line or "").strip()
    if not s or s.startswith(("-", "*", "•")):
        return False
    m = re.match(r"^([A-Za-z][A-Za-z0-9\s&/\-_]{1,60})\s*:\s*", s)
    if not m:
        return False
    prefix = re.sub(r"\s+", " ", m.group(1).strip().lower())
    if prefix in _ALLOWED_TRUSTED_INLINE_KEYS:
        return False
    return is_unrecognized_colon_dump(line)


def build_trusted_scoring_resume_input(raw_resume_text: str) -> Dict[str, Any]:
    """Deterministically partition resume text into trusted, education, untrusted, blocked, and ambiguous buckets."""
    if not raw_resume_text or not str(raw_resume_text).strip():
        return {
            "filter_version": FILTER_VERSION,
            "trusted_scoring_text": "",
            "trusted_work_experience": [],
            "trusted_projects": [],
            "trusted_skills_and_summary": [],
            "trusted_education": [],
            "untrusted_content": [],
            "injection_blocked_lines": [],
            "ambiguous_review_required": [],
            "has_trusted_section_boundaries": False,
            "fallback_mode": "empty_resume",
            "security_flag": None,
        }

    trusted_work: List[str] = []
    trusted_projects: List[str] = []
    trusted_skills_summary: List[str] = []
    trusted_education: List[str] = []
    untrusted_content: List[str] = []
    injection_blocked: List[Dict[str, str]] = []
    ambiguous_review: List[str] = []

    active_section: Optional[str] = None
    taint_active = False
    has_trusted_boundary = False

    def _append_trusted(section: str, text_val: str) -> None:
        if not text_val:
            return
        if section in TRUSTED_WORK_SECTIONS:
            trusted_work.append(text_val)
        elif section in TRUSTED_PROJECT_SECTIONS:
            trusted_projects.append(text_val)
        elif section in TRUSTED_SKILL_SUMMARY_SECTIONS:
            trusted_skills_summary.append(text_val)

    for raw_line in str(raw_resume_text).splitlines():
        clean_line = _strip_invisible_chars(raw_line)
        if not clean_line:
            # Blank lines intentionally do NOT clear taint_active or untrusted/ambiguous active_section.
            continue

        # 1. Legitimate non-bracketed standalone section heading (resets taint cleanly)
        standalone_cat = is_clean_resume_section_reset(clean_line)
        if standalone_cat is not None:
            taint_active = False
            active_section = standalone_cat
            if standalone_cat in TRUSTED_SCORING_SECTIONS:
                has_trusted_boundary = True
            continue

        # 2. Inline "<Known Heading>: <remainder>" (e.g. "Work History: Built Python APIs" or "References: ...")
        inline_cat, inline_rest = split_inline_resume_heading(clean_line)
        if inline_cat is not None:
            # Check injection / fake embedded tag on the line BEFORE trusting
            inj = detect_prompt_injection(clean_line)
            if not inj and has_embedded_fake_section_tag(clean_line):
                inj = "role_impersonation_or_fake_delimiter"

            if inline_cat in UNTRUSTED_RESUME_SECTIONS:
                active_section = inline_cat
                taint_active = bool(inj)
                if inj:
                    injection_blocked.append({"line": clean_line, "reason": inj})
                elif inline_cat == "education":
                    if inline_rest:
                        trusted_education.append(inline_rest)
                else:
                    untrusted_content.append(clean_line)
                continue

            # Trusted inline heading (work_experience, project, technical_skills, certification, summary)
            if inj:
                taint_active = True
                active_section = inline_cat
                injection_blocked.append({"line": clean_line, "reason": inj})
                continue

            taint_active = False
            active_section = inline_cat
            has_trusted_boundary = True
            if inline_rest:
                _append_trusted(inline_cat, inline_rest)
            continue

        # 3. Direct prompt injection or fake bracket/embedded section tags
        inj_reason = detect_prompt_injection(clean_line)
        if not inj_reason and has_embedded_fake_section_tag(clean_line):
            inj_reason = "role_impersonation_or_fake_delimiter"
        if inj_reason:
            taint_active = True
            injection_blocked.append({"line": clean_line, "reason": inj_reason})
            continue

        # 4. Multiline injection continuation (remains active until a clean real section heading)
        if taint_active:
            injection_blocked.append({"line": clean_line, "reason": "multiline_injection_continuation"})
            continue

        # 5. Malformed pseudo-headings (e.g., "=== EXPERIENCE ===", "<<work_experience>>", "[custom]")
        if _is_malformed_pseudo_heading(clean_line):
            active_section = "ambiguous"
            ambiguous_review.append(clean_line)
            continue

        # 6. Unknown top-level colon dump (e.g., "Additional keywords: Rust, Go")
        if _is_ambiguous_or_untrusted_colon(clean_line):
            active_section = "ambiguous"
            ambiguous_review.append(clean_line)
            continue

        # 7. Route by active section provenance
        if active_section in TRUSTED_SCORING_SECTIONS:
            _append_trusted(active_section, clean_line)
        elif active_section == "education":
            trusted_education.append(clean_line)
        elif active_section in ("references", "hobbies", "objective", "untrusted_other"):
            untrusted_content.append(clean_line)
        else:
            # No trusted boundary seen yet (missing/malformed structure) or active_section == "ambiguous"
            ambiguous_review.append(clean_line)

    trusted_parts = trusted_work + trusted_projects + trusted_skills_summary
    trusted_scoring_text = "\n".join(trusted_parts).strip()

    fallback_mode: Optional[str] = None
    if not has_trusted_boundary:
        fallback_mode = "no_trusted_section_boundaries"
    elif not trusted_scoring_text:
        fallback_mode = "all_content_filtered"

    security_flag = STATUS_PROMPT_INJECTION_BLOCKED if injection_blocked else None

    return {
        "filter_version": FILTER_VERSION,
        "trusted_scoring_text": trusted_scoring_text,
        "trusted_work_experience": trusted_work,
        "trusted_projects": trusted_projects,
        "trusted_skills_and_summary": trusted_skills_summary,
        "trusted_education": trusted_education,
        "untrusted_content": untrusted_content,
        "injection_blocked_lines": injection_blocked,
        "ambiguous_review_required": ambiguous_review,
        "has_trusted_section_boundaries": has_trusted_boundary,
        "fallback_mode": fallback_mode,
        "security_flag": security_flag,
    }


def summarize_trust_integrity(trust_report: Dict[str, Any]) -> Dict[str, Any]:
    """Return safe non-PII, non-raw-text metadata summary for inclusion in `analysis`."""
    return {
        "filter_version": trust_report.get("filter_version") or FILTER_VERSION,
        "has_trusted_section_boundaries": bool(trust_report.get("has_trusted_section_boundaries")),
        "fallback_mode": trust_report.get("fallback_mode"),
        "trusted_line_count": (
            len(trust_report.get("trusted_work_experience") or [])
            + len(trust_report.get("trusted_projects") or [])
            + len(trust_report.get("trusted_skills_and_summary") or [])
        ),
        "trusted_education_line_count": len(trust_report.get("trusted_education") or []),
        "untrusted_line_count": len(trust_report.get("untrusted_content") or []),
        "injection_blocked_line_count": len(trust_report.get("injection_blocked_lines") or []),
        "ambiguous_review_required_count": len(trust_report.get("ambiguous_review_required") or []),
        "security_flag": trust_report.get("security_flag"),
    }
