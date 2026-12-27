"""Universal deterministic candidate-job compatibility engine.

Pure deterministic logic across all industries, job sources, and provenance types.
Never fabricates scores when sufficient requirements/data are absent and never lets
external LLM output overwrite deterministic scores.
"""
from datetime import datetime, timezone
import html as html_lib
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from services.job_extractor import strip_non_job_boilerplate
from services.resume_trust_filter import build_trusted_scoring_resume_input, summarize_trust_integrity

ENGINE_VERSION = "compat-v3.1"

# Multi-industry competency, certification, license & tool taxonomy (lowercase canonical tokens)
MULTI_INDUSTRY_COMPETENCIES: List[str] = [
    # Software, web, backend, cloud, data, DevOps
    "python", "javascript", "typescript", "react", "vue", "angular", "next.js", "node.js",
    "fastapi", "django", "flask", "sql", "postgresql", "mysql", "sqlite", "mongodb", "redis",
    "docker", "kubernetes", "aws", "gcp", "azure", "terraform", "ci/cd", "git",
    "html", "css", "tailwind", "graphql", "rest api", "microservices", "security",
    "java", "go", "rust", "c++", "c#", "machine learning", "pytorch", "tensorflow",
    "data analysis", "data modeling", "etl", "dbt", "bigquery", "looker", "spark", "airflow",
    "pandas", "numpy", "power bi", "tableau",
    # Design & Product
    "figma", "sketch", "prototyping", "design systems", "user research", "ux research",
    "product design", "accessibility", "wcag", "wireframing", "product strategy",
    "roadmap", "agile", "scrum", "analytics", "a/b testing",
    # Retail, Sales, Customer Service & Warehouse Operations
    "customer service", "pos systems", "cash handling", "inventory management",
    "merchandising", "retail sales", "b2b sales", "active listening", "upselling",
    "communication", "teamwork", "time management", "problem solving", "crm",
    "salesforce", "hubspot", "supply chain", "logistics", "operations management", "procurement",
    "osha forklift", "sap wms", "warehouse management",
    # Finance, Tax, Audit & Marketing
    "financial modeling", "accounting", "gaap", "cpa", "form 1120", "asc 740",
    "netsuite", "sox compliance", "alteryx", "budgeting", "forecasting", "excel",
    "seo", "sem", "content marketing", "social media", "copywriting", "google analytics",
    # Healthcare, Clinical & Licensure
    "patient care", "rn license", "bls", "acls", "cpr", "epic ehr", "ehr", "hipaa",
    "clinical documentation", "triage", "telemetry", "bilingual spanish",
]
_TAXONOMY_SET: Set[str] = set(MULTI_INDUSTRY_COMPETENCIES)

# Synonym -> canonical lowercase skill key
SKILL_SYNONYMS: Dict[str, str] = {
    "js": "javascript",
    "ecmascript": "javascript",
    "ts": "typescript",
    "py": "python",
    "reactjs": "react",
    "react.js": "react",
    "vuejs": "vue",
    "vue.js": "vue",
    "nextjs": "next.js",
    "nodejs": "node.js",
    "node": "node.js",
    "postgres": "postgresql",
    "psql": "postgresql",
    "mongo": "mongodb",
    "k8s": "kubernetes",
    "amazon web services": "aws",
    "google cloud": "gcp",
    "google cloud platform": "gcp",
    "microsoft azure": "azure",
    "cicd": "ci/cd",
    "ci cd": "ci/cd",
    "continuous integration": "ci/cd",
    "restful api": "rest api",
    "restful apis": "rest api",
    "rest apis": "rest api",
    "restful": "rest api",
    "ml": "machine learning",
    "a/b test": "a/b testing",
    "ab testing": "a/b testing",
    "ux": "ux research",
    "user experience research": "ux research",
    "microsoft excel": "excel",
    "ms excel": "excel",
    "pos": "pos systems",
    "point of sale": "pos systems",
    "point-of-sale": "pos systems",
    "pos system": "pos systems",
    "cash register": "pos systems",
    "inventory control": "inventory management",
    "inventory accuracy": "inventory management",
    "stock management": "inventory management",
    "customer support": "customer service",
    "client service": "customer service",
    "electronic health records": "ehr",
    "epic": "epic ehr",
    "sox": "sox compliance",
    "forklift certification": "osha forklift",
    "osha forklift certification": "osha forklift",
    "registered nurse license": "rn license",
    "bilingual spanish skills": "bilingual spanish",
    "search engine optimization": "seo",
    "search engine marketing": "sem",
}

NUMBER_WORDS: Dict[str, int] = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

DEGREE_LEVELS: List[Tuple[int, str, Tuple[str, ...]]] = [
    (5, "Doctorate / PhD", ("phd", "ph.d", "doctorate", "doctoral", "d.phil", "md", "pharmd", "pharm.d", "doctor of pharmacy", "juris doctor", "j.d.", "j.d", "jd")),
    (4, "Master's Degree", ("master", "masters", "master's", "m.s.", "m.s", "msc", "m.sc", "m.a.", "mba", "m.tech", "mtech", "m.eng", "meng", "msn", "m.s.n")),
    (3, "Bachelor's Degree", ("bachelor", "bachelors", "bachelor's", "b.s.", "b.s", "bsc", "b.sc", "b.a.", "ba", "bfa", "bba", "bsn", "b.s.n", "b.tech", "btech", "b.e.", "b.eng", "beng", "undergraduate degree", "4-year degree", "four-year degree")),
    (2, "Associate's / Diploma", ("associate", "associate's", "a.s.", "a.a.", "diploma", "polytechnic", "technical certificate", "2-year degree")),
    (1, "High School / GED", ("high school diploma", "high school", "ged", "secondary school", "12th grade", "hsc", "ssc", "matriculation")),
]

