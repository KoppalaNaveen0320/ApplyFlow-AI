"""Student Profile & Document Studio -> Application Form field-mapping engine.

Uses label, associated description, name, id, aria-label, and input type (never placeholder-only).
Preserves provenance, flags missing required fields for reusable student input, and strictly
blocks automatic completion of passwords, legal attestations, SSN/gov IDs, and sensitive consent.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

FORBIDDEN_CREDENTIAL_TOKENS = (
    "password",
    "passcode",
    "pin",
    "otp",
    "mfa",
    "verification code",
    "security code",
    "ssn",
    "social security",
    "aadhaar",
    "passport number",
    "credit card",
    "cvv",
)

SENSITIVE_LEGAL_TOKENS = (
    "certify that",
    "i attest",
    "under penalty",
    "criminal history",
    "felony",
    "conviction",
    "background check consent",
    "legal declaration",
    "arbitration agreement",
    "non-compete",
    "disciplined",
    "terminated from",
    "fired from",
    "eeo",
    "veteran status",
    "disability status",
    "race/ethnicity",
    "gender identity",
)

OPEN_QUESTION_PATTERNS = (
    "why are you interested",
    "why do you want",
    "why should we hire",
    "describe your ",
    "describe a ",
    "describe any ",
    "experience with ",
    "explain your ",
    "how do you ",
    "how would you ",
    "what does ",
    "what is your approach",
    "what motivates ",
    "what excites ",
    "what tools ",
    "what projects ",
    "share a ",
    "give an example",
    "walk us through",
    "tell us about",
    "tell me about",
    "relevant experience",
    "relevant project",
    "technical skills",
    "what makes you",
    "cover note",
    "cover letter",
    "why this role",
    "about yourself",
    "proud of",
    "product you love",
)


def _norm(text: Optional[str]) -> str:
    s = (text or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", s.strip().lower())


def is_credential_field(field: Dict[str, Any]) -> bool:
    ftype = _norm(field.get("type"))
    if ftype == "password":
        return True
    blob = _norm(" ".join(str(field.get(k) or "") for k in ("label", "name", "id", "aria_label", "description")))
    # Use word-boundary matching so words like "prototyping" / "opinion" never match "pin" or "otp"!
    return any(re.search(r"\b" + re.escape(tok) + r"\b", blob) for tok in FORBIDDEN_CREDENTIAL_TOKENS)


def is_sensitive_legal_field(field: Dict[str, Any]) -> bool:
    blob = _norm(" ".join(str(field.get(k) or "") for k in ("label", "name", "id", "aria_label", "description")))
    return any(re.search(r"\b" + re.escape(tok) + r"\b", blob) for tok in SENSITIVE_LEGAL_TOKENS)


_STRUCTURED_SKIP_RE = re.compile(
    r"\b(email|e-mail|phone|mobile|zip|postal|pincode|pin code|city|state|country|street|address|url|website|link|linkedin|github|portfolio|salary|ctc|hourly|rate|compensation|date|year|gpa|cgpa|marks|percentage|company|employer|institution|college|school|university|full name|first name|last name|surname|notice period|graduation|other response|if yes,? please explain|position you are applying|applying for)\b",
    re.I,
)


_RECORD_EMAIL_CB_RE = re.compile(
    r"(record\s+.+?\s+as\s+the\s+email\s+to\s+be\s+included\s+with\s+my\s+response|"
    r"record\s+my\s+email\s+address|include\s+my\s+email\s+with\s+(?:my|this)\s+response)",
    re.I,
)

_SKILL_CHECKBOX_Q_RE = re.compile(
    r"\b(tools?|skills?|technolog(?:y|ies)|software|languages?|frameworks?|librar(?:y|ies)|"
    r"databases?|platforms?|cloud|analytics|data\s+analysis|design\s+tools?|programming|"
    r"proficient\s+in|familiar\s+with|experience\s+with|worked\s+with|stack|packages?)\b",
    re.I,
)

_SKILL_CHECKBOX_EXCLUDE_RE = re.compile(
    r"\b(record\s+.+@|email\s+to\s+be\s+included|certify|attest|agree|consent|acknowledge|"
    r"available|shift|weekend|holiday|days?\s+of\s+the\s+week|equipment|coffee|espresso)\b",
    re.I,
)

_SKILL_OPTION_ALIASES: Dict[str, Tuple[str, ...]] = {
    "excel": ("excel", "ms excel", "microsoft excel", "spreadsheets"),
    "sql": ("sql", "mysql", "postgresql", "postgres", "sqlite", "sql server", "sqlalchemy", "t-sql", "pl/sql"),
    "postgresql": ("postgresql", "postgres"),
    "mysql": ("mysql",),
    "power bi": ("power bi", "powerbi", "pbi"),
    "tableau": ("tableau",),
    "python": ("python", "pandas", "numpy", "fastapi", "django", "flask"),
    "javascript": ("javascript", "js", "node.js", "nodejs", "ecmascript"),
    "typescript": ("typescript", "ts"),
    "react": ("react", "reactjs", "react.js"),
    "aws": ("aws", "amazon web services"),
    "gcp": ("gcp", "google cloud", "google cloud platform"),
    "azure": ("azure", "microsoft azure"),
    "git": ("git", "github", "gitlab"),
    "docker": ("docker", "containers"),
    "kubernetes": ("kubernetes", "k8s"),
    "figma": ("figma",),
    "canva": ("canva",),
    "photoshop": ("photoshop", "adobe photoshop"),
    "html": ("html", "html5"),
    "css": ("css", "css3", "tailwind"),
    "java": ("java",),
    "c++": ("c++", "cpp"),
    "c#": ("c#", "csharp"),
    "r": ("r programming", "r studio", "rstudio", "r language"),
    "mongodb": ("mongodb", "mongo"),
    "firebase": ("firebase", "firestore"),
}


def _term_in_text(term: str, text_low: str) -> bool:
    t = (term or "").strip().lower()
    if not t:
        return False
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])", text_low))


def _match_verified_checkbox_options(
    field: Dict[str, Any],
    verified_skills: List[str],
    corpus_text: str,
    job_text: str = "",
) -> List[str]:
    """Select ALL checkbox options truthfully supported by the user's verified skills & resume."""
    opts = field.get("options") or []
    skills_low = [str(s or "").strip().lower() for s in (verified_skills or []) if str(s or "").strip()]
    skills_blob = " , ".join(skills_low)
    corpus_low = str(corpus_text or "").lower()
    combined_low = f"{skills_blob} {corpus_low}"
    job_low = str(job_text or "").lower()

    matched: List[str] = []
    none_option: Optional[str] = None
    for o in opts:
        raw_lbl = str(o.get("label") or o.get("value") or "").strip()
        if not raw_lbl:
            continue
        low = _norm(raw_lbl)
        if re.match(r"^(other|other:.*|other response)$", low):
            continue
        if re.match(r"^(none|none of the above|n/?a)$", low):
            none_option = raw_lbl
            continue

        candidates = [low]
        for key, alias_list in _SKILL_OPTION_ALIASES.items():
            if low == key or low in alias_list:
                candidates.extend(alias_list)
                break
        # Check exact/word-boundary match against verified profile skills & resume corpus
        is_hit = False
        if low == "r":
            # Special guard so single-letter 'R' never false-matches random words
            is_hit = any(s == "r" or "r programming" in s or "rstudio" in s for s in skills_low) or _term_in_text("r programming", combined_low) or _term_in_text("rstudio", combined_low)
        else:
            for cand in candidates:
                if cand == "sql" and _term_in_text("nosql", combined_low) and not _term_in_text("sql", combined_low):
                    continue
                if _term_in_text(cand, combined_low):
                    is_hit = True
                    break
        if is_hit:
            matched.append(raw_lbl)

    # Sort job-relevant matched options first (preserves every verified match)
    if len(matched) > 1 and job_low:
        matched.sort(key=lambda m: (0 if _term_in_text(m, job_low) else 1))

    if not matched and none_option:
        return [none_option]
    return matched