EDUCATION_FIELD_CLUSTERS: List[Tuple[str, Set[str]]] = [
    ("computing", {"computer science", "software engineering", "information technology", "it", "data science", "computer engineering", "informatics", "cybersecurity", "mathematics", "statistics", "ai", "artificial intelligence"}),
    ("engineering", {"engineering", "electrical engineering", "mechanical engineering", "electronics", "civil engineering", "industrial engineering"}),
    ("business", {"business", "business administration", "finance", "accounting", "economics", "commerce", "management", "marketing", "retail"}),
    ("design", {"design", "graphic design", "ux", "ui/ux", "interaction design", "human-computer interaction", "hci", "fine arts"}),
    ("healthcare", {"nursing", "medicine", "healthcare", "pharmacy", "pharmd", "biology", "public health", "biomedical"}),
    ("law", {"law", "legal studies", "juris doctor"}),
    ("communications", {"communications", "journalism", "english", "media", "public relations"}),
]

KNOWN_EDU_FIELDS = sorted({f for _, group in EDUCATION_FIELD_CLUSTERS for f in group if len(f) > 2}, key=len, reverse=True)


def contains_term(text_lower: str, term: str) -> bool:
    t = (term or "").strip().lower()
    if not t or not text_lower:
        return False
    pattern = r"(?<![a-z0-9])" + re.escape(t) + r"(?![a-z0-9])"
    return bool(re.search(pattern, text_lower))