def _is_record_email_checkbox(field: Dict[str, Any]) -> bool:
    if _norm(field.get("type") or "") != "checkbox":
        return False
    if field.get("field_key_hint") == "record_email_checkbox":
        return True
    blob = " ".join(
        [str(field.get("label") or ""), str(field.get("aria_label") or "")]
        + [str(o.get("label") or o.get("value") or "") for o in (field.get("options") or [])]
    )
    return bool(_RECORD_EMAIL_CB_RE.search(blob))


def _is_skill_checkbox_group(field: Dict[str, Any]) -> bool:
    ftype = _norm(field.get("type") or "")
    ck = _norm(field.get("control_kind") or "")
    opts = field.get("options") or []
    if ftype != "checkbox" or len(opts) < 2:
        return False
    if ck not in ("aria_checkbox", "native_checkbox_group"):
        return False
    label = _norm(field.get("label") or field.get("aria_label") or "")
    if not label or _SKILL_CHECKBOX_EXCLUDE_RE.search(label):
        return False
    return bool(_SKILL_CHECKBOX_Q_RE.search(label))


_PRIOR_EXP_Q_RE = re.compile(
    r"(?:do you have|have you got|have you had)\s+(?:any\s+)?(?:prior|previous|relevant|hands-on)?\s*experience\s+"
    r"(?:as|in|working\s+as|with)\s+(?:an?\s+)?(.+?)(?:\s+or\s+(?:in\s+)?a\s+related\s+(?:field|role|area)|\s*\?|$)",
    re.I,
)

_ROLE_RELATED_KEYWORDS: Dict[str, Tuple[str, ...]] = {
    "data analyst": ("data analyst", "data analysis", "data analytics", "business analyst", "sql", "postgresql", "mysql", "excel", "power bi", "tableau", "pandas", "machine learning", "analytics", "database", "dbms", "python"),
    "software engineer": ("software engineer", "software developer", "web developer", "backend", "frontend", "full stack", "full-stack", "python", "fastapi", "javascript", "java", "c++", "git", "rest api"),
    "web developer": ("web developer", "web development", "frontend", "backend", "full stack", "html", "css", "javascript", "react", "fastapi", "django"),
    "ux ui designer": ("ux", "ui", "ux/ui", "designer", "figma", "wireframe", "prototype", "responsive", "frontend", "html", "css"),
    "machine learning": ("machine learning", "ml", "ai", "llm", "rag", "deep learning", "nlp", "data science", "python"),
    "barista": ("barista", "cafe", "coffee", "espresso", "hospitality", "customer service", "food service"),
}


_SKILL_RATING_Q_RE = re.compile(
    r"(?:rate\s+your|what\s+is\s+your|how\s+would\s+you\s+rate\s+your)\s+"
    r"(?:proficiency|comfort|skill|level|knowledge|experience|familiarity|expertise)\s+"
    r"(?:in|with|using|of|handling)?\s*(.+?)(?:\s*\?|$)",
    re.I,
)

_SKILL_EXP_SHORT_Q_RE = re.compile(
    r"^(?:any\s+)?(?:prior\s+|previous\s+|hands-on\s+)?(?:experience|familiarity|knowledge|background|proficiency)\s+"
    r"(?:with|in|using|of)\s+(.+?)(?:\s*\?|$)",
    re.I,
)


def _evaluate_skill_rating_option(
    field: Dict[str, Any],
    student_data: Dict[str, Tuple[Any, str]],
) -> Optional[str]:
    """Honestly pick a proficiency/comfort rating option based on real profile & resume evidence."""
    ftype = _norm(field.get("type") or "")
    ck = _norm(field.get("control_kind") or "")
    opts = field.get("options") or []
    if ftype not in ("radio", "select") and ck not in ("aria_radio", "aria_listbox"):
        return None
    if len(opts) < 2:
        return None
    label = str(field.get("label") or "").strip()
    m = _SKILL_RATING_Q_RE.search(label)
    if not m:
        return None

    topic = re.sub(r"[^a-z0-9+#/ ]+", " ", m.group(1).lower()).strip()
    topic = re.sub(r"\s+", " ", topic)
    opt_labels = [str(o.get("label") or o.get("value") or "").strip() for o in opts if (o.get("label") or o.get("value"))]
    if not opt_labels:
        return None

    skills_entry = student_data.get("_verified_skills")
    corpus_entry = student_data.get("_verified_skill_corpus")
    exp_entry = student_data.get("_verified_experiences")
    skills_low = [str(s or "").strip().lower() for s in (skills_entry[0] if skills_entry else []) if str(s or "").strip()]
    corpus_low = str(corpus_entry[0] or "").lower() if corpus_entry else ""
    exp_low = " ".join(f"{e.get('title', '')} {e.get('description', '')}" for e in (exp_entry[0] if exp_entry else [])).lower()

    # Count genuine verified evidence hits (never overclaim!)
    hits = 0
    if topic and any(topic == s or _term_in_text(topic, s) for s in skills_low):
        hits += 2
    if topic and _term_in_text(topic, exp_low):
        hits += 2
    if topic and _term_in_text(topic, corpus_low):
        hits += 1
    # Check meaningful sub-words for multi-word topics like "data visualization"
    stop = {"and", "the", "for", "with", "using", "your", "systems", "tools", "skills"}
    sub_words = [w for w in topic.split() if len(w) >= 4 and w not in stop]
    if hits == 0 and len(sub_words) >= 2:
        # Only count as partial hit if ALL words appear together or in direct skills
        if all(_term_in_text(w, " ".join(skills_low)) for w in sub_words):
            hits = 1

    # Map evidence strength -> honest index along ordered rating scale
    if hits >= 4:
        tier = "high"      # Advanced / Very comfortable / Good-Excellent
    elif hits >= 2:
        tier = "mid"       # Intermediate / Comfortable / Good
    elif hits == 1:
        tier = "low_mid"   # Basic / Fair / Intermediate
    else:
        tier = "low"       # Beginner / None / Not comfortable / Fair (honest!)

    def _find(words: Tuple[str, ...]) -> Optional[str]:
        for ol in opt_labels:
            low_o = _norm(ol)
            if any(re.search(r"\b" + re.escape(w) + r"\b", low_o) for w in words):
                return ol
        return None

    if tier == "low":
        return _find(("none", "not comfortable", "beginner", "no experience", "poor", "basic", "novice", "limited")) or opt_labels[0]
    if tier == "low_mid":
        return _find(("basic", "somewhat comfortable", "fair", "beginner", "intermediate")) or opt_labels[min(1, len(opt_labels) - 1)]
    if tier == "mid":
        return _find(("intermediate", "comfortable", "proficient", "good", "competent")) or opt_labels[len(opt_labels) // 2]
    return _find(("advanced", "very comfortable", "excellent", "proficient", "strong")) or opt_labels[min(len(opt_labels) - 1, max(1, len(opt_labels) - 2))]


def _evaluate_prior_experience_yes_no(
    field: Dict[str, Any],
    student_data: Dict[str, Tuple[Any, str]],
) -> Optional[str]:
    """Answer 'Do you have prior experience as <role> (or related)?' truthfully from profile data."""
    ftype = _norm(field.get("type") or "")
    ck = _norm(field.get("control_kind") or "")
    opts = field.get("options") or []
    if ftype not in ("radio", "select") and ck not in ("aria_radio", "aria_listbox"):
        return None
    if len(opts) < 2:
        return None
    label = str(field.get("label") or "").strip()
    m = _PRIOR_EXP_Q_RE.search(label) or _SKILL_EXP_SHORT_Q_RE.search(label)
    if not m:
        return None
    yes_opt = next((str(o.get("label") or o.get("value") or "").strip() for o in opts if re.match(r"^yes\b", _norm(o.get("label") or o.get("value") or ""))), None)
    no_opt = next((str(o.get("label") or o.get("value") or "").strip() for o in opts if re.match(r"^no\b", _norm(o.get("label") or o.get("value") or ""))), None)
    if not (yes_opt and no_opt):
        return None

    exp_entry = student_data.get("_verified_experiences")
    skills_entry = student_data.get("_verified_skills")
    corpus_entry = student_data.get("_verified_skill_corpus")
    exps = list(exp_entry[0]) if exp_entry else []
    skills = list(skills_entry[0]) if skills_entry else []
    corpus = str(corpus_entry[0] or "") if corpus_entry else ""
    if not exps and not skills and not corpus.strip():
        return None  # Profile truly empty — don't guess!

    allows_related = bool(re.search(r"related\s+(field|role|area)", label, re.I))
    target_raw = re.sub(r"[^a-z0-9/ ]+", " ", m.group(1).lower()).strip()
    target_raw = re.sub(r"\s+", " ", target_raw)
    exp_blob = " ".join(f"{e.get('title', '')} {e.get('company', '')} {e.get('description', '')}" for e in exps).lower()
    full_blob = f"{exp_blob} {' '.join(str(s) for s in skills).lower()} {corpus.lower()}"

    # 1. Exact role title/phrase in actual experience
    if target_raw and _term_in_text(target_raw, exp_blob):
        return yes_opt

    # 2. If question says "or in a related field" OR is a short skill/topic question, check verified skills/resume
    is_short_topic = bool(_SKILL_EXP_SHORT_Q_RE.search(label))
    if allows_related or is_short_topic:
        for role_key, kw_list in _ROLE_RELATED_KEYWORDS.items():
            if role_key in target_raw or target_raw in role_key:
                hits = sum(1 for kw in kw_list if _term_in_text(kw, full_blob))
                if hits >= 2 or (hits >= 1 and _term_in_text(role_key, exp_blob)):
                    return yes_opt
                return no_opt
        # Direct phrase check across full verified profile + resume corpus (for e.g. "statistical analysis")
        if is_short_topic and target_raw and _term_in_text(target_raw, full_blob):
            return yes_opt
        # Generic fallback: meaningful token overlap with experiences (never falsely claim unrelated skills!)
        stop = {"the", "and", "for", "with", "any", "prior", "previous", "field", "role", "job", "analysis"}
        toks = [t for t in target_raw.split() if len(t) >= 4 and t not in stop]
        if toks and any(_term_in_text(t, exp_blob) for t in toks):
            return yes_opt

    return no_opt


def is_open_screening_question(field: Dict[str, Any]) -> bool:
    """Detect ANY open-ended typed question (required OR optional) suitable for grounded local Ollama answers."""
    ftype = _norm(field.get("type") or "text")
    if ftype not in ("text", "textarea"):
        return False
    label = _norm(str(field.get("label") or ""))
    blob = _norm(" ".join(str(field.get(k) or "") for k in ("label", "name", "aria_label", "description")))
    if not blob or re.match(r"^other(\s+response|\s+option)?$", label):
        return False
    # Never fabricate optional exit/conditional follow-up fields
    if re.search(r"\b(reason for leaving|why did you leave|if yes,? please explain|may we contact)\b", label):
        return False
    if any(pat in blob for pat in OPEN_QUESTION_PATTERNS):
        return True
    if ftype == "textarea" and len(blob) >= 10:
        return True
    # Any non-structured typed question ending in '?' (>= 3 words) or free-text prompt (>= 4 words), even if optional!
    if _STRUCTURED_SKIP_RE.search(label):
        return False
    words = [w for w in re.findall(r"[a-z0-9]+", label)]
    if label.endswith("?") and len(words) >= 3:
        return True
    if len(words) >= 4:
        return True
    return False


def _looks_like_email(val: str) -> bool:
    return bool(re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", (val or "").strip()))


_COUNTRY_AUTH_PATTERNS = (
    ("us", ("united states", "u.s.", "u.s ", "usa", "in the us", "work in us")),
    ("india", ("india",)),
    ("uk", ("united kingdom", "u.k.", "britain", "work in uk")),
    ("canada", ("canada",)),
    ("australia", ("australia",)),
    ("germany", ("germany",)),
    ("eu", ("european union", "work in eu")),
)


def _detect_auth_country(text: str) -> Optional[str]:
    low = _norm(text)
    for code, tokens in _COUNTRY_AUTH_PATTERNS:
        if any(tok in low for tok in tokens):
            return code
    return None


_DEGREE_GROUPS: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...]], ...] = (
    (("bachelor", "b.tech", "btech", "b.e", "b.e.", "bsc", "b.sc", "bca", "b.com", "bcom", "bba", "b.a", "b.a.", "undergrad", "undergraduate"),
     ("bachelor", "b.tech", "btech", "b.e", "b.e.", "undergrad", "ug", "bsc", "b.sc", "bca", "b.com", "bba", "b.a")),
    (("master", "m.tech", "mtech", "m.e", "m.e.", "msc", "m.sc", "mca", "m.com", "m.a", "postgrad", "postgraduate"),
     ("master", "m.tech", "mtech", "m.e", "m.e.", "postgrad", "pg", "msc", "m.sc", "mca")),
    (("mba", "master of business administration", "pgdm"),
     ("mba", "pgdm", "business administration")),
    (("phd", "ph.d", "doctorate", "doctoral"),
     ("phd", "ph.d", "doctorate", "doctoral")),
    (("diploma", "polytechnic"),
     ("diploma", "polytechnic")),
    (("high school", "hsc", "12th", "intermediate", "secondary"),
     ("high school", "hsc", "12th", "intermediate")),
)