def normalize_skill_key(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", (raw or "").strip().lower()).strip(" .,:;-/()[]{}")
    if not cleaned or cleaned in PLACEHOLDER_REQUIREMENTS:
        return ""
    return SKILL_SYNONYMS.get(cleaned, cleaned)


PLACEHOLDER_REQUIREMENTS = {
    "",
    "none",
    "n/a",
    "na",
    "none specified",
    "not specified",
    "none noted",
    "not applicable",
    "tbd",
}

def _is_malformed_skill_token(raw: str) -> bool:
    """Reject HTML fragments, URLs, emails, currency amounts, and pure numbers."""
    s = (raw or "").strip()
    if not s or len(s) < 2 or len(s) > 65:
        return True
    low = s.lower()
    if low in PLACEHOLDER_REQUIREMENTS:
        return True
    if any(ch in s for ch in ("<", ">", "{", "}", "=", '"')):
        return True
    if any(ent in low for ent in ("&lt", "&gt", "&quot", "&amp", "div>", "span>", "p>", "ul>", "li>", "a>")):
        return True
    if re.search(r"(https?://|mailto:|www\.|@[a-z0-9.-]+\.)", low):
        return True
    if s.startswith("$") or re.match(r"^[\d,.$€£%+\s-]+$", s):
        return True
    # Reject unmatched parenthesis artifacts (e.g. "(MBA") and wordy prose fragments
    if s.count("(") != s.count(")") or len(s.split()) > 6:
        return True
    if any(
        phrase in low
        for phrase in (
            "bachelor's degree", "bachelor’s degree", "master's degree", "master’s degree",
            "offers a competitive", "benefits vary by", "equal opportunity", "affirmative action",
            "we build", "in this role", "you'll be encouraged", "ai isn't a feature",
            "to support your", "what's in it for you", "why join",
        )
    ):
        return True
    return False


def _split_skill_phrases(raw_block: str) -> List[str]:
    """Split a concise skills bullet or comma-separated requirement line into clean skill labels."""
    items: List[str] = []
    for line in (raw_block or "").splitlines():
        line_clean = re.sub(r"^\s*[-*•\u2022\d.)]+\s*", "", line).strip()
        if not line_clean or line_clean.lower() in PLACEHOLDER_REQUIREMENTS:
            continue
        if _is_malformed_skill_token(line_clean) and len(line_clean) < 95:
            # Skip lines that are URLs/HTML tags; allow long lines to be scanned safely only if clean
            if any(bad in line_clean.lower() for bad in ("<", "&lt", "&quot", "http://", "https://", "mailto:")):
                continue
        line_clean = re.sub(r"^[A-Za-z &/]+:\s*", "", line_clean).strip()
        if not line_clean:
            continue
        if len(line_clean) > 95 and "," not in line_clean and ";" not in line_clean:
            continue
        parts = re.split(r"[,;|/]+(?:\s+and\s+|\s+or\s+)?|\s+\band\b\s+", line_clean) if ("," in line_clean or ";" in line_clean or len(line_clean) < 55) else [line_clean]
        for p in parts:
            cand = p.strip(" .,:;-()")
            if not _is_malformed_skill_token(cand):
                items.append(cand)
    return items


def _dedupe_skills(raw_items: List[str], *, preserve_case: bool = True) -> List[Tuple[str, str]]:
    """Return ordered list of (canonical_key, display_label) deduplicated by canonical_key."""
    seen: Dict[str, str] = {}
    order: List[str] = []
    for raw in raw_items:
        if _is_malformed_skill_token(raw):
            continue
        key = normalize_skill_key(raw)
        if not key:
            continue
        label = (raw.strip() if preserve_case else key)
        if key not in seen:
            seen[key] = label
            order.append(key)
    return [(k, seen[k]) for k in order]


_STRICT_PREFERRED_HDR = re.compile(
    r"^(?:#{1,4}\s*)?(?:preferred(?:\s+(?:skills?|qualifications?|experience|technical\s+skills?))?|nice[\s-]+to[\s-]+have(?:\s+skills?)?|bonus(?:\s+skills?)?|desired(?:\s+skills?|qualifications?)?|optional\s+skills?)$"
)
_STRICT_REQUIRED_HDR = re.compile(
    r"^(?:#{1,4}\s*)?(?:required(?:\s+(?:skills?|technical\s+skills?|qualifications?|competencies))?|minimum\s+qualifications?|mandatory\s+skills?|core\s+competencies|requirements|qualifications|what\s+you(?:'ll)?\s+need|what\s+we(?:'re)?\s+looking\s+for)$"
)
_STRICT_TOOLS_HDR = re.compile(
    r"^(?:#{1,4}\s*)?(?:tools\s*(?:&|and)\s*technologies|technical\s+tools|tech\s+stack)$"
)
_STRICT_EDU_HDR = re.compile(
    r"^(?:#{1,4}\s*)?education(?:\s+(?:requirements?|expectations?))?$"
)
_STRICT_EXP_HDR = re.compile(
    r"^(?:#{1,4}\s*)?(?:experience(?:\s+(?:requirements?|expectations?))?|years\s+of\s+experience)$"
)
_STRICT_RESET_HDR = re.compile(
    r"^(?:#{1,4}\s*)?(?:role\s+summary|about\s+(?:the\s+role|us|company|[a-z0-9\s]+)|(?:typical\s+)?responsibilities|"
    r"what\s+you(?:'ll)?\s+(?:do|love)|other\s+role\s+expectations|benefits(?:\s*&\s*perks)?|perks|"
    r"compensation(?:\s*&\s*benefits)?|total\s+rewards|salary|pay\s+range|"
    r"equal\s+opportunity.*|eeoc.*|privacy.*|legal.*|accommodation.*|diversity.*|"
    r"application\s+limits.*|why\s+[a-z0-9\s]+|who\s+we\s+are|what(?:'s|’s)?\s+in\s+it\s+for\s+you|"
    r"what\s+we\s+offer|our\s+[a-z0-9\s]+|life\s+at\s+[a-z0-9\s]+|(?:interview|hiring)\s+process|how\s+to\s+apply)$"
)


def _looks_like_non_req_subsection(line: str) -> bool:
    """Detect standalone narrative/marketing subsection headers that terminate an active skill/preferred block."""
    s = (line or "").strip()
    if not s or len(s) > 55 or s.startswith(("-", "*", "•")) or re.match(r"^\d+[.)]\s", s):
        return False
    if any(ch in s for ch in (",", ";", "/", "&", "@", "$")) or "." in s.rstrip(":"):
        return False
    words = [w for w in re.split(r"\s+", s.rstrip(":?")) if w]
    if len(words) < 2 or len(words) > 7:
        return False
    low = " ".join(words).lower()
    if (
        _STRICT_PREFERRED_HDR.match(low)
        or _STRICT_REQUIRED_HDR.match(low)
        or _STRICT_TOOLS_HDR.match(low)
        or _STRICT_EDU_HDR.match(low)
        or _STRICT_EXP_HDR.match(low)
    ):
        return False
    if s.endswith((":", "?")):
        return True
    cap_words = sum(1 for w in words if w[0].isupper())
    return cap_words >= max(2, len(words) - 1)


def _extract_section_blocks(description: str) -> Dict[str, List[str]]:
    """Parse strict section headings while rejecting URLs, emails, HTML, currency, and arbitrary colons."""
    sections: Dict[str, List[str]] = {"required": [], "preferred": [], "tools": [], "education": [], "experience": []}
    if not description:
        return sections

    clean_desc = html_lib.unescape(description)
    mode: Optional[str] = None
    for raw_line in clean_desc.splitlines():
        line = raw_line.strip()
        if not line:
            mode = None
            continue

        # Never parse HTML / entity / URL / currency lines into raw skill lists
        low_full = line.lower()
        if any(bad in low_full for bad in ("<div", "<p>", "&lt;", "&quot;", "http://", "https://", "mailto:")):
            continue

        header_part, sep, rest_part = line.partition(":")
        h_cand = re.sub(r"^[#*\-\u2022\s]+", "", header_part).strip().lower()
        rest_clean = rest_part.strip()

        # Only consider short, clean explicit heading lines (avoid colons inside prose/URLs/amounts)
        can_be_header = (
            len(h_cand) <= 45
            and "$" not in h_cand
            and "@" not in h_cand
            and (bool(sep) or len(line) <= 45)
        )

        if can_be_header:
            if _STRICT_PREFERRED_HDR.match(h_cand):
                mode = "preferred"
                if rest_clean:
                    sections["preferred"].append(rest_clean)
                continue
            if _STRICT_REQUIRED_HDR.match(h_cand):
                mode = "required"
                if rest_clean:
                    sections["required"].append(rest_clean)
                continue
            if _STRICT_TOOLS_HDR.match(h_cand):
                mode = "tools"
                if rest_clean:
                    sections["tools"].append(rest_clean)
                continue
            if _STRICT_EDU_HDR.match(h_cand):
                mode = "education"
                if rest_clean:
                    sections["education"].append(rest_clean)
                continue
            if _STRICT_EXP_HDR.match(h_cand):
                mode = "experience"
                if rest_clean:
                    sections["experience"].append(rest_clean)
                continue
            if _STRICT_RESET_HDR.match(h_cand) or (not sep and _looks_like_non_req_subsection(line)):
                mode = None
                continue
        elif _looks_like_non_req_subsection(line):
            mode = None
            continue

        if mode:
            sections[mode].append(line)

    return sections


def _parse_job_years_requirement(job_lower: str, exp_lines: List[str]) -> Dict[str, Any]:
    combined = " ".join([job_lower] + [l.lower() for l in exp_lines])
    # Replace written number words (one..ten) with digits in year phrases (e.g. "two years", "three+ years")
    word_pat = r"\b(" + "|".join(NUMBER_WORDS.keys()) + r")\b(\s*\+?\s*years?\b)"
    combined_norm = re.sub(word_pat, lambda m: f"{NUMBER_WORDS[m.group(1)]}{m.group(2)}", combined)

    matches = re.findall(
        r"(?:at least|minimum of|min\.?|over)?\s*(\d{1,2})\s*(?:\+|plus|or more|-\s*\d{1,2})?\s*years?\s*(?:of\s+)?(?:[a-z\s]{0,30})?(?:experience|background|supervising|nursing|accounting)?",
        combined_norm,
    )
    nums = [int(n) for n in matches if int(n) <= 25]
    if not nums:
        nums = [int(n) for n in re.findall(r"\b(\d{1,2})\s*\+\s*years?\b", combined_norm) if int(n) <= 25]
    min_years = min(nums) if nums else None

    entry_markers = ("entry level", "entry-level", "fresh graduate", "new grad", "no prior experience", "0-1 year", "0-2 years", "intern")
    is_entry = any(m in combined_norm for m in entry_markers) or (min_years is not None and min_years <= 1)
    mentions_exp = bool(nums or exp_lines or any(k in combined_norm for k in ("years experience", "years of experience", "prior experience", "work experience", "years background")))

    return {
        "mentioned_in_job": mentions_exp,
        "required_years": min_years,
        "entry_level": is_entry,
    }


def _detect_degree_level(text_lower: str) -> Tuple[int, Optional[str]]:
    # Check High School Diploma before generic "diploma" so High School Diploma is Level 1, not Associate's Level 2
    normalized = re.sub(r"\bhigh\s+school\s+diploma\b", "high school", text_lower or "")
    best_lvl = 0
    best_name: Optional[str] = None
    for lvl, name, keywords in DEGREE_LEVELS:
        if any(contains_term(normalized, kw) for kw in keywords):
            if lvl > best_lvl:
                best_lvl = lvl
                best_name = name
    return best_lvl, best_name


def _detect_education_fields(text_lower: str) -> List[Tuple[str, Optional[str]]]:
    """Return [(field_name, cluster_name), ...] detected in text."""
    hits: List[Tuple[str, Optional[str]]] = []
    seen = set()
    for field in KNOWN_EDU_FIELDS:
        if contains_term(text_lower, field) and field not in seen:
            seen.add(field)
            cluster = next((cname for cname, grp in EDUCATION_FIELD_CLUSTERS if field in grp), None)
            hits.append((field, cluster))
    return hits


def _field_cluster(field_str: Optional[str]) -> Optional[str]:
    if not field_str:
        return None
    f_low = field_str.strip().lower()
    for cname, grp in EDUCATION_FIELD_CLUSTERS:
        if f_low in grp or any(contains_term(f_low, g) for g in grp):
            return cname
    return f_low


def _parse_ym_date(val: Optional[str], current_flag: bool = False) -> Optional[float]:
    now = datetime.now(timezone.utc)
    now_ym = now.year + (now.month - 1) / 12.0
    if current_flag:
        return now_ym
    if not val:
        return None
    s = str(val).strip()
    if s.lower() == "present":
        return now_ym
    m = re.match(r"^(\d{4})(?:-(\d{1,2}))?", s)
    if not m:
        return None
    yr = int(m.group(1))
    mo = int(m.group(2)) if m.group(2) else 6
    mo = max(1, min(12, mo))
    return yr + (mo - 1) / 12.0


def extract_job_requirements_deterministically(job: Any) -> Dict[str, Any]:
    """Deterministically extract required skills, preferred skills, education, and experience requirements from Job."""
    title = getattr(job, "title", None) or ""
    description = getattr(job, "description", None) or ""
    if not description.strip():
        return {
            "required_pairs": [],
            "preferred_pairs": [],
            "education": {
                "mentioned_in_job": False,
                "min_level": 0,
                "min_level_label": None,
                "requested_fields": [],
                "requested_clusters": [],
                "raw_lines": [],
            },
            "experience": {"mentioned_in_job": False, "required_years": None, "entry_level": False},
        }

    clean_description = html_lib.unescape(description)
    body_for_reqs = strip_non_job_boilerplate(clean_description)
    desc_for_comp_scan = "\n".join(
        ln for ln in body_for_reqs.splitlines()
        if not ln.lstrip().startswith(("[AI-INFERRED", "Role:"))
    ).lower()
    sections = _extract_section_blocks(body_for_reqs)
    saved_reqs = getattr(job, "extracted_requirements", None)
    is_ai_inferred = getattr(job, "description_source", None) == "ai_inferred"

    verified_grounded = []
    if isinstance(saved_reqs, dict) and isinstance(saved_reqs.get("grounded_requirements"), list):
        verified_grounded = [
            g for g in saved_reqs["grounded_requirements"]
            if isinstance(g, dict) and g.get("provenance") == "employer_verified" and not _is_malformed_skill_token(str(g.get("name") or ""))
        ]

    # Verified employer-grounded requirements take precedence over noisy heuristic keyword scanning
    req_raw: List[str] = []
    pref_raw: List[str] = []

    if verified_grounded and not is_ai_inferred:
        for g in verified_grounded:
            name_s = str(g["name"]).strip()
            if g.get("classification") == "preferred":
                pref_raw.append(name_s)
            else:
                req_raw.append(name_s)
    else:
        for blk in sections["required"]:
            req_raw.extend(_split_skill_phrases(blk))
        for blk in sections["tools"]:
            req_raw.extend(_split_skill_phrases(blk))
        for blk in sections["preferred"]:
            pref_raw.extend(_split_skill_phrases(blk))

        if isinstance(saved_reqs, dict) and bool(saved_reqs) and is_ai_inferred:
            for sk in (saved_reqs.get("required_skills") or []) + (saved_reqs.get("technical_tools") or []):
                s_str = str(sk).strip()
                if s_str and s_str.lower() not in PLACEHOLDER_REQUIREMENTS:
                    req_raw.append(s_str)
            for sk in saved_reqs.get("preferred_skills") or []:
                s_str = str(sk).strip()
                if s_str and s_str.lower() not in PLACEHOLDER_REQUIREMENTS:
                    pref_raw.append(s_str)

        # Scan multi-industry competencies strictly inside clean description clauses (sentence-scoped preferred check)
        pref_keys_explicit = {normalize_skill_key(x) for x in pref_raw if normalize_skill_key(x)}
        clauses = [c.strip() for c in re.split(r"[.;\n]+", desc_for_comp_scan) if c.strip()]
        pref_clause_re = re.compile(r"\b(?:preferred|strongly preferred|would be helpful|helpful|is a bonus|bonus|a plus|is a plus|nice to have|nice-to-have|optional|desired)\b")
        for comp in MULTI_INDUSTRY_COMPETENCIES:
            comp_variants = [comp] + [syn for syn, canon in SKILL_SYNONYMS.items() if canon == comp]
            matched_clauses = [cl for cl in clauses if any(contains_term(cl, v) for v in comp_variants)]
            if matched_clauses:
                canon = normalize_skill_key(comp)
                # Only preferred if every matched clause phrases it as preferred/helpful/bonus (or already listed preferred)
                if all(pref_clause_re.search(cl) for cl in matched_clauses):
                    pref_raw.append(comp)
                    pref_keys_explicit.add(canon)
                elif canon not in pref_keys_explicit:
                    req_raw.append(comp)

    req_pairs = _dedupe_skills(req_raw, preserve_case=True)
    req_keys = {k for k, _ in req_pairs}
    # Never duplicate a skill in preferred if it is already required
    pref_pairs = [(k, lbl) for k, lbl in _dedupe_skills(pref_raw, preserve_case=True) if k not in req_keys]

    use_saved_edu_exp = isinstance(saved_reqs, dict) and bool(saved_reqs) and (is_ai_inferred or bool(verified_grounded))
    edu_raw = list(sections["education"])
    if use_saved_edu_exp:
        edu_raw.extend(str(e) for e in (saved_reqs.get("education_requirements") or []) if str(e).strip())
    # Scan explicit education lines first; fall back to clean body text when no dedicated lines exist
    edu_scan_text = " ".join(l.lower() for l in edu_raw).strip() or desc_for_comp_scan
    min_deg_level, min_deg_label = _detect_degree_level(edu_scan_text)
    if min_deg_level == 0 and edu_raw:
        min_deg_level, min_deg_label = _detect_degree_level(desc_for_comp_scan)
    if min_deg_level >= 2:
        req_edu_fields = _detect_education_fields(" ".join(l.lower() for l in edu_raw).strip() if edu_raw else desc_for_comp_scan)
    else:
        req_edu_fields = _detect_education_fields(" ".join(l.lower() for l in edu_raw).strip()) if edu_raw else []

    exp_raw = list(sections["experience"])
    if use_saved_edu_exp:
        exp_raw.extend(str(e) for e in (saved_reqs.get("experience_requirements") or []) if str(e).strip())
    exp_req = _parse_job_years_requirement(desc_for_comp_scan, exp_raw)

    return {
        "required_pairs": req_pairs,
        "preferred_pairs": pref_pairs,
        "education": {
            "mentioned_in_job": bool(min_deg_level > 0 or edu_raw or req_edu_fields),
            "min_level": min_deg_level,
            "min_level_label": min_deg_label,
            "requested_fields": [f for f, _ in req_edu_fields],
            "requested_clusters": list(dict.fromkeys(c for _, c in req_edu_fields if c)),
            "raw_lines": edu_raw[:5],
        },
        "experience": exp_req,
    }


def collect_candidate_evidence(profile: Any, resume_text: Optional[str] = None) -> Dict[str, Any]:
    """Gather ONLY verified candidate evidence from Profile tables and extracted resume text."""
    # Canonical -> (display_label, source_tag)
    skill_map: Dict[str, Tuple[str, str]] = {}

    if profile:
        for s in getattr(profile, "skills", None) or []:
            name = (getattr(s, "name", None) or "").strip()
            k = normalize_skill_key(name)
            if k and k not in skill_map:
                skill_map[k] = (name, "profile_skill")

        for proj in getattr(profile, "projects", None) or []:
            tech_raw = getattr(proj, "technologies", None) or ""
            for token in _split_skill_phrases(tech_raw):
                k = normalize_skill_key(token)
                if k and k not in skill_map:
                    skill_map[k] = (token, "project")

        for cert in getattr(profile, "certifications", None) or []:
            cname = (getattr(cert, "name", None) or "").strip()
            k = normalize_skill_key(cname)
            if k and k not in skill_map:
                skill_map[k] = (cname, "certification")

    resume_lower = (resume_text or "").lower()
    return {
        "skill_map": skill_map,  # canonical_key -> (display_name, source)
        "resume_lower": resume_lower,
        "has_resume_text": bool(resume_lower.strip()),
    }


def _match_candidate_against_key(
    canon_key: str,
    fallback_label: str,
    evidence: Dict[str, Any],
) -> Optional[Tuple[str, str]]:
    """Check if canon_key or its synonyms appear in candidate profile/project/cert or extracted resume text."""
    skill_map: Dict[str, Tuple[str, str]] = evidence["skill_map"]
    if canon_key in skill_map:
        return skill_map[canon_key]

    # Sub-token overlap check ONLY on clear full-word boundary if user entered "React.js" vs "React" etc.
    for ck, (disp, src) in skill_map.items():
        if ck == canon_key:
            return (disp, src)

    if evidence["has_resume_text"]:
        variants = [canon_key] + [s for s, c in SKILL_SYNONYMS.items() if c == canon_key]
        if any(contains_term(evidence["resume_lower"], v) for v in variants):
            return (fallback_label, "resume_text")
    return None


def _evaluate_experience(
    experiences: List[Any],
    projects: List[Any],
    job: Any,
    matched_skill_keys: Set[str],
    exp_req: Dict[str, Any],
) -> Dict[str, Any]:
    job_title_words = {
        w for w in re.findall(r"[a-z0-9]+", (getattr(job, "title", None) or "").lower()) if len(w) > 2
    }
    matched_skill_variants = {
        v for k in matched_skill_keys for v in ([k] + [s for s, c in SKILL_SYNONYMS.items() if c == k])
    }

    relevant_prof: List[Dict[str, Any]] = []
    relevant_intern: List[Dict[str, Any]] = []
    total_prof_years = 0.0
    total_intern_years = 0.0

    for exp in experiences:
        title_str = (getattr(exp, "title", None) or "Role").strip()
        comp_str = (getattr(exp, "company", None) or "").strip()
        desc_str = (getattr(exp, "description", None) or "").strip()
        exp_text = f"{title_str} {comp_str} {desc_str}".lower()
        is_intern = bool(re.search(r"\b(intern|internship|co-op|apprentice|trainee)\b", title_str.lower()))

        s_ym = _parse_ym_date(getattr(exp, "start_date", None), False)
        e_ym = _parse_ym_date(getattr(exp, "end_date", None), bool(getattr(exp, "current", False)))
        dur_yrs = max(0.0, round(e_ym - s_ym, 2)) if (s_ym is not None and e_ym is not None and e_ym >= s_ym) else 0.0

        title_hits = [w for w in job_title_words if w in title_str.lower() or w in desc_str.lower()]
        skill_hits = [sk for sk in matched_skill_variants if contains_term(exp_text, sk)]
        is_relevant = bool(title_hits or skill_hits)

        if is_intern:
            total_intern_years += dur_yrs
        else:
            total_prof_years += dur_yrs

        entry = {
            "title": title_str,
            "company": comp_str,
            "period": f"{getattr(exp, 'start_date', None) or ''} - {'Present' if getattr(exp, 'current', False) else (getattr(exp, 'end_date', None) or '')}".strip(" -"),
            "type": "internship" if is_intern else "professional",
            "duration_years": dur_yrs,
            "relevant": is_relevant,
            "matched_terms": sorted(set(skill_hits or title_hits))[:6],
        }
        if is_relevant:
            if is_intern:
                relevant_intern.append(entry)
            else:
                relevant_prof.append(entry)

    relevant_projects: List[Dict[str, Any]] = []
    for proj in projects:
        p_text = f"{getattr(proj, 'name', '')} {getattr(proj, 'technologies', '')} {getattr(proj, 'description', '')}".lower()
        p_hits = [sk for sk in matched_skill_variants if contains_term(p_text, sk)]
        t_hits = [w for w in job_title_words if w in p_text]
        if p_hits or t_hits:
            relevant_projects.append({
                "name": getattr(proj, "name", None) or "Project",
                "technologies": getattr(proj, "technologies", None) or "",
                "matched_terms": sorted(set(p_hits or t_hits))[:5],
            })

    req_years = exp_req.get("required_years")
    is_entry = exp_req.get("entry_level", False)
    mentioned = exp_req.get("mentioned_in_job", False)

    if not experiences and not relevant_projects:
        score = 0 if mentioned else None
        status = "missing_or_unverified" if mentioned else "not_specified"
        summary = (
            "No work experience entries on profile to evaluate against role expectations."
            if mentioned
            else "No formal work experience entries on profile (no explicit years requirement detected)."
        )
    elif not experiences and relevant_projects:
        score = 30 if mentioned else 55
        status = "projects_only"
        summary = f"No formal employment listed, but {len(relevant_projects)} relevant project(s) demonstrate applied skills."
    elif relevant_prof:
        base = min(95, 70 + len(relevant_prof) * 15)
        if req_years and total_prof_years > 0 and total_prof_years < req_years:
            ratio = max(0.5, total_prof_years / float(req_years))
            score = round(base * min(1.0, ratio + 0.15))
            status = "partial_years"
            summary = (
                f"{len(relevant_prof)} relevant professional role(s) (~{total_prof_years:.1f} yrs recorded vs "
                f"{req_years}+ yrs noted in job description)."
            )
        else:
            score = min(100, base + (5 if not req_years or total_prof_years >= req_years else 0))
            status = "matched"
            summary = f"{len(relevant_prof)} relevant professional role(s) aligned with this position."
    elif relevant_intern:
        if is_entry or not req_years or req_years <= 1:
            score = min(90, 75 + len(relevant_intern) * 10)
            status = "internship_aligned"
            summary = f"{len(relevant_intern)} relevant internship(s) align well with entry/early-career expectations."
        else:
            score = 50
            status = "internship_limited_professional"
            summary = (
                f"Relevant internship experience ({len(relevant_intern)}) found, while the job requests "
                f"{req_years}+ years of professional experience."
            )
    else:
        # Candidate has work history, but zero title or skill overlap with target job
        score = 15 if mentioned else 25
        status = "unrelated_experience"
        summary = f"{len(experiences)} work experience entry(ies) recorded, none directly matching this role's title or required skills."

    return {
        "status": status,
        "score": score,
        "professional_count": len([e for e in experiences if not re.search(r"\b(intern|internship|co-op|apprentice|trainee)\b", (getattr(e, "title", None) or "").lower())]),
        "internship_count": len([e for e in experiences if re.search(r"\b(intern|internship|co-op|apprentice|trainee)\b", (getattr(e, "title", None) or "").lower())]),
        "relevant_professional_count": len(relevant_prof),
        "relevant_internship_count": len(relevant_intern),
        "relevant_project_count": len(relevant_projects),
        "estimated_professional_years": round(total_prof_years, 1),
        "estimated_internship_years": round(total_intern_years, 1),
        "required_years": req_years,
        "relevant_entries": relevant_prof + relevant_intern,
        "relevant_projects": relevant_projects,
        "summary": summary,
    }


def _evaluate_education(educations: List[Any], edu_req: Dict[str, Any]) -> Dict[str, Any]:
    mentioned = bool(edu_req.get("mentioned_in_job"))
    req_lvl = int(edu_req.get("min_level") or 0)
    req_lvl_label = edu_req.get("min_level_label")
    req_fields = edu_req.get("requested_fields") or []
    req_clusters = set(edu_req.get("requested_clusters") or [])

    if not educations:
        if mentioned:
            return {
                "status": "missing_or_unverified",
                "score": 0,
                "mentioned_in_job": True,
                "summary": f"Job mentions education ({req_lvl_label or ', '.join(req_fields) or 'degree'}), and no education is recorded on your profile.",
                "details": [],
            }
        return {
            "status": "not_specified",
            "score": None,
            "mentioned_in_job": False,
            "summary": "No education entries on your profile and no explicit degree requirement stated in the job.",
            "details": [],
        }

    details = []
    best_score = 0
    best_status = "evaluated"
    best_note = ""

    for ed in educations:
        deg_str = (getattr(ed, "degree", None) or "").strip()
        field_str = (getattr(ed, "field_of_study", None) or "").strip()
        inst_str = (getattr(ed, "institution", None) or "").strip()
        details.append(f"{deg_str or 'Degree'}{(' in ' + field_str) if field_str else ''} — {inst_str}".strip(" —"))

        cand_lvl, cand_lvl_label = _detect_degree_level(f"{deg_str} {field_str}".lower())
        cand_cluster = _field_cluster(field_str)
        exact_field = bool(field_str and any(contains_term(field_str.lower(), rf) or contains_term(rf, field_str.lower()) for rf in req_fields))
        cluster_match = bool(cand_cluster and cand_cluster in req_clusters)
        field_ok = exact_field or cluster_match or not req_fields or req_lvl <= 1

        if not mentioned or req_lvl == 0:
            if not req_fields:
                sc, st, nt = 100, "verified_profile_education", "; ".join(details)
            elif field_ok:
                sc, st, nt = 100, "field_aligned", f"{deg_str or 'Education'} in {field_str} matches job discipline."
            else:
                sc, st, nt = 65, "field_mismatch", f"{deg_str or 'Education'} recorded, though job mentions {', '.join(req_fields)}."
        else:
            if cand_lvl >= req_lvl:
                if field_ok:
                    sc = 100
                    st = "exceeds_or_meets_requirement" if cand_lvl > req_lvl else "meets_requirement"
                    nt = (
                        f"{cand_lvl_label or deg_str} satisfies or exceeds required {req_lvl_label}."
                        if cand_lvl > req_lvl
                        else f"{cand_lvl_label or deg_str} matches required {req_lvl_label}."
                    )
                else:
                    sc = 60
                    st = "level_met_field_differs"
                    nt = f"{cand_lvl_label or deg_str} meets degree level, but field ({field_str or 'unspecified'}) differs from {', '.join(req_fields)}."
            elif cand_lvl == req_lvl - 1 and field_ok:
                sc, st, nt = 65, "below_level_related_field", f"{cand_lvl_label or deg_str} is one level below requested {req_lvl_label} in a related area."
            elif cand_lvl > 0:
                sc, st, nt = 25, "below_requirement", f"{cand_lvl_label or deg_str} is below requested {req_lvl_label}."
            else:
                sc, st, nt = (70 if field_ok else 35), "unclassified_degree", f"Education listed ({deg_str}); level could not be matched cleanly against {req_lvl_label}."

        if sc >= best_score:
            best_score = sc
            best_status = st
            best_note = nt

    return {
        "status": best_status,
        "score": best_score,
        "mentioned_in_job": mentioned,
        "summary": best_note or "; ".join(details),
        "details": details,
    }


def compute_compatibility(
    job: Any,
    profile: Any,
    documents: List[Any],
    *,
    resume_ctx: Optional[Dict[str, Any]] = None,
    ai_cfg: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Authoritative universal compatibility calculation shared by Job Workspace, Intelligence, and Groq explainer."""
    reqs = extract_job_requirements_deterministically(job)
    req_pairs: List[Tuple[str, str]] = reqs["required_pairs"]
    pref_pairs: List[Tuple[str, str]] = reqs["preferred_pairs"]

    raw_resume_text = (resume_ctx or {}).get("extracted_text") or ""
    trust_report = build_trusted_scoring_resume_input(raw_resume_text)
    resume_text = trust_report["trusted_scoring_text"]
    evidence = collect_candidate_evidence(profile, resume_text=resume_text)

    matching_required: List[str] = []
    missing_required: List[str] = []
    matching_preferred: List[str] = []
    missing_preferred: List[str] = []
    resume_verified_matches: List[str] = []
    matched_keys: Set[str] = set()

    for canon_key, label in req_pairs:
        hit = _match_candidate_against_key(canon_key, label, evidence)
        if hit:
            disp, src = hit
            matching_required.append(disp)
            matched_keys.add(canon_key)
            if src == "resume_text":
                resume_verified_matches.append(disp)
        else:
            missing_required.append(canon_key if canon_key in _TAXONOMY_SET else label)

    for canon_key, label in pref_pairs:
        hit = _match_candidate_against_key(canon_key, label, evidence)
        if hit:
            disp, src = hit
            matching_preferred.append(disp)
            matched_keys.add(canon_key)
            if src == "resume_text":
                resume_verified_matches.append(disp)
        else:
            missing_preferred.append(canon_key if canon_key in _TAXONOMY_SET else label)

    # Deduplicated combined views for backwards compatibility & consistent counts
    matching_skills = list(dict.fromkeys(matching_required + matching_preferred))
    missing_skills = list(dict.fromkeys(missing_required + missing_preferred))

    n_req = len(req_pairs)
    n_pref = len(pref_pairs)
    if n_req > 0 and n_pref > 0:
        req_pct = (len(matching_required) / n_req) * 100.0
        pref_pct = (len(matching_preferred) / n_pref) * 100.0
        skills_match: Optional[int] = round(req_pct * 0.85 + pref_pct * 0.15)
    elif n_req > 0:
        skills_match = round((len(matching_required) / n_req) * 100.0)
    elif n_pref > 0:
        skills_match = round((len(matching_preferred) / n_pref) * 100.0)
    else:
        skills_match = None  # Insufficient requirements in job description — never fabricate 50%

    experiences = list(getattr(profile, "experiences", None) or []) if profile else []
    projects = list(getattr(profile, "projects", None) or []) if profile else []
    educations = list(getattr(profile, "educations", None) or []) if profile else []

    exp_eval = _evaluate_experience(experiences, projects, job, matched_keys, reqs["experience"])
    edu_eval = _evaluate_education(educations, reqs["education"])

    job_title_words = {w for w in re.findall(r"[a-z0-9]+", (getattr(job, "title", None) or "").lower()) if len(w) > 2}
    role_alignment: Optional[int] = None
    if profile and (getattr(profile, "target_role", None) or getattr(profile, "headline", None) or getattr(profile, "target_locations", None) or getattr(profile, "work_style", None)):
        ra = 0
        tr = (getattr(profile, "target_role", None) or "").lower()
        hl = (getattr(profile, "headline", None) or "").lower()
        if tr and any(w in tr for w in job_title_words):
            ra += 60
        elif hl and any(w in hl for w in job_title_words):
            ra += 50
        loc = (getattr(job, "location", None) or "").lower()
        t_locs = getattr(profile, "target_locations", None) or ""
        if t_locs and loc:
            tokens = [t.strip().lower() for t in t_locs.split(",") if t.strip()]
            if any(t in loc for t in tokens):
                ra += 40
        elif t_locs or getattr(profile, "work_style", None):
            ra += 25
        role_alignment = min(100, ra)

    # Determine data sufficiency cleanly (never claim a full score when job lacks requirements)
    has_profile_evidence = bool(evidence["skill_map"] or experiences or educations or projects or evidence["has_resume_text"])
    has_job_criteria = bool(n_req > 0 or n_pref > 0 or reqs["education"]["mentioned_in_job"] or reqs["experience"]["mentioned_in_job"])

    weighted_parts: List[Tuple[float, float]] = []
    if skills_match is not None:
        weighted_parts.append((float(skills_match), 0.50))
    if exp_eval["score"] is not None:
        weighted_parts.append((float(exp_eval["score"]), 0.25))
    if edu_eval["score"] is not None:
        weighted_parts.append((float(edu_eval["score"]), 0.15))
    if role_alignment is not None and has_job_criteria:
        weighted_parts.append((float(role_alignment), 0.10))

    if not has_job_criteria or not weighted_parts:
        score_status = "insufficient_data"
        data_sufficiency = "incomplete_job" if getattr(job, "description", None) else "insufficient_data"
        data_sufficiency_message = (
            "This job does not yet contain enough structured skill, experience, or education criteria to compute a reliable compatibility score."
        )
        match_score: Optional[int] = None
    elif not has_profile_evidence:
        score_status = "calculated"
        data_sufficiency = "incomplete_profile"
        data_sufficiency_message = (
            "Your Career Profile has no verified skills, work experience, education, or resume text yet. Missing items reflect unentered profile data rather than confirmed lack of ability."
        )
        total_w = sum(w for _, w in weighted_parts)
        match_score = round(sum(v * w for v, w in weighted_parts) / total_w)
    else:
        score_status = "calculated"
        data_sufficiency = "sufficient"
        data_sufficiency_message = "Calculated from verified profile/resume evidence and extracted job requirements."
        total_w = sum(w for _, w in weighted_parts)
        match_score = round(sum(v * w for v, w in weighted_parts) / total_w)

    # Recommended resume from actual uploaded resumes
    resumes = [d for d in documents if getattr(d, "category", None) == "resume"]
    recommended_resume = None
    if resumes:
        def _resume_score(doc: Any) -> Tuple[int, int]:
            name_l = (getattr(doc, "original_name", None) or getattr(doc, "filename", None) or "").lower()
            hits = sum(1 for w in job_title_words if w in name_l)
            return (hits, 1 if getattr(doc, "is_default", False) else 0)

        best_doc = max(resumes, key=_resume_score)
        recommended_resume = {
            "id": best_doc.id,
            "name": getattr(best_doc, "original_name", None) or getattr(best_doc, "filename", None),
            "is_default": bool(getattr(best_doc, "is_default", False)),
            "reason": "Default resume selected" if getattr(best_doc, "is_default", False) else "Closest filename match to role title",
        }

    if ai_cfg is None:
        from config import settings
        ai_cfg = settings.get_ai_config_status()
    ai_configured = bool(ai_cfg.get("configured"))

    explanation_parts = [
        f"Matched {len(matching_required)} of {n_req} required skill(s)"
        + (f" and {len(matching_preferred)} preferred skill(s)." if n_pref else "."),
    ]
    if missing_required:
        explanation_parts.append(f"Missing required skills: {', '.join(missing_required[:8])}.")
    if missing_preferred:
        explanation_parts.append(f"Missing preferred (optional) skills: {', '.join(missing_preferred[:6])}.")
    explanation_parts.append(exp_eval["summary"])
    explanation_parts.append(edu_eval["summary"])

    return {
        "engine_version": ENGINE_VERSION,
        "score_status": score_status,
        "data_sufficiency": data_sufficiency,
        "data_sufficiency_message": data_sufficiency_message,
        "match_score": match_score,
        "skills_match": skills_match,
        "experience_match": exp_eval["score"],
        "education_match": edu_eval["score"],
        "role_alignment": role_alignment,
        "matching_skills": matching_skills,
        "missing_skills": missing_skills,
        "matching_required_skills": matching_required,
        "missing_required_skills": missing_required,
        "matching_preferred_skills": matching_preferred,
        "missing_preferred_skills": missing_preferred,
        "resume_verified_matches": resume_verified_matches,
        "relevant_experience": exp_eval["relevant_entries"],
        "experience_alignment": exp_eval,
        "education_requirements": {
            "mentioned_in_job": edu_eval["mentioned_in_job"],
            "status": edu_eval["status"],
            "summary": edu_eval["summary"],
        },
        "education_alignment": edu_eval,
        "recommended_resume": recommended_resume,
        "explanation": " ".join(p for p in explanation_parts if p).strip(),
        "key_differences": [
            f"{len(missing_required)} missing required skill(s)" if missing_required else "All detected required skills matched",
            f"{len(missing_preferred)} missing preferred skill(s)" if missing_preferred else "No preferred skill gaps",
            exp_eval["summary"],
            edu_eval["summary"],
        ],
        "ai_provider": ai_cfg.get("provider"),
        "ai_model": ai_cfg.get("model"),
        "ai_service_configured": ai_configured,
        "ai_service_status": ai_cfg.get("status"),
        "ai_provider_status": "unavailable" if not ai_configured else "pending",
        "ai_explanation": None,
        "extracted_requirements": getattr(job, "extracted_requirements", None),
        "description_source": getattr(job, "description_source", None) or ("user_provided" if getattr(job, "description", None) else None),
        "is_ai_inferred": getattr(job, "description_source", None) == "ai_inferred",
        "candidate_fit_summary": getattr(job, "candidate_fit_summary", None),
        "ai_error": None if ai_configured else ai_cfg.get("reason"),
        "ai_cache_hit": False,
        "scoring_input_integrity": summarize_trust_integrity(trust_report),
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
    }