# Ordered from most specific specialization -> broader department (so CSE (Cyber Security) picks Cyber Security first!)
_DEPT_RULES: Tuple[Tuple[Tuple[str, ...], Tuple[str, ...]], ...] = (
    (("cyber security", "cybersecurity", "cyber", "information security", "infosec"),
     ("cyber security", "cybersecurity", "cyber", "info sec", "information security")),
    (("ai & ml", "ai&ml", "ai/ml", "aiml", "artificial intelligence and machine learning", "machine learning"),
     ("ai & ml", "ai&ml", "ai/ml", "aiml", "ai & m l", "artificial intelligence", "ml")),
    (("ai & ds", "ai&ds", "ai/ds", "aids", "artificial intelligence and data science", "data science"),
     ("ai & ds", "ai&ds", "ai/ds", "aids", "data science", "ds")),
    (("iot", "internet of things"),
     ("iot", "internet of things")),
    (("computer science", "cse", "computer engineering", "c.s.e", "cs"),
     ("cse", "c.s.e", "computer science", "cs", "comp sci")),
    (("information technology", "i.t."),
     ("it", "i.t.", "information technology")),
    (("electronics and communication", "electronics & communication", "ece", "e.c.e"),
     ("ece", "e.c.e", "electronics and communication", "electronics")),
    (("electrical and electronics", "electrical & electronics", "eee", "e.e.e"),
     ("eee", "e.e.e", "electrical and electronics", "electrical")),
    (("mechanical", "mech"),
     ("mech", "mechanical")),
    (("civil",),
     ("civil",)),
    (("chemical", "chem"),
     ("chem", "chemical")),
    (("biotechnology", "biotech"),
     ("biotech", "biotechnology")),
    (("aerospace", "aeronautical", "aero"),
     ("aerospace", "aeronautical", "aero")),
    (("robotics", "mechatronics"),
     ("robotics", "mechatronics")),
    (("instrumentation", "eie"),
     ("eie", "instrumentation")),
    (("data analytics", "analytics"),
     ("data analytics", "analytics", "ai & ds", "data science")),
)


def _match_degree_option(want: str, opt_pairs: List[Tuple[str, str, str]]) -> Optional[str]:
    for src_tokens, target_tokens in _DEGREE_GROUPS:
        if any(tok in want for tok in src_tokens):
            for ov, ol, disp in opt_pairs:
                if any(re.search(r"\b" + re.escape(tt) + r"\b", ol) or re.search(r"\b" + re.escape(tt) + r"\b", ov) for tt in target_tokens):
                    return disp
    return None


def _match_dept_option(raw_value: str, opt_pairs: List[Tuple[str, str, str]]) -> Optional[str]:
    raw_low = _norm(raw_value)
    # 1. Inspect parenthetical specialization FIRST (e.g., "Computer Science and Engineering (Cyber Security)")
    paren_parts = [p.strip() for p in re.findall(r"\(([^)]+)\)", raw_low) if p.strip()]
    search_stages = paren_parts + [raw_low]

    for stage in search_stages:
        # Direct option substring/exact match
        for ov, ol, disp in opt_pairs:
            if ol and len(ol) >= 2 and (ol == stage or re.search(r"\b" + re.escape(ol) + r"\b", stage)):
                return disp
        # Abbreviation & synonym rules (most specific first, word-boundary safe so 'electronics' != 'cs'!)
        for src_tokens, target_tokens in _DEPT_RULES:
            if any(re.search(r"\b" + re.escape(tok) + r"\b", stage) for tok in src_tokens):
                for ov, ol, disp in opt_pairs:
                    if any(re.search(r"\b" + re.escape(tt) + r"\b", ol) or ol == tt or ov == tt for tt in target_tokens):
                        return disp
    return None


def _resolve_choice_option(
    field: Dict[str, Any],
    raw_value: Any,
    canon_key: Optional[str],
    label: str,
) -> Tuple[Optional[str], Optional[str]]:
    """Verify a value actually matches an available radio/select option.

    Returns (matched_value, mismatch_reason). Never fabricates Yes/No for a different country.
    """
    opts = field.get("options") or []
    if not opts:
        return (str(raw_value).strip(), None)

    opt_pairs = [(_norm(o.get("value")), _norm(o.get("label")), str(o.get("label") or o.get("value") or "").strip()) for o in opts]
    val_s = str(raw_value or "").strip()
    want = _norm(val_s)
    if not want:
        return (None, "No value available for this choice field.")

    # 1. Exact value or label match
    for ov, ol, disp in opt_pairs:
        if want == ov or want == ol:
            return (disp, None)

    # 2. Yes / No normalization for boolean answers
    yes_opts = [disp for ov, ol, disp in opt_pairs if ov == "yes" or ol == "yes" or re.match(r"^yes\b", ol)]
    no_opts = [disp for ov, ol, disp in opt_pairs if ov == "no" or ol == "no" or re.match(r"^no\b", ol)]
    if yes_opts or no_opts:
        if want in ("yes", "y", "true", "1", "authorized", "eligible", "willing"):
            if yes_opts:
                return (yes_opts[0], None)
        if want in ("no", "n", "false", "0", "not authorized", "ineligible", "unwilling", "require sponsorship"):
            if no_opts:
                return (no_opts[0], None)

        # Country-aware work authorization check (NEVER answer Yes to US auth with 'Indian'!)
        if canon_key and canon_key.startswith("work_authorization"):
            q_country = _detect_auth_country(label)
            if q_country == "us":
                if any(tok in want for tok in ("us citizen", "u.s. citizen", "united states citizen", "green card", "permanent resident", "authorized to work in the us", "authorized to work in the united states")):
                    return (yes_opts[0], None) if yes_opts else (None, "No 'Yes' option found.")
                return (None, f"Saved work authorization ('{val_s}') does not specify US authorization. Choose Yes or No once to remember it.")
            if q_country == "india":
                if any(tok in want for tok in ("indian", "india", "citizen of india", "authorized to work in india")):
                    return (yes_opts[0], None) if yes_opts else (None, "No 'Yes' option found.")
                return (None, f"Saved work authorization ('{val_s}') does not specify India authorization. Choose Yes or No once to remember it.")
            if q_country:
                if q_country in want:
                    return (yes_opts[0], None) if yes_opts else (None, "No 'Yes' option found.")
                return (None, f"Saved work authorization ('{val_s}') does not match {q_country.upper()} authorization. Choose Yes or No once to remember it.")

    # 3. Degree normalization (e.g. "Bachelor of Technology" / "B.Tech" -> "Bachelor's Degree")
    if canon_key in ("degree", "highest_education") or any(tok in _norm(label) for tok in ("degree", "qualification", "education level")):
        deg_hit = _match_degree_option(want, opt_pairs)
        if deg_hit:
            return (deg_hit, None)

    # 4. Department / specialization abbreviation matching (e.g. "Computer Science (Cyber Security)" -> "Cyber Security" or "CSE")
    if canon_key in ("field_of_study", "department") or any(tok in _norm(label) for tok in ("department", "branch", "specialization", "stream", "major", "field of study", "discipline")):
        dept_hit = _match_dept_option(val_s, opt_pairs)
        if dept_hit:
            return (dept_hit, None)

    # 5. Word-boundary match for non-trivial values (>= 2 chars)
    if len(want) >= 2:
        pat = re.compile(r"\b" + re.escape(want) + r"\b")
        for ov, ol, disp in opt_pairs:
            if pat.search(ov) or pat.search(ol):
                return (disp, None)

    labels_preview = ", ".join(disp for _, _, disp in opt_pairs[:5] if disp)
    return (None, f"Saved value '{val_s}' does not match available options ({labels_preview}). Choose once to save it for future applications.")


def _education_rank(ed: Any) -> Tuple[int, int, int, int]:
    """Rank highest, most relevant degree first (e.g. B.Tech CS ahead of Intermediate/High School)."""
    deg = _norm(getattr(ed, "degree", None) or "")
    fos = _norm(getattr(ed, "field_of_study", None) or "")
    text = f"{deg} {fos}"
    if any(t in text for t in ("phd", "ph.d", "doctorate", "doctor of")):
        level = 5
    elif any(t in text for t in ("master", "m.tech", "mtech", "m.e", "m.s", "m.sc", "msc", "mba", "mca", "post graduate", "postgraduate")):
        level = 4
    elif any(t in text for t in ("bachelor", "b.tech", "btech", "b.e", "b.s", "b.sc", "bsc", "bca", "b.com", "b.a", "undergraduate", "engineering")):
        level = 3
    elif any(t in text for t in ("diploma", "associate")):
        level = 2
    elif any(t in text for t in ("intermediate", "high school", "secondary", "12th", "hsc", "mpc", "10th", "ssc", "metric")):
        level = 1
    else:
        level = 2 if (deg or fos) else 0
    has_fos = 1 if fos else 0
    end_y = getattr(ed, "end_year", None)
    start_y = getattr(ed, "start_year", None)
    # Ongoing degree (start_year present, no end_year yet) ranks ahead of older finished school!
    recency = int(end_y) if isinstance(end_y, int) else (9999 if isinstance(start_y, int) else 0)
    start_rank = int(start_y) if isinstance(start_y, int) else 0
    return (level, has_fos, recency, start_rank)


def build_student_data_map(
    user: Any,
    profile: Any,
    saved_answers: Optional[Dict[str, Any]] = None,
) -> Dict[str, Tuple[Any, str]]:
    """Build normalized canonical key -> (value, provenance) map strictly from verified student data."""
    data: Dict[str, Tuple[Any, str]] = {}

    full_name = (getattr(user, "full_name", None) or "").strip()
    if full_name:
        data["full_name"] = (full_name, "user:full_name")
        parts = full_name.split()
        data["first_name"] = (parts[0], "user:full_name")
        data["last_name"] = (" ".join(parts[1:]) if len(parts) > 1 else parts[0], "user:full_name")

    email = (getattr(user, "email", None) or "").strip()
    if email:
        data["email"] = (email, "user:email")

    if profile:
        for attr, key in [
            ("phone", "phone"),
            ("address", "location"),
            ("location", "location"),
            ("target_locations", "target_locations"),
            ("headline", "headline"),
            ("summary", "summary"),
            ("target_role", "target_role"),
            ("work_authorization", "work_authorization"),
            ("work_style", "work_style"),
            ("experience_level", "experience_level"),
            ("notice_period", "notice_period"),
        ]:
            val = (getattr(profile, attr, None) or "").strip()
            # Never treat an email address as a physical address/location!
            if attr in ("address", "location") and _looks_like_email(val):
                val = ""
            if val and key not in data:
                data[key] = (val, f"profile:{attr}")

        educations = list(getattr(profile, "educations", None) or [])
        if educations:
            educations_sorted = sorted(educations, key=_education_rank, reverse=True)
            ed = educations_sorted[0]
            if getattr(ed, "institution", None):
                data["university"] = (str(ed.institution).strip(), "education:institution")
            if getattr(ed, "degree", None):
                data["degree"] = (str(ed.degree).strip(), "education:degree")
            if getattr(ed, "field_of_study", None):
                data["field_of_study"] = (str(ed.field_of_study).strip(), "education:field_of_study")
            if getattr(ed, "end_year", None):
                data["graduation_year"] = (str(ed.end_year).strip(), "education:end_year")
            if getattr(ed, "gpa", None):
                data["gpa"] = (str(ed.gpa).strip(), "education:gpa")

        skills = [str(s.name).strip() for s in (getattr(profile, "skills", None) or []) if getattr(s, "name", None)]
        if skills:
            data["skills"] = (", ".join(skills[:20]), "profile:skills")

        experiences = list(getattr(profile, "experiences", None) or [])
        if experiences:
            ex = experiences[0]
            if getattr(ex, "company", None):
                data["current_company"] = (str(ex.company).strip(), "experience:company")
            if getattr(ex, "title", None):
                data["current_title"] = (str(ex.title).strip(), "experience:title")
            if getattr(ex, "description", None):
                data["recent_responsibilities"] = (str(ex.description).strip()[:600], "experience:description")

        for lnk in (getattr(profile, "links", None) or []):
            lbl = _norm(getattr(lnk, "platform", None) or getattr(lnk, "label", ""))
            url = (getattr(lnk, "url", None) or "").strip()
            if not url:
                continue
            if "linkedin" in lbl or "linkedin.com" in url.lower():
                data["linkedin"] = (url, "profile_link:linkedin")
            elif "github" in lbl or "github.com" in url.lower():
                data["github"] = (url, "profile_link:github")
            elif "portfolio" in lbl or "website" in lbl or "site" in lbl:
                data["portfolio"] = (url, "profile_link:portfolio")

    for k, v in (saved_answers or {}).items():
        clean_k = re.sub(r"[^a-z0-9]+", "_", _norm(k)).strip("_")[:48]
        if clean_k and v is not None and str(v).strip():
            # Never store/reuse credential tokens even if somehow injected
            if not any(tok in clean_k for tok in ("password", "passcode", "otp", "mfa", "cookie", "token")):
                val_s = str(v).strip()
                data[clean_k] = (val_s, f"saved_answer:{clean_k}")
                # Map convenient profile-level fallbacks without overwriting explicit profile links
                if clean_k == "expected_graduation_year" and "graduation_year" not in data:
                    data["graduation_year"] = (val_s, f"saved_answer:{clean_k}")
                elif clean_k == "portfolio_url" and "portfolio" not in data:
                    data["portfolio"] = (val_s, f"saved_answer:{clean_k}")
                elif clean_k == "github_url" and "github" not in data:
                    data["github"] = (val_s, f"saved_answer:{clean_k}")

    return data


def match_field_to_canonical_key(field: Dict[str, Any]) -> Optional[str]:
    """Identify the canonical student-data key matching a detected form field."""
    ftype = _norm(field.get("type"))
    # Weight label + name + id + aria_label (never placeholder-only!)
    primary = _norm(" ".join(str(field.get(k) or "") for k in ("label", "name", "id", "aria_label")))
    if not primary:
        return None

    if ftype == "file":
        if any(tok in primary for tok in ("cover", "letter")):
            return "cover_letter"
        return "resume"

    if ftype == "email" or "email" in primary or "e-mail" in primary:
        return "email"
    if ftype == "tel" or any(tok in primary for tok in ("phone", "mobile", "contact number", "contact no", "phone no", "mob", "tel")):
        return "phone"
    if (
        re.search(r"\bcontact\b", primary)
        and ftype in ("text", "tel", "number")
        and not any(tok in primary for tok in ("may we contact", "contact this employer", "contact person", "contact email", "contact method", "preferred contact", "emergency contact", "point of contact"))
    ):
        return "phone"
    if any(tok in primary for tok in ("first name", "first_name", "firstname", "given name")):
        return "first_name"
    if any(tok in primary for tok in ("last name", "last_name", "lastname", "surname", "family name")):
        return "last_name"
    if any(tok in primary for tok in ("full name", "your name", "applicant name", "candidate name")) or primary in ("name",):
        return "full_name"
    if "linkedin" in primary:
        return "linkedin"
    if "github" in primary:
        return "github"
    if any(tok in primary for tok in ("portfolio", "personal website", "website url")):
        return "portfolio"
    if any(tok in primary for tok in ("university", "college", "institution", "school", "institute", "alma mater")):
        return "university"
    if any(tok in primary for tok in ("graduation year", "year of graduation", "grad year", "passing year", "completion year", "expected graduation", "end_year")):
        return "graduation_year"
    if any(tok in primary for tok in ("field of study", "area of study", "specialization", "branch", "stream", "major", "course of study", "program of study", "department", "concentration")) or re.search(r"\bdiscipline\b", primary):
        return "field_of_study"
    if any(tok in primary for tok in ("gpa", "cgpa", "grade point", "academic score", "percentage / cgpa", "marks")):
        return "gpa"
    if any(tok in primary for tok in ("arrear history", "history of arrears", "past backlogs", "previous backlogs", "backlog history", "ever had backlogs", "ever had arrears")):
        return "arrear_history"
    if any(tok in primary for tok in ("active backlogs", "current backlogs", "standing arrears", "number of backlogs", "backlog count", "backlogs", "backlog", "current arrears")):
        return "active_backlogs"
    if any(tok in primary for tok in ("highest level of education", "highest education", "education level", "highest degree", "educational qualification", "academic qualification")):
        return "highest_education"
    if any(tok in primary for tok in ("degree", "qualification")):
        return "degree"
    if any(tok in primary for tok in ("most recent employer", "recent employer", "current company", "last company", "employer", "organization", "company name")):
        return "current_company"
    if any(tok in primary for tok in ("position you are applying", "position applying for", "role you are applying", "job you are applying", "title of the position", "applying for which position", "position title")):
        return "applying_position"
    if any(tok in primary for tok in ("brief description of your responsibilities", "description of your responsibilities", "your responsibilities", "key responsibilities", "job responsibilities", "duties and responsibilities", "describe your duties", "describe your responsibilities")):
        return "recent_responsibilities"
    if any(tok in primary for tok in ("most recent job title", "recent job title", "previous job title", "last job title", "current job title", "role title", "job title", "recent role", "designation", "current title", "current role")):
        return "current_title"
    if "headline" in primary:
        return "headline"
    if any(tok in primary for tok in ("date of birth", "dob", "birth date", "birthdate", "d.o.b")):
        return "date_of_birth"
    if any(tok in primary for tok in ("at least 18", "18 years of age", "18 or older", "over 18", "legal working age")):
        return "over_18"
    if any(tok in primary for tok in ("previously worked", "former employee", "worked for this company", "ever worked at", "previously employed", "ever been employed")):
        return "worked_here_before"
    if any(tok in primary for tok in ("certify that the information", "information provided is accurate", "information above is true", "confirm all details are accurate", "accurate and complete")):
        return "accuracy_certification"
    if any(tok in primary for tok in ("disciplined or terminated", "ever been terminated", "ever been disciplined", "asked to resign", "fired from a job")):
        return "prior_termination_or_discipline"
    if any(tok in primary for tok in ("visa sponsorship", "require sponsorship", "need sponsorship", "sponsorship now or in the future", "sponsorship")):
        return "visa_sponsorship"
    if any(tok in primary for tok in ("work authorization", "legally authorized", "authorized to work", "eligible to work", "permitted to work", "right to work", "legally eligible", "visa")):
        country = _detect_auth_country(primary)
        if country:
            return f"work_authorization_{country}"
        return "work_authorization"
    if any(tok in primary for tok in ("years of experience", "total experience", "how many years", "experience in years")):
        return "total_experience_years"
    if any(tok in primary for tok in ("current ctc", "current salary", "present salary", "current compensation")):
        return "current_ctc"
    if any(tok in primary for tok in ("comfortable working remote", "comfortable working hybrid", "comfortable working on-site", "comfortable working onsite", "work arrangement", "remote or hybrid", "onsite or remote")):
        return "work_arrangement"
    if any(tok in primary for tok in ("willing to travel", "able to travel", "travel requirement")):
        return "willing_to_travel"
    if any(tok in primary for tok in ("reliable transportation", "own transportation", "transportation to work", "commute to work", "mode of transport")):
        return "reliable_transportation"
    if any(tok in primary for tok in ("weekend", "holiday", "extra hours", "overtime", "busy periods", "work nights", "work evenings", "night shift", "evening shift", "shift availability", "flexible schedule", "flexible hours")):
        return "work_weekends"
    if any(tok in primary for tok in ("type of employment", "employment type", "job type", "work type", "position type", "role type", "full-time or part-time", "full time or part time")):
        return "employment_type"
    if any(tok in primary for tok in ("how did you hear", "where did you hear", "how you heard", "referral source", "referred by", "find out about", "source of application")):
        return "referral_source"
    if any(tok in primary for tok in ("relocate", "relocation")):
        return "relocation_willingness"
    if any(tok in primary for tok in ("notice period", "available start", "earliest start", "when can you start", "date available", "available to start", "availability")):
        return "notice_period"
    if any(tok in primary for tok in ("expected salary", "expected ctc", "salary expectation", "desired salary", "desired hourly", "desired pay", "hourly rate", "pay rate", "expected pay", "compensation")):
        return "expected_salary"
    if any(tok in primary for tok in ("city", "location", "address")):
        return "location"
    if "skill" in primary and (ftype in ("text", "textarea") or field.get("control_kind") == "aria_checkbox"):
        return "skills"

    if ftype == "text" and re.match(r"^other(\s+response|\s+option)?$", _norm(field.get("label") or field.get("aria_label") or "")):
        return None

    # Fallback custom key derived strictly from sanitized label (not doubled label+name!)
    base_label = _norm(field.get("label") or field.get("name") or field.get("id") or "")
    raw_key = re.sub(r"[^a-z0-9]+", "_", base_label).strip("_")[:48]
    return raw_key or None


def map_form_fields(
    detected_fields: List[Dict[str, Any]],
    student_data: Dict[str, Tuple[Any, str]],
    *,
    resume_doc: Optional[Dict[str, Any]] = None,
    cover_letter_doc: Optional[Dict[str, Any]] = None,
    answer_generator=None,
    choice_selector=None,
    checkbox_selector=None,
) -> Dict[str, Any]:
    """Map every detected field to a verified student value, AI answer, or missing-info request."""
    mappings: List[Dict[str, Any]] = []
    missing_fields: List[Dict[str, Any]] = []

    for field in detected_fields:
        label = str(field.get("label") or field.get("name") or field.get("id") or "Field").strip()
        required = bool(field.get("required"))
        ftype = _norm(field.get("type") or "text")

        # 1. Hard block on external credentials / passwords
        if is_credential_field(field):
            mappings.append({
                "field": field,
                "field_key": "credential_blocked",
                "value": None,
                "source": "blocked:credential",
                "action": "skip_sensitive",
                "reason": "Credential/password field is never collected or filled by ApplyFlow AI.",
            })
            if required:
                missing_fields.append({
                    "field_key": "credential_blocked",
                    "label": label,
                    "reason": "Sign in directly on the external website (passwords are never collected).",
                    "sensitive": True,
                })
            continue

        canon_key = match_field_to_canonical_key(field)

        # 2. Legal declarations / attestations / EEO:
        # AI NEVER auto-answers these. Only an explicit student-saved answer (from Career Profile
        # or clicking Save & resume in Provide Info) may be reused; otherwise escalate with real options.
        if is_sensitive_legal_field(field):
            opt_labels = [
                str(o.get("label") or o.get("value") or "").strip()
                for o in (field.get("options") or [])
                if (o.get("label") or o.get("value"))
            ]
            saved_entry = student_data.get(canon_key) if canon_key else None
            if saved_entry and str(saved_entry[1] or "").startswith("saved_answer:"):
                val, prov = saved_entry
                is_choice = (ftype in ("radio", "select") or field.get("control_kind") in ("aria_radio", "aria_listbox")) and bool(field.get("options"))
                if is_choice:
                    matched_val, mismatch_reason = _resolve_choice_option(field, val, canon_key, label)
                    if matched_val is not None:
                        mappings.append({
                            "field": field,
                            "field_key": canon_key,
                            "value": matched_val,
                            "display_value": str(matched_val)[:140],
                            "source": prov,
                            "action": "fill",
                        })
                        continue
                elif str(val or "").strip():
                    mappings.append({
                        "field": field,
                        "field_key": canon_key,
                        "value": val,
                        "display_value": str(val)[:140],
                        "source": prov,
                        "action": "fill",
                    })
                    continue

            mappings.append({
                "field": field,
                "field_key": canon_key or "legal_declaration",
                "value": None,
                "source": "escalated:legal_consent",
                "action": "escalate",
                "reason": "Legal declaration or sensitive consent requires direct student decision.",
            })
            if required:
                missing_fields.append({
                    "field_key": canon_key or "legal_declaration",
                    "label": label,
                    "field_type": ftype,
                    "options": opt_labels,
                    "reason": "Personal confirmation required — AI never auto-answers legal or background-history questions.",
                    "sensitive": True,
                })
            continue

        # 2b. Google Forms "Record <email> as the email to be included with my response" checkbox (Feature 4)
        if _is_record_email_checkbox(field):
            email_entry = student_data.get("email")
            opts = field.get("options") or []
            if email_entry and opts:
                user_email = str(email_entry[0] or "").strip().lower()
                picked_opt = None
                for o in opts:
                    ol = str(o.get("label") or o.get("value") or "").strip()
                    if user_email and user_email in ol.lower():
                        picked_opt = ol
                        break
                if not picked_opt:
                    for o in opts:
                        ol = str(o.get("label") or o.get("value") or "").strip()
                        if _RECORD_EMAIL_CB_RE.search(ol):
                            picked_opt = ol
                            break
                if picked_opt:
                    mappings.append({
                        "field": field,
                        "field_key": "record_email_checkbox",
                        "value": picked_opt,
                        "display_value": picked_opt[:140],
                        "source": email_entry[1],
                        "action": "fill",
                    })
                    continue

        # 3. Document uploads (resume / cover letter)
        if ftype == "file":
            if field.get("control_kind") == "unsupported_drive_upload":
                doc_obj = cover_letter_doc if canon_key == "cover_letter" else resume_doc
                if student_data.get("_has_browser_session") and doc_obj and doc_obj.get("path"):
                    mappings.append({
                        "field": field,
                        "field_key": canon_key or "resume",
                        "value": doc_obj["path"],
                        "display_value": doc_obj["name"],
                        "source": f"document:{canon_key or 'resume'}:{doc_obj.get('id')}",
                        "action": "upload",
                    })
                    continue
                ready_hint = f" ('{resume_doc['name']}')" if (resume_doc and resume_doc.get("name")) else ""
                mappings.append({
                    "field": field,
                    "field_key": canon_key or "resume",
                    "value": None,
                    "source": "unsupported:google_drive_upload",
                    "action": "unsupported",
                    "reason": f"Google Forms requires signing in to Google to attach your saved resume{ready_hint} via Drive.",
                })
                if required:
                    missing_fields.append({
                        "field_key": canon_key or "resume",
                        "label": label,
                        "reason": f"Attach your saved onboarding resume{ready_hint} directly on the form (Google Drive requires sign-in).",
                        "sensitive": False,
                        "unsupported": True,
                    })
                continue
            doc_obj = cover_letter_doc if canon_key == "cover_letter" else resume_doc
            if doc_obj and doc_obj.get("path"):
                mappings.append({
                    "field": field,
                    "field_key": canon_key,
                    "value": doc_obj["path"],
                    "display_value": doc_obj["name"],
                    "source": f"document:{canon_key}:{doc_obj.get('id')}",
                    "action": "upload",
                })
            elif required:
                missing_fields.append({
                    "field_key": canon_key or "resume",
                    "label": label,
                    "reason": f"Upload a {('cover letter' if canon_key == 'cover_letter' else 'resume')} in Document Studio.",
                    "sensitive": False,
                })
            continue

        # 3b. Multi-select skills/tools/software checkbox group (Feature 2)
        if _is_skill_checkbox_group(field):
            skills_entry = student_data.get("_verified_skills")
            corpus_entry = student_data.get("_verified_skill_corpus")
            job_entry = student_data.get("_job_context_text")
            v_skills: List[str] = list(skills_entry[0]) if skills_entry else [
                s.strip() for s in str((student_data.get("skills") or ("", ""))[0] or "").split(",") if s.strip()
            ]
            v_corpus = str(corpus_entry[0]) if corpus_entry else str((student_data.get("summary") or ("", ""))[0] or "")
            j_txt = str(job_entry[0]) if job_entry else ""
            matched_opts = _match_verified_checkbox_options(field, v_skills, v_corpus, j_txt)
            if matched_opts:
                joined_opts = ", ".join(matched_opts)
                mappings.append({
                    "field": field,
                    "field_key": canon_key or "skills",
                    "value": joined_opts,
                    "display_value": joined_opts[:140],
                    "source": "profile:skills_resume_match",
                    "action": "fill",
                })
                continue

        # 3c. Universal grounded AI multi-select checkbox fallback (e.g. industries, domains, sectors, tools)
        is_cb_group = (
            ftype == "checkbox"
            and _norm(field.get("control_kind") or "") in ("aria_checkbox", "native_checkbox_group")
            and len(field.get("options") or []) >= 2
            and not is_sensitive_legal_field(field)
            and not _is_record_email_checkbox(field)
        )
        if is_cb_group and checkbox_selector is not None:
            cb_labels = [
                str(o.get("label") or o.get("value") or "").strip()
                for o in (field.get("options") or [])
                if str(o.get("label") or o.get("value") or "").strip().lower() not in ("__other_option__", "other", "other:")
            ]
            if cb_labels:
                cb_res = checkbox_selector(label, cb_labels)
                picked_cb = list((cb_res or {}).get("options") or [])
                if picked_cb and not (cb_res or {}).get("escalate"):
                    joined_cb = ", ".join(picked_cb)
                    mappings.append({
                        "field": field,
                        "field_key": canon_key or "checkbox_answer",
                        "value": joined_cb,
                        "display_value": joined_cb[:140],
                        "source": cb_res.get("source", "ai_ollama:checkbox"),
                        "action": "fill",
                    })
                    continue

        # 4. Exact verified profile / education / saved answer match
        # For country-specific work_authorization_* keys, check exact saved answer first, then generic profile:work_authorization
        # For start date fields, check explicit available_start_date first, then notice_period
        # For current_title, fall back to headline if no experience title is stored
        lookup_key = None
        if canon_key == "notice_period" and ftype == "date" and "available_start_date" in student_data:
            lookup_key = "available_start_date"
        elif canon_key == "current_title" and "current_title" not in student_data and "headline" in student_data:
            lookup_key = "headline"
        elif canon_key == "degree" and "degree" not in student_data and "highest_education" in student_data:
            lookup_key = "highest_education"
        elif canon_key == "highest_education" and "highest_education" not in student_data and "degree" in student_data:
            lookup_key = "degree"
        elif canon_key and canon_key in student_data:
            lookup_key = canon_key
        elif canon_key and canon_key.startswith("work_authorization_") and "work_authorization" in student_data:
            lookup_key = "work_authorization"

        if lookup_key:
            val, prov = student_data[lookup_key]
            # Validate choice compatibility before issuing a fill action (avoids 'Indian' vs [Yes, No] failures!)
            is_choice = (ftype in ("radio", "select") or field.get("control_kind") in ("aria_radio", "aria_listbox")) and bool(field.get("options"))
            if is_choice:
                matched_val, mismatch_reason = _resolve_choice_option(field, val, canon_key, label)
                if matched_val is None:
                    if required:
                        missing_fields.append({
                            "field_key": canon_key or lookup_key,
                            "label": label,
                            "field_type": ftype,
                            "options": [str(o.get("label") or o.get("value") or "").strip() for o in (field.get("options") or []) if (o.get("label") or o.get("value"))],
                            "reason": mismatch_reason or "Select an answer once to save it for future applications.",
                            "sensitive": False,
                        })
                    continue
                val = matched_val
            mappings.append({
                "field": field,
                "field_key": canon_key,
                "value": val,
                "display_value": str(val)[:140],
                "source": prov,
                "action": "fill",
            })
            continue

        # 4b. Honest proficiency/comfort rating selector ("Rate your proficiency in <X>")
        rating_val = _evaluate_skill_rating_option(field, student_data)
        if rating_val is not None:
            mappings.append({
                "field": field,
                "field_key": canon_key or "skill_rating",
                "value": rating_val,
                "display_value": rating_val,
                "source": "profile:skill_evidence_rating",
                "action": "fill",
            })
            continue

        # 4c. Truthful Yes/No answer for "Do you have prior experience as <role>?" / "Experience with <X>?"
        prior_exp_val = _evaluate_prior_experience_yes_no(field, student_data)
        if prior_exp_val is not None:
            mappings.append({
                "field": field,
                "field_key": canon_key or "prior_experience",
                "value": prior_exp_val,
                "display_value": prior_exp_val,
                "source": "profile:experience_match",
                "action": "fill",
            })
            continue

        # 4d. Universal grounded AI choice fallback for any remaining non-sensitive radio/select/listbox
        is_choice_fallback = (
            ftype in ("radio", "select") or field.get("control_kind") in ("aria_radio", "aria_listbox")
        ) and bool(field.get("options"))
        if is_choice_fallback and choice_selector is not None and not is_sensitive_legal_field(field):
            opt_labels_fb = [
                str(o.get("label") or o.get("value") or "").strip()
                for o in (field.get("options") or [])
                if (o.get("label") or o.get("value"))
            ]
            if len(opt_labels_fb) >= 2:
                sel_res = choice_selector(label, opt_labels_fb)
                if sel_res and sel_res.get("option") and not sel_res.get("escalate"):
                    picked_fb = str(sel_res["option"])
                    mappings.append({
                        "field": field,
                        "field_key": canon_key or "choice_answer",
                        "value": picked_fb,
                        "display_value": picked_fb[:140],
                        "source": sel_res.get("source", "ai_ollama:choice"),
                        "action": "fill",
                    })
                    continue

        # 5. Open screening question -> grounded Ollama qwen2.5:3b answer
        if is_open_screening_question(field) and answer_generator is not None:
            ans_res = answer_generator(label)
            if ans_res and ans_res.get("answer") and not ans_res.get("escalate"):
                mappings.append({
                    "field": field,
                    "field_key": canon_key or "screening_answer",
                    "value": ans_res["answer"],
                    "display_value": ans_res["answer"][:140],
                    "source": ans_res.get("source", "ai_ollama:qwen2.5:3b"),
                    "action": "fill",
                })
                continue
            if required:
                opt_labels = [
                    str(o.get("label") or o.get("value") or "").strip()
                    for o in (field.get("options") or [])
                    if (o.get("label") or o.get("value"))
                ]
                missing_fields.append({
                    "field_key": canon_key or "screening_answer",
                    "label": label,
                    "field_type": ftype,
                    "options": opt_labels,
                    "reason": (ans_res or {}).get("reason") or "Provide your answer for this screening question.",
                    "sensitive": bool((ans_res or {}).get("sensitive")),
                })
                continue

        # 6. Required field with no verified value -> request student input cleanly
        if required:
            opt_labels = [
                str(o.get("label") or o.get("value") or "").strip()
                for o in (field.get("options") or [])
                if (o.get("label") or o.get("value"))
            ]
            missing_fields.append({
                "field_key": canon_key or "custom_field",
                "label": label,
                "field_type": ftype,
                "options": opt_labels,
                "reason": "Missing from your verified Career Profile. Provide once to reuse across future applications.",
                "sensitive": False,
            })

    return {
        "mappings": mappings,
        "missing_fields": missing_fields,
    }
