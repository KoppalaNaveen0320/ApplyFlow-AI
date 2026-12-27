"""Universal URL Classification & Multi-Strategy Public Job Extraction Engine."""
from datetime import datetime, timezone
import hashlib
import html as html_lib
from html.parser import HTMLParser
import io
import json
import re
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urljoin, urlparse
import xml.etree.ElementTree as ET
import zipfile

import httpx
from pypdf import PdfReader

from services.url_security import SSRFError, safe_fetch_url


PORTAL_DOMAINS = {
    "linkedin.com": "LinkedIn",
    "indeed.com": "Indeed",
    "naukri.com": "Naukri",
    "internshala.com": "Internshala",
    "foundit.in": "Foundit",
    "monsterindia.com": "Foundit",
    "glassdoor.com": "Glassdoor",
    "glassdoor.co.in": "Glassdoor",
    "wellfound.com": "Wellfound",
    "angel.co": "Wellfound",
    "monster.com": "Monster",
}

ATS_DOMAINS = {
    "greenhouse.io": "Greenhouse",
    "lever.co": "Lever",
    "ashbyhq.com": "Ashby",
    "myworkdayjobs.com": "Workday",
    "workday.com": "Workday",
    "smartrecruiters.com": "SmartRecruiters",
    "icims.com": "iCIMS",
    "workable.com": "Workable",
    "jobvite.com": "Jobvite",
}

LOGIN_WALL_MARKERS = (
    "authwall",
    "sign in to view",
    "sign in to continue",
    "log in to continue",
    "please sign in",
    "member login",
    "request access",
    "you need permission",
    "google forms: sign-in",
)

# High-confidence HTML/DOM signatures that indicate an active CAPTCHA or anti-bot challenge gate
CAPTCHA_HTML_GATES = (
    "cf-browser-verification",
    "/cdn-cgi/challenge-platform",
    "attention required! | cloudflare",
    "unusual traffic from your computer network",
    "our systems have detected unusual traffic",
)

# Visible-text challenge phrases (matched AFTER stripping tags, scripts, styles, and attributes)
CAPTCHA_VISIBLE_PHRASES = (
    "verify you are human",
    "are you a robot",
    "i am not a robot",
    "complete the security check",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "please complete the captcha",
    "enter the characters you see",
    "please verify you're human",
)

APPLICANT_FIELD_MARKERS = (
    "email",
    "phone",
    "mobile",
    "contact number",
    "full name",
    "first name",
    "last name",
    "your name",
    "upload resume",
    "resume link",
    "cv",
    "linkedin",
    "github",
    "portfolio",
    "expected salary",
    "desired salary",
    "desired hourly",
    "current ctc",
    "notice period",
    "available start date",
    "date of birth",
    "gender",
    "address",
    "city",
    "roll number",
    "cgpa",
    "college name",
    "school name",
    "graduation year",
    "highest level of education",
    "most recent employer",
    "reason for leaving",
    "may we contact",
    "how did you hear",
    "legally authorized to work",
    "reliable transportation",
    "position you are applying",
    "type of employment desired",
    "work weekends",
    "brief description of duties",
    "consent",
    "agree",
    "certify",
    "declaration",
)

APPLICANT_QUESTION_PREFIXES = (
    "are you ",
    "do you ",
    "have you ",
    "would you ",
    "can you ",
    "could you ",
    "rate your ",
    "how did you ",
    "when can you ",
    "what is your ",
    "why do you ",
    "please provide your ",
    "enter your ",
)


def _match_domain(host: str, mapping: Dict[str, str]) -> Optional[str]:
    h = (host or "").lower().lstrip("www.")
    for dom, name in mapping.items():
        if h == dom or h.endswith(f".{dom}"):
            return name
    return None


def classify_job_url(raw_url: str) -> Dict[str, Any]:
    """Classify URL type, platform, domain, and likely access behavior before fetching."""
    parsed = urlparse((raw_url or "").strip())
    host = (parsed.hostname or "").lower().lstrip("www.")
    path_l = (parsed.path or "/").lower()
    qs = parse_qs(parsed.query)

    ats = _match_domain(host, ATS_DOMAINS)
    if ats:
        return {
            "url": raw_url,
            "domain": host,
            "platform": ats,
            "url_classification": "ats_job_posting",
            "public_likely": True,
            "auth_likely": False,
            "job_likely": True,
        }

    portal = _match_domain(host, PORTAL_DOMAINS)
    if portal:
        return {
            "url": raw_url,
            "domain": host,
            "platform": portal,
            "url_classification": "job_portal",
            "public_likely": portal not in ("LinkedIn",),
            "auth_likely": portal in ("LinkedIn",),
            "job_likely": True,
        }

    if host == "forms.gle" or (host == "goo.gl" and "/forms" in path_l):
        return {
            "url": raw_url,
            "domain": host,
            "platform": "Google Forms",
            "url_classification": "google_form",
            "public_likely": True,
            "auth_likely": False,
            "job_likely": False,
        }

    if host == "docs.google.com" and "/forms" in path_l:
        is_editor = "publish-editor" in (parsed.query or "").lower() or path_l.endswith("/edit")
        return {
            "url": raw_url,
            "domain": host,
            "platform": "Google Forms",
            "url_classification": "google_form",
            "public_likely": not path_l.endswith("/edit"),
            "auth_likely": is_editor,
            "job_likely": False,  # Forms may be questionnaires, surveys, or applications
        }

    if host in ("docs.google.com", "drive.google.com"):
        platform = "Google Docs" if "/document" in path_l else ("Google Sheets" if "/spreadsheets" in path_l else "Google Drive")
        return {
            "url": raw_url,
            "domain": host,
            "platform": platform,
            "url_classification": "google_document",
            "public_likely": True,
            "auth_likely": "/edit" in path_l,
            "job_likely": False,
        }

    if path_l.endswith(".pdf"):
        return {
            "url": raw_url,
            "domain": host,
            "platform": host or "Public PDF",
            "url_classification": "public_pdf",
            "public_likely": True,
            "auth_likely": False,
            "job_likely": True,
        }

    if path_l.endswith((".docx", ".doc", ".txt", ".rtf")):
        return {
            "url": raw_url,
            "domain": host,
            "platform": host or "Public Document",
            "url_classification": "public_document",
            "public_likely": True,
            "auth_likely": False,
            "job_likely": True,
        }

    if (
        host.startswith(("careers.", "jobs."))
        or any(tok in path_l for tok in ("/career", "/careers", "/jobs", "/job/", "/opening", "/position", "/role", "/intern", "/placement", "/campus"))
        or host.endswith((".edu", ".ac.in", ".edu.in"))
    ):
        is_campus = host.endswith((".edu", ".ac.in", ".edu.in")) or "placement" in path_l or "campus" in path_l
        return {
            "url": raw_url,
            "domain": host,
            "platform": host or "Company Career Site",
            "url_classification": "recruitment_announcement" if is_campus else "company_career_page",
            "public_likely": True,
            "auth_likely": False,
            "job_likely": True,
        }

    if "announcement" in path_l or "hiring" in path_l or "recruit" in path_l or ("id" in qs and "job" in parsed.query.lower()):
        return {
            "url": raw_url,
            "domain": host,
            "platform": host or "Web Page",
            "url_classification": "recruitment_announcement",
            "public_likely": True,
            "auth_likely": False,
            "job_likely": True,
        }

    return {
        "url": raw_url,
        "domain": host,
        "platform": host or "Web Page",
        "url_classification": "generic_web_page" if host else "unsupported_or_unknown",
        "public_likely": True,
        "auth_likely": False,
        "job_likely": False,
    }


class _CleanJobHtmlParser(HTMLParser):
    """Extracts JSON-LD, OpenGraph, headings, main content, and clean links while stripping nav/cookie/footer noise."""

    NOISE_TOKENS = {
        "cookie", "cookies", "consent", "navbar", "nav", "navigation",
        "footer", "site-footer", "sidebar", "left-sidebar", "right-sidebar",
        "breadcrumb", "breadcrumbs", "advert", "advertisement", "promo",
        "social-share", "cookie-banner", "cookie-consent", "main-nav",
    }
    JOB_CONTAINER_TOKENS = {
        "job-description", "job_description", "job-details", "posting-description",
        "posting-requirements", "job-posting", "role-description",
    }
    PROTECTED_TAGS = {"html", "body", "main", "article"}
    VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__()
        self.in_title = False
        self.in_ld_json = False
        self.skip_stack: List[str] = []
        self.main_depth = 0
        self.open_depth = 0
        self.job_depths: List[int] = []
        self.in_heading = False
        self.title_parts: List[str] = []
        self.main_parts: List[str] = []
        self.job_container_parts: List[str] = []
        self.body_parts: List[str] = []
        self.headings: List[str] = []
        self.ld_json_chunks: List[str] = []
        self._current_ld: List[str] = []
        self.meta: Dict[str, str] = {}
        self.links: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls_id_raw = f"{attr_map.get('class', '')} {attr_map.get('id', '')} {attr_map.get('role', '')}".lower()
        cls_tokens = {tok for tok in re.split(r"\s+", cls_id_raw.strip()) if tok}

        if tag_l == "script" and attr_map.get("type", "").lower() == "application/ld+json":
            self.in_ld_json = True
            self._current_ld = []
            self.skip_stack.append(tag_l)
            return

        if self.skip_stack:
            if tag_l not in self.VOID_TAGS:
                self.skip_stack.append(tag_l)
            return

        is_job_container = bool(cls_tokens & self.JOB_CONTAINER_TOKENS)
        # Never skip <body>, <main>, <article>, or recognized job-description containers on CSS class matches (e.g. "no-sidebar")
        is_noise = tag_l in ("script", "style", "noscript", "svg", "nav", "footer", "aside") or (
            tag_l not in self.PROTECTED_TAGS
            and not is_job_container
            and bool(cls_tokens & self.NOISE_TOKENS)
        )
        if is_noise:
            if tag_l not in self.VOID_TAGS:
                self.skip_stack.append(tag_l)
            return

        if tag_l not in self.VOID_TAGS:
            self.open_depth += 1
        if is_job_container:
            self.job_depths.append(self.open_depth)

        if tag_l == "title":
            self.in_title = True
        elif tag_l in ("main", "article") or attr_map.get("role", "").lower() == "main":
            self.main_depth += 1
        elif tag_l in ("h1", "h2", "h3"):
            self.in_heading = True
        elif tag_l == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").lower()
            content = html_lib.unescape(attr_map.get("content", "")).strip()
            if key and content:
                self.meta[key] = content
        elif tag_l == "a":
            href = attr_map.get("href", "").strip()
            if href.startswith(("http://", "https://")) and len(self.links) < 30:
                self.links.append(href)

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        if tag_l == "script" and self.in_ld_json:
            self.in_ld_json = False
            joined = "".join(self._current_ld).strip()
            if joined:
                self.ld_json_chunks.append(joined)
            self._current_ld = []
            if self.skip_stack:
                self.skip_stack.pop()
            return

        if self.skip_stack:
            for i in range(len(self.skip_stack) - 1, -1, -1):
                if self.skip_stack[i] == tag_l:
                    del self.skip_stack[i:]
                    break
            return

        if tag_l == "title":
            self.in_title = False
        elif tag_l in ("main", "article") and self.main_depth > 0:
            self.main_depth -= 1
        elif tag_l in ("h1", "h2", "h3"):
            self.in_heading = False

        if tag_l not in self.VOID_TAGS:
            if self.job_depths and self.open_depth <= self.job_depths[-1]:
                self.job_depths.pop()
            if self.open_depth > 0:
                self.open_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.in_ld_json:
            self._current_ld.append(data)
            return
        cleaned = " ".join(html_lib.unescape(data).split())
        if not cleaned:
            return
        if self.in_title:
            self.title_parts.append(cleaned)
        if self.skip_stack:
            return
        if self.in_heading:
            self.headings.append(cleaned)
        if self.job_depths:
            self.job_container_parts.append(cleaned)
        if self.main_depth > 0:
            self.main_parts.append(cleaned)
        self.body_parts.append(cleaned)


def _strip_html(raw: str) -> str:
    """Decode HTML entities safely (handling double-escaped ATS feeds) before removing HTML tags."""
    txt = html_lib.unescape(raw or "")
    if "&lt;" in txt or "&gt;" in txt:
        txt = html_lib.unescape(txt)
    txt = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", txt, flags=re.I | re.S)
    txt = re.sub(r"<li[^>]*>", "\n- ", txt, flags=re.I)
    txt = re.sub(r"<(br|p|div|h[1-6]|tr)[^>]*>", "\n", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    lines = [" ".join(line.split()) for line in txt.splitlines()]
    return "\n".join(line for line in lines if line).strip()


BOILERPLATE_START_PATTERNS = (
    r"^equal opportunity (?:employer|workplace)\b",
    r"^eeoc\b",
    r"^reasonable accommodation\b",
    r"^candidate privacy notice\b",
    r"^application limits\s*:",
    r"^notice to california (?:applicants|residents)\b",
    r"^e-?verify\b",
    r"^by applying for this job,\s*the candidate acknowledges\b",
    r"^accommodation[s]?\s+(?:policy|statement)\b",
)


def strip_non_job_boilerplate(text: str) -> str:
    """Trim legal/EEOC/privacy/accommodation boilerplate blocks for cleaner requirement extraction without modifying stored JD."""
    if not text:
        return ""
    lines = text.splitlines()
    kept: List[str] = []
    in_boilerplate = False
    job_heading_resume = re.compile(
        r"^(?:responsibilities|qualifications|requirements|required\s+(?:skills|qualifications|technical\s+skills)|"
        r"preferred\s+(?:skills|qualifications)|technical\s+tools|tools\s*&\s*technologies|"
        r"education(?:\s+requirements?)?|experience(?:\s+requirements?)?|skills|what\s+you(?:'ll)?\s+(?:need|do))\b",
        flags=re.I,
    )
    for line in lines:
        low = line.strip().lower()
        if in_boilerplate and job_heading_resume.match(low):
            in_boilerplate = False
        if re.match(r"^application limits\s*:", low):
            # Single-line notice; do not swallow subsequent lines
            continue
        if any(re.search(pat, low) for pat in BOILERPLATE_START_PATTERNS) or (
            "equal opportunity employer" in low and len(low) > 60
        ) or ("candidate privacy notice" in low and len(low) < 180):
            in_boilerplate = True
            continue
        if not in_boilerplate:
            kept.append(line)
    return "\n".join(kept).strip()


def _extract_jsonld_jobposting(chunks: List[str]) -> Dict[str, Optional[str]]:
    def _walk(node: Any) -> Optional[Dict[str, Any]]:
        if isinstance(node, dict):
            typ = node.get("@type")
            types = [typ] if isinstance(typ, str) else (typ if isinstance(typ, list) else [])
            if any(str(t).lower() == "jobposting" for t in types):
                return node
            for v in node.values():
                found = _walk(v)
                if found:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = _walk(item)
                if found:
                    return found
        return None

    for raw in chunks:
        try:
            parsed = json.loads(raw)
        except Exception:
            continue
        posting = _walk(parsed)
        if not posting:
            continue

        title = posting.get("title")
        org = posting.get("hiringOrganization")
        company = org.get("name") if isinstance(org, dict) else (org if isinstance(org, str) else None)
        desc = _strip_html(str(posting.get("description") or ""))

        location = None
        if str(posting.get("jobLocationType") or "").upper() == "TELECOMMUTE":
            location = "Remote"
        else:
            jl = posting.get("jobLocation")
            if isinstance(jl, list) and jl:
                jl = jl[0]
            if isinstance(jl, dict):
                addr = jl.get("address")
                if isinstance(addr, dict):
                    parts = [addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")]
                    location = ", ".join(str(p).strip() for p in parts if p) or None

        emp_type = posting.get("employmentType")
        if isinstance(emp_type, list):
            emp_type = ", ".join(str(e) for e in emp_type if e)

        return {
            "title": str(title).strip()[:255] if title else None,
            "company": str(company).strip()[:255] if company else None,
            "location": str(location).strip()[:255] if location else None,
            "employment_type": str(emp_type).strip()[:100] if emp_type else None,
            "description": desc[:10000] if desc else None,
        }
    return {}


def _strip_scripts_and_tags(raw_html: str) -> str:
    """Remove script/style blocks and HTML tags so invisible JS attributes do not trigger false text matches."""
    cleaned = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html or "", flags=re.I | re.S)
    cleaned = re.sub(r"<[^>]+>", " ", cleaned)
    return " ".join(cleaned.split())


def _has_genuine_captcha_challenge(status_code: int, final_url: str, raw_html: str, visible_lower: str) -> bool:
    """Detect reliable evidence of a CAPTCHA/bot challenge without false-positives on public forms/pages."""
    parsed = urlparse(final_url or "")
    final_host = (parsed.hostname or "").lower()
    final_path = (parsed.path or "").lower()
    html_lower = (raw_html or "").lower()

    # Google sorry / bot challenge URLs
    if final_host.startswith("ipv4.google.") or "/sorry/index" in final_path:
        return True

    # Strong Cloudflare / bot-interstitial HTML gates
    if any(gate in html_lower for gate in CAPTCHA_HTML_GATES):
        return True
    if "<title>just a moment...</title>" in html_lower and ("cloudflare" in html_lower or "cf-" in html_lower):
        return True

    # Normal public forms & structured job pages carry full payload even if Google embeds data-should-execute-invisible-captcha
    has_real_payload = "FB_PUBLIC_LOAD_DATA_" in (raw_html or "") or '"jobposting"' in html_lower or "'jobposting'" in html_lower
    if status_code == 200 and has_real_payload:
        return False

    # Visible human-verification challenge prompts
    if any(phrase in visible_lower for phrase in CAPTCHA_VISIBLE_PHRASES):
        return True

    # Widget containers (g-recaptcha / h-captcha / cf-turnstile) ONLY when paired with blocking status or thin interstitial page
    has_widget_div = bool(
        re.search(r"<(div|form|section)[^>]+class=[\"'][^\"']*\b(g-recaptcha|h-captcha|cf-turnstile)\b", raw_html or "", re.I)
    )
    if has_widget_div and (status_code in (403, 429, 503) or len(visible_lower) < 2500):
        return True

    return False


def _detect_access_restriction(status_code: int, final_url: str, raw_html: str) -> Optional[Tuple[str, str, str]]:
    """Return (extraction_status, access_restriction, reason) when target denies/gates access."""
    final_host = (urlparse(final_url).hostname or "").lower()
    visible_lower = _strip_scripts_and_tags(raw_html).lower()

    if "accounts.google.com" in final_host:
        return ("auth_required", "auth_required", "Authentication required: URL redirected to Google Sign-In.")

    if _has_genuine_captcha_challenge(status_code, final_url, raw_html, visible_lower):
        return ("captcha_restricted", "captcha_restricted", "CAPTCHA / bot verification gate detected on target page.")

    if status_code == 401:
        return ("auth_required", "auth_required", "Authentication required (HTTP 401).")

    if status_code in (403, 999):
        return (
            "auth_required",
            f"http_{status_code}",
            f"Access forbidden by target platform (HTTP {status_code}). Authentication or portal session is required.",
        )

    if status_code == 429:
        return (
            "failed",
            "rate_limited",
            "Target site rate-limited this request (HTTP 429). Please retry later or enter details manually.",
        )

    if status_code == 404:
        return ("failed", "http_404", "Job link returned HTTP 404 (not found or expired).")

    if status_code >= 500:
        return ("failed", f"http_{status_code}", f"Target site returned server error (HTTP {status_code}).")

    if "FB_PUBLIC_LOAD_DATA_" not in (raw_html or "") and any(m in visible_lower for m in LOGIN_WALL_MARKERS) and len(visible_lower) < 5000:
        return ("auth_required", "auth_required", "Target page requires user sign-in or permission before displaying details.")

    return None


def _build_metadata_dict(
    url_info: Dict[str, Any],
    *,
    canonical_url: Optional[str],
    extraction_method: str,
    extraction_status: str,
    source_classification: str,
    content_classification: str,
    confidence_level: str,
    fields_extracted: List[str],
    fields_unavailable: List[str],
    error_reason: Optional[str] = None,
    access_restriction: str = "none",
    sections_extracted: Optional[int] = None,
    source_bytes: bytes = b"",
    warnings: Optional[List[str]] = None,
    redirect_count: Optional[int] = None,
    extra_fields: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    meta = {
        "original_url": url_info["url"],
        "canonical_url": canonical_url or url_info["url"],
        "domain": url_info["domain"],
        "platform": url_info["platform"],
        "url_type": url_info["url_classification"],
        "extraction_method": extraction_method,
        "extraction_status": extraction_status,
        "source_classification": source_classification,
        "content_classification": content_classification,
        "confidence_level": confidence_level,
        "fields_extracted": fields_extracted,
        "fields_unavailable": fields_unavailable,
        "access_restriction": access_restriction,
        "sections_extracted": sections_extracted,
        "redirect_count": redirect_count,
        "source_content_hash": hashlib.sha256(source_bytes).hexdigest() if source_bytes else None,
        "error_reason": error_reason,
        "warnings": warnings or [],
        "extracted_at": datetime.now(timezone.utc).isoformat(),
    }
    if extra_fields:
        meta.update(extra_fields)
    return meta


def _extract_document_bytes(
    url_info: Dict[str, Any],
    raw_bytes: bytes,
    content_type: str,
    final_url: str,
) -> Dict[str, Any]:
    ct_l = (content_type or "").split(";")[0].strip().lower()
    path_l = (urlparse(final_url).path or "").lower()

    is_pdf = ct_l == "application/pdf" or path_l.endswith(".pdf") or raw_bytes.startswith(b"%PDF-")
    is_docx = (
        "wordprocessingml.document" in ct_l
        or path_l.endswith(".docx")
        or (raw_bytes.startswith(b"PK\x03\x04") and not path_l.endswith(".xlsx"))
    )
    is_txt = ct_l.startswith("text/plain") or ct_l == "text/csv" or path_l.endswith((".txt", ".csv"))

    extracted_text = ""
    warnings: List[str] = []
    method = "public_document"

    if is_pdf:
        method = "public_pdf"
        if not raw_bytes.lstrip().startswith(b"%PDF-"):
            return {
                "url_status": "valid",
                "extraction_status": "unsupported_format",
                "title": None,
                "company": None,
                "location": None,
                "description": None,
                "raw_text": "",
                "source_classification": "unknown",
                "metadata": _build_metadata_dict(
                    url_info,
                    canonical_url=final_url,
                    extraction_method=method,
                    extraction_status="unsupported_format",
                    source_classification="unknown",
                    content_classification="insufficient_job_information",
                    confidence_level="low",
                    fields_extracted=[],
                    fields_unavailable=["description", "title"],
                    error_reason="Invalid PDF file header.",
                    source_bytes=raw_bytes,
                ),
            }
        try:
            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [p.extract_text() or "" for p in reader.pages[:10]]
            extracted_text = "\n".join(p.strip() for p in pages if p.strip())
        except Exception as exc:
            extracted_text = ""
            warnings.append(f"PDF parsing warning: {exc}")

        if len(extracted_text.strip()) < 30:
            return {
                "url_status": "valid",
                "extraction_status": "partial",
                "title": None,
                "company": None,
                "location": None,
                "description": None,
                "raw_text": "",
                "source_classification": "unknown",
                "metadata": _build_metadata_dict(
                    url_info,
                    canonical_url=final_url,
                    extraction_method=method,
                    extraction_status="partial",
                    source_classification="unknown",
                    content_classification="insufficient_job_information",
                    confidence_level="low",
                    fields_extracted=[],
                    fields_unavailable=["description", "title"],
                    error_reason="Scanned or image-only PDF detected (no selectable text; OCR required).",
                    warnings=["Scanned/image-only PDF detected; OCR is not enabled."],
                    source_bytes=raw_bytes,
                ),
            }
    elif is_docx:
        method = "public_docx"
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                if "word/document.xml" not in zf.namelist():
                    raise ValueError("Missing word/document.xml")
                root = ET.fromstring(zf.read("word/document.xml"))
                blocks: List[str] = []
                # Extract both paragraphs and table rows cleanly
                for elem in root.iter():
                    if elem.tag.endswith("}p"):
                        p_texts = [t.text for t in elem.iter() if t.tag.endswith("}t") and t.text]
                        line = "".join(p_texts).strip()
                        if line:
                            blocks.append(line)
                extracted_text = "\n".join(blocks)
        except Exception:
            return {
                "url_status": "valid",
                "extraction_status": "unsupported_format",
                "title": None,
                "company": None,
                "location": None,
                "description": None,
                "raw_text": "",
                "source_classification": "unknown",
                "metadata": _build_metadata_dict(
                    url_info,
                    canonical_url=final_url,
                    extraction_method=method,
                    extraction_status="unsupported_format",
                    source_classification="unknown",
                    content_classification="insufficient_job_information",
                    confidence_level="low",
                    fields_extracted=[],
                    fields_unavailable=["description"],
                    error_reason="Malformed or unreadable DOCX archive.",
                    source_bytes=raw_bytes,
                ),
            }
    elif is_txt:
        method = "public_text"
        extracted_text = raw_bytes.decode("utf-8", errors="replace").strip()
    else:
        return {
            "url_status": "valid",
            "extraction_status": "unsupported_format",
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=final_url,
                extraction_method="public_document",
                extraction_status="unsupported_format",
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["description"],
                error_reason=f"Unsupported document format ({ct_l or 'unknown'}).",
                access_restriction="unsupported_format",
                source_bytes=raw_bytes,
            ),
        }

    lines = [l.strip() for l in extracted_text.splitlines() if l.strip()]
    guessed_title = lines[0][:180] if lines and len(lines[0]) < 120 else None
    clean_desc = extracted_text[:10000].strip()
    if len(clean_desc) < 40:
        return {
            "url_status": "valid",
            "extraction_status": "partial",
            "title": guessed_title,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": clean_desc,
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=final_url,
                extraction_method=method,
                extraction_status="partial",
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=["title"] if guessed_title else [],
                fields_unavailable=["description"],
                error_reason="Document contained too little text to form a job description.",
                warnings=warnings,
                source_bytes=raw_bytes,
            ),
        }

    return {
        "url_status": "valid",
        "extraction_status": "completed",
        "title": guessed_title,
        "company": None,
        "location": None,
        "description": clean_desc,
        "raw_text": clean_desc,
        "source_classification": "employer_verified",
        "metadata": _build_metadata_dict(
            url_info,
            canonical_url=final_url,
            extraction_method=method,
            extraction_status="completed",
            source_classification="employer_verified",
            content_classification="actual_job_description",
            confidence_level="high",
            fields_extracted=[f for f, v in [("title", guessed_title), ("description", clean_desc)] if v],
            fields_unavailable=["company", "location"],
            warnings=warnings,
            source_bytes=raw_bytes,
        ),
    }


def _clean_google_form_title(raw_title: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
    """Return (clean_job_title, raw_form_title) from a Google Form header without fabricating missing data."""
    if not raw_title:
        return None, None
    orig = " ".join(str(raw_title).split()).strip()
    if not orig or orig.lower() in ("untitled form", "google forms", "google forms: sign-in"):
        return None, None
    cleaned = re.sub(r"^copy of\s+", "", orig, flags=re.I).strip()
    cleaned = re.sub(
        r"\s+(?:job\s+application|application|hiring|recruitment|candidate\s+interest|registration)\s+form$",
        "",
        cleaned,
        flags=re.I,
    ).strip(" -–—:|")
    job_title = (cleaned if len(cleaned) >= 2 else orig)[:255]
    return job_title, orig[:255]


def _extract_labeled_job_fields(text: str) -> Dict[str, Optional[str]]:
    """Extract explicitly labeled metadata (Company, Location, Employment Type, Salary, Experience) from employer text."""
    out: Dict[str, Optional[str]] = {
        "company": None,
        "location": None,
        "employment_type": None,
        "salary": None,
        "experience": None,
    }
    patterns = {
        "company": r"(?:^|\n)\s*(?:company|organization|employer|hiring company)\s*[:\-]\s*([^\n]{2,120})",
        "location": r"(?:^|\n)\s*(?:location|work location|job location|office)\s*[:\-]\s*([^\n]{2,120})",
        "employment_type": r"(?:^|\n)\s*(?:employment type|job type|role type)\s*[:\-]\s*([^\n]{2,80})",
        "salary": r"(?:^|\n)\s*(?:salary|compensation|pay range|stipend|ctc)\s*[:\-]\s*([^\n]{2,120})",
        "experience": r"(?:^|\n)\s*(?:experience required|experience|years of experience)\s*[:\-]\s*([^\n]{2,120})",
    }
    for key, pat in patterns.items():
        m = re.search(pat, text or "", flags=re.I)
        if m:
            out[key] = m.group(1).strip()[:255]
    return out


def _is_applicant_question(q_title: str, q_desc: str) -> bool:
    combined = f"{q_title} {q_desc}".strip().lower()
    if len(q_desc) >= 180:
        return False
    if any(marker in combined for marker in APPLICANT_FIELD_MARKERS):
        return True
    if any(combined.startswith(prefix) for prefix in APPLICANT_QUESTION_PREFIXES):
        return True
    return False


def _parse_google_form_response(url_info: Dict[str, Any], resp: Dict[str, Any]) -> Dict[str, Any]:
    """Parse an already-fetched public Google Form response into structured provenance without submitting forms."""
    final_url = str(resp.get("final_url") or url_info["url"])
    redirect_count = int(resp.get("redirect_count") or 0)
    html = str(resp.get("text") or "")

    # If forms.gle resolved to an /edit link or non-form target, handle accurately
    final_parsed = urlparse(final_url)
    if (final_parsed.path or "").lower().endswith("/edit"):
        return {
            "url_status": "inaccessible",
            "extraction_status": "auth_required",
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=final_url,
                extraction_method="google_forms_responder",
                extraction_status="auth_required",
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["title", "description"],
                access_restriction="auth_required",
                redirect_count=redirect_count,
                error_reason="Google Forms link resolved to a creator /edit URL requiring authentication.",
                source_bytes=bytes(resp.get("content") or b""),
            ),
        }

    restricted = _detect_access_restriction(int(resp["status_code"]), final_url, html)
    if restricted:
        st_code, acc_code, reason = restricted
        return {
            "url_status": "inaccessible",
            "extraction_status": st_code,
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=final_url,
                extraction_method="google_forms_responder",
                extraction_status=st_code,
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["title", "description"],
                access_restriction=acc_code,
                redirect_count=redirect_count,
                error_reason=reason,
                source_bytes=bytes(resp.get("content") or b""),
            ),
        }

    m = re.search(r"FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.*?\])\s*;\s*(?:</script>|var\s)", html, re.S) or re.search(
        r"FB_PUBLIC_LOAD_DATA_\s*=\s*(\[.*?\])\s*;", html, re.S
    )
    raw_form_title: Optional[str] = None
    clean_title: Optional[str] = None
    form_desc: str = ""
    section_titles: List[str] = []
    employer_blocks: List[str] = []
    applicant_fields: List[str] = []
    non_applicant_questions: List[str] = []
    embedded_links: List[str] = []

    if m:
        try:
            data = json.loads(m.group(1))
            form_meta = data[1] if isinstance(data, list) and len(data) > 1 and isinstance(data[1], list) else []
            cand_title = (form_meta[8] if len(form_meta) > 8 and form_meta[8] else None) or (data[3] if len(data) > 3 else None)
            clean_title, raw_form_title = _clean_google_form_title(cand_title)
            if len(form_meta) > 0 and isinstance(form_meta[0], str) and form_meta[0].strip():
                form_desc = form_meta[0].strip()

            items = form_meta[1] if len(form_meta) > 1 and isinstance(form_meta[1], list) else []
            section_count = 1
            for item in items:
                if not isinstance(item, list) or len(item) < 4:
                    continue
                q_title = str(item[1] or "").strip()
                q_desc = str(item[2] or "").strip()
                q_type = item[3]
                if q_type == 8:  # Section break header + optional description
                    section_count += 1
                    sec_label = f"Section {section_count}: {q_title}" + (f" — {q_desc}" if q_desc else "")
                    section_titles.append(sec_label)
                    if q_desc:
                        employer_blocks.append(f"{q_title}:\n{q_desc}" if q_title else q_desc)
                    continue
                if q_type == 6:  # Non-input Title & Description informational block
                    block = f"{q_title}:\n{q_desc}" if (q_title and q_desc) else (q_desc or q_title)
                    if block.strip():
                        employer_blocks.append(block.strip())
                    continue

                if _is_applicant_question(q_title, q_desc):
                    if q_title:
                        applicant_fields.append(q_title)
                else:
                    line = q_title + (f": {q_desc}" if q_desc else "")
                    if line.strip():
                        non_applicant_questions.append(line)
        except Exception:
            pass

    # Fallback OpenGraph / <title> parsing if FB_PUBLIC_LOAD_DATA_ absent or incomplete
    parser = _CleanJobHtmlParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    if not clean_title:
        og_t = parser.meta.get("og:title") or " ".join(parser.title_parts).strip()
        clean_title, raw_form_title = _clean_google_form_title(og_t)
    if not form_desc:
        og_d = (parser.meta.get("og:description") or parser.meta.get("description") or "").strip()
        if og_d and "create and analyze" not in og_d.lower():
            form_desc = og_d
    embedded_links = [lk for lk in parser.links if "google.com" not in lk and "gstatic.com" not in lk]

    employer_text_combined = "\n\n".join(part for part in [form_desc, *employer_blocks] if part and part.strip()).strip()
    labeled = _extract_labeled_job_fields(employer_text_combined)
    company = labeled["company"]
    location = labeled["location"]

    raw_combined = "\n".join(
        part
        for part in [
            f"Form Title: {raw_form_title or clean_title}" if (raw_form_title or clean_title) else "",
            f"Form Description:\n{form_desc}" if form_desc else "",
            "Sections:\n" + "\n".join(section_titles) if section_titles else "",
            "Employer Information Blocks:\n" + "\n\n".join(employer_blocks) if employer_blocks else "",
            f"Non-Intake Prompts ({len(non_applicant_questions)}): " + "; ".join(non_applicant_questions[:8]) if non_applicant_questions else "",
            f"Applicant Input Fields ({len(applicant_fields)}): " + ", ".join(applicant_fields[:12]) if applicant_fields else "",
            "Public Links: " + ", ".join(embedded_links[:5]) if embedded_links else "",
        ]
        if part
    )

    extra_meta = {
        "form_title": raw_form_title,
        "employment_type": labeled["employment_type"],
        "salary_or_compensation": labeled["salary"],
        "experience_range": labeled["experience"],
        "applicant_field_count": len(applicant_fields),
        "screening_topics": [s.replace("Section ", "").split(":", 1)[-1].strip() for s in section_titles if s][:8],
    }

    if len(employer_text_combined) >= 100:
        fields_ok = [
            f
            for f, v in [
                ("title", clean_title),
                ("company", company),
                ("location", location),
                ("employment_type", labeled["employment_type"]),
                ("salary", labeled["salary"]),
                ("description", employer_text_combined),
            ]
            if v
        ]
        fields_missing = [f for f in ("company", "location", "employment_type", "salary") if f not in fields_ok]
        return {
            "url_status": "valid",
            "extraction_status": "completed",
            "title": clean_title,
            "company": company,
            "location": location,
            "description": employer_text_combined[:10000],
            "raw_text": raw_combined[:10000],
            "source_classification": "employer_verified",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=final_url,
                extraction_method="google_forms_responder",
                extraction_status="completed",
                source_classification="employer_verified",
                content_classification="actual_job_description",
                confidence_level="high" if m and len(employer_text_combined) >= 200 else "medium",
                fields_extracted=fields_ok,
                fields_unavailable=fields_missing,
                sections_extracted=max(1, len(section_titles) + 1),
                redirect_count=redirect_count,
                extra_fields=extra_meta,
                source_bytes=bytes(resp.get("content") or b""),
            ),
        }

    # Public form reached, title / sections extracted, but questions are applicant intake only
    if clean_title:
        err = (
            f"Public Google Form extracted ('{clean_title}'), containing {len(applicant_fields)} applicant question(s) "
            "and no full employer job description. Click Generate AI description to infer role expectations or paste details manually."
        )
        fields_ok = [
            f
            for f, v in [
                ("title", clean_title),
                ("company", company),
                ("location", location),
                ("employment_type", labeled["employment_type"]),
                ("salary", labeled["salary"]),
            ]
            if v
        ]
        return {
            "url_status": "valid",
            "extraction_status": "partial",
            "title": clean_title,
            "company": company,
            "location": location,
            "description": None,
            "raw_text": raw_combined[:10000],
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=final_url,
                extraction_method="google_forms_responder",
                extraction_status="partial",
                source_classification="unknown",
                content_classification="job_application_form" if applicant_fields else "insufficient_job_information",
                confidence_level="medium",
                fields_extracted=fields_ok,
                fields_unavailable=[f for f in ("description", "company", "location") if f not in fields_ok],
                sections_extracted=max(1, len(section_titles) + 1) if m else None,
                redirect_count=redirect_count,
                error_reason=err,
                extra_fields=extra_meta,
                source_bytes=bytes(resp.get("content") or b""),
            ),
        }

    err = (
        "Google Form contains applicant intake fields only and no job title or employer job description."
        if applicant_fields
        else "Public Google Form did not expose a job title or employer job description."
    )
    return {
        "url_status": "valid",
        "extraction_status": "title_required",
        "title": None,
        "company": company,
        "location": location,
        "description": None,
        "raw_text": raw_combined[:10000],
        "source_classification": "unknown",
        "metadata": _build_metadata_dict(
            url_info,
            canonical_url=final_url,
            extraction_method="google_forms_responder",
            extraction_status="title_required",
            source_classification="unknown",
            content_classification="job_application_form" if applicant_fields else "insufficient_job_information",
            confidence_level="low",
            fields_extracted=[],
            fields_unavailable=["title", "description", "company", "location"],
            sections_extracted=max(1, len(section_titles) + 1) if m else None,
            redirect_count=redirect_count,
            error_reason=err,
            extra_fields=extra_meta,
            source_bytes=bytes(resp.get("content") or b""),
        ),
    }


def _extract_google_form(
    url_info: Dict[str, Any],
    fetcher: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """Dedicated Google Forms / forms.gle responder adapter (read-only, follows verified redirects safely)."""
    target_url = url_info["url"]
    parsed = urlparse(target_url)
    host_l = (parsed.hostname or "").lower()
    if parsed.path.lower().endswith("/edit"):
        return {
            "url_status": "inaccessible",
            "extraction_status": "auth_required",
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=target_url,
                extraction_method="google_forms_responder",
                extraction_status="auth_required",
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["title", "description"],
                access_restriction="auth_required",
                error_reason="Private Google Forms /edit URLs require creator authentication.",
            ),
        }

    # For docs.google.com/forms?usp=publish-editor, normalize away publish-editor parameter; preserve forms.gle short URL path
    if host_l == "docs.google.com" and "publish-editor" in (parsed.query or "").lower():
        fetch_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
    else:
        fetch_url = target_url

    resp = fetcher(fetch_url)
    final_url = str(resp.get("final_url") or fetch_url)
    final_info = classify_job_url(final_url)

    # If a short URL redirected outside Google Forms (e.g. Google Docs, PDF, or career page), route appropriately without double-fetch
    if final_info["url_classification"] not in ("google_form",) and "FB_PUBLIC_LOAD_DATA_" not in str(resp.get("text") or ""):
        return _extract_from_fetched_response(url_info, resp, resolved_info=final_info)

    return _parse_google_form_response(url_info, resp)


def _extract_google_document(
    url_info: Dict[str, Any],
    fetcher: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    """Read-only Google Docs / Sheets / Drive public export extractor."""
    url = url_info["url"]
    parsed = urlparse(url)
    path = parsed.path or ""

    doc_match = re.search(r"/document/d/([A-Za-z0-9_-]+)", path)
    sheet_match = re.search(r"/spreadsheets/d/([A-Za-z0-9_-]+)", path)
    drive_match = re.search(r"/file/d/([A-Za-z0-9_-]+)", path)

    if doc_match:
        export_url = f"https://docs.google.com/document/d/{doc_match.group(1)}/export?format=txt"
        method = "google_docs_export"
    elif sheet_match:
        export_url = f"https://docs.google.com/spreadsheets/d/{sheet_match.group(1)}/export?format=csv"
        method = "google_sheets_export"
    elif drive_match:
        export_url = f"https://drive.google.com/uc?export=download&id={drive_match.group(1)}"
        method = "google_drive_public"
    else:
        return _extract_generic_page_via_fetch(url_info, fetcher)

    resp = fetcher(export_url)
    restricted = _detect_access_restriction(int(resp["status_code"]), str(resp["final_url"]), str(resp["text"]))
    if restricted:
        st_code, acc_code, reason = restricted
        return {
            "url_status": "inaccessible",
            "extraction_status": st_code,
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=url,
                extraction_method=method,
                extraction_status=st_code,
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["title", "description"],
                access_restriction=acc_code,
                redirect_count=int(resp.get("redirect_count") or 0),
                error_reason=reason,
                source_bytes=resp["content"],
            ),
        }

    ct = str(resp["content_type"]).lower()
    if "text/html" in ct and drive_match and ("virus scan warning" in str(resp["text"]).lower() or "download anyway" in str(resp["text"]).lower()):
        return {
            "url_status": "inaccessible",
            "extraction_status": "auth_required",
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=url,
                extraction_method=method,
                extraction_status="auth_required",
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["description"],
                access_restriction="auth_required",
                error_reason="Google Drive requires interactive confirmation or authorization to download this file.",
            ),
        }

    # Treat returned bytes through document extractor (plain txt for Docs, csv/txt for Sheets, PDF/DOCX/TXT for Drive)
    doc_res = _extract_document_bytes(url_info, bytes(resp["content"]), str(resp["content_type"]), export_url)
    doc_res["metadata"]["extraction_method"] = method
    doc_res["metadata"]["canonical_url"] = url
    return doc_res


def _extract_greenhouse_or_lever(
    url_info: Dict[str, Any],
    fetcher: Callable[..., Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Official public JSON API adapters for Greenhouse and Lever job boards."""
    parsed = urlparse(url_info["url"])
    host = (parsed.hostname or "").lower()
    parts = [p for p in parsed.path.split("/") if p]

    if "greenhouse.io" in host and len(parts) >= 3 and parts[1] == "jobs":
        board, job_id = parts[0], parts[2]
        api_url = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}"
        try:
            resp = fetcher(api_url)
            if resp["status_code"] == 200:
                payload = json.loads(str(resp["text"]))
                title = payload.get("title")
                loc = (payload.get("location") or {}).get("name") if isinstance(payload.get("location"), dict) else None
                desc = _strip_html(str(payload.get("content") or ""))
                company = board.replace("-", " ").title()
                if desc and len(desc) >= 40:
                    return {
                        "url_status": "valid",
                        "extraction_status": "completed",
                        "title": str(title)[:255] if title else None,
                        "company": company[:255],
                        "location": str(loc)[:255] if loc else None,
                        "description": desc[:10000],
                        "raw_text": desc[:10000],
                        "source_classification": "employer_verified",
                        "metadata": _build_metadata_dict(
                            url_info,
                            canonical_url=url_info["url"],
                            extraction_method="greenhouse_public_api",
                            extraction_status="completed",
                            source_classification="employer_verified",
                            content_classification="actual_job_description",
                            confidence_level="high",
                            fields_extracted=[f for f, v in [("title", title), ("company", company), ("location", loc), ("description", desc)] if v],
                            fields_unavailable=[],
                            source_bytes=resp["content"],
                        ),
                    }
        except Exception:
            pass

    if "lever.co" in host and len(parts) >= 2:
        company_slug, posting_id = parts[0], parts[1]
        api_url = f"https://api.lever.co/v0/postings/{company_slug}/{posting_id}"
        try:
            resp = fetcher(api_url)
            if resp["status_code"] == 200:
                payload = json.loads(str(resp["text"]))
                title = payload.get("text")
                cats = payload.get("categories") or {}
                loc = cats.get("location")
                sections = [payload.get("descriptionPlain") or _strip_html(str(payload.get("description") or ""))]
                for lst in payload.get("lists") or []:
                    sections.append(f"{lst.get('text', '')}\n{_strip_html(str(lst.get('content', '')))}")
                sections.append(payload.get("additionalPlain") or "")
                desc = "\n\n".join(s.strip() for s in sections if s and s.strip())
                company = company_slug.replace("-", " ").title()
                if desc and len(desc) >= 40:
                    return {
                        "url_status": "valid",
                        "extraction_status": "completed",
                        "title": str(title)[:255] if title else None,
                        "company": company[:255],
                        "location": str(loc)[:255] if loc else None,
                        "description": desc[:10000],
                        "raw_text": desc[:10000],
                        "source_classification": "employer_verified",
                        "metadata": _build_metadata_dict(
                            url_info,
                            canonical_url=url_info["url"],
                            extraction_method="lever_public_api",
                            extraction_status="completed",
                            source_classification="employer_verified",
                            content_classification="actual_job_description",
                            confidence_level="high",
                            fields_extracted=[f for f, v in [("title", title), ("company", company), ("location", loc), ("description", desc)] if v],
                            fields_unavailable=[],
                            source_bytes=resp["content"],
                        ),
                    }
        except Exception:
            pass
    return None


def _extract_from_fetched_response(
    url_info: Dict[str, Any],
    resp: Dict[str, Any],
    resolved_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Process an already-fetched HTTP response, supporting post-redirect Google Forms/docs/documents/HTML."""
    status_code = int(resp["status_code"])
    final_url = str(resp.get("final_url") or url_info["url"])
    redirect_count = int(resp.get("redirect_count") or 0)
    ct = str(resp.get("content_type") or "").lower()
    body = str(resp.get("text") or "")

    eff_info = resolved_info or classify_job_url(final_url)
    # Check non-HTML public documents first (PDF/DOCX/TXT returned at generic URL)
    if (
        ct.startswith("application/pdf")
        or "wordprocessingml.document" in ct
        or ct.startswith("text/plain")
        or bytes(resp.get("content") or b"").startswith((b"%PDF-", b"PK\x03\x04"))
    ) and status_code == 200:
        doc_res = _extract_document_bytes(url_info, bytes(resp["content"]), str(resp["content_type"]), final_url)
        doc_res["metadata"]["redirect_count"] = redirect_count
        return doc_res

    # Re-dispatch if redirect landed on a Google Form (e.g. short links -> docs.google.com/forms/...)
    if eff_info["url_classification"] == "google_form" or "FB_PUBLIC_LOAD_DATA_" in body:
        merged_info = {**url_info, "platform": "Google Forms", "url_classification": "google_form"}
        return _parse_google_form_response(merged_info, resp)

    restricted = _detect_access_restriction(status_code, final_url, body)
    if restricted:
        st_code, acc_code, reason = restricted
        return {
            "url_status": "inaccessible",
            "extraction_status": st_code,
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=final_url,
                extraction_method="html_generic",
                extraction_status=st_code,
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["title", "company", "description"],
                access_restriction=acc_code,
                redirect_count=redirect_count,
                error_reason=reason,
                source_bytes=bytes(resp.get("content") or b""),
            ),
        }

    parser = _CleanJobHtmlParser()
    try:
        parser.feed(body)
    except Exception:
        pass

    ld = _extract_jsonld_jobposting(parser.ld_json_chunks)
    raw_title = ld.get("title") or parser.meta.get("og:title") or " ".join(parser.title_parts).strip() or None
    company = ld.get("company") or parser.meta.get("og:site_name") or None
    location = ld.get("location") or None

    if raw_title and not company and " - " in raw_title:
        parts = [p.strip() for p in raw_title.split(" - ") if p.strip()]
        if len(parts) >= 2:
            raw_title, company = parts[0], parts[-1]
    elif raw_title and not company and " at " in raw_title:
        parts = [p.strip() for p in raw_title.split(" at ", 1)]
        if len(parts) == 2:
            raw_title, company = parts[0], parts[1]

    meta_desc = parser.meta.get("description") or parser.meta.get("og:description") or ""
    job_container_text = " ".join(parser.job_container_parts).strip()
    main_text = " ".join(parser.main_parts).strip()
    body_text = " ".join(parser.body_parts).strip()
    preferred_html_text = (
        job_container_text
        if len(job_container_text) >= 80
        else (main_text if len(main_text) >= 120 else (body_text if len(body_text) >= 140 else meta_desc))
    )
    semantic_desc = ld.get("description") or preferred_html_text
    semantic_desc = semantic_desc.strip()[:10000] if semantic_desc else ""
    if not location and semantic_desc:
        loc_m = re.search(
            r"\bLocation:\s*([A-Za-z0-9 ,._\-/]{3,80}?)(?:\s{2,}|\s+(?:Job Family|Worker Type|Pay Rate|Career Level|Job ID|Department|Employment Type|Date Posted|Apply)\b|\n|$)",
            semantic_desc,
        )
        if loc_m:
            location = loc_m.group(1).strip(" .,-|")[:255] or None
    method = (
        "jsonld_jobposting"
        if ld.get("description")
        else ("html_main_content" if (len(job_container_text) >= 80 or len(main_text) >= 120) else "html_generic")
    )

    if len(semantic_desc) < 40:
        return {
            "url_status": "valid",
            "extraction_status": "partial" if raw_title else "failed",
            "title": raw_title[:255] if raw_title else None,
            "company": company[:255] if company else None,
            "location": location[:255] if location else None,
            "description": None,
            "raw_text": meta_desc or body_text[:2000],
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=final_url,
                extraction_method=method,
                extraction_status="partial" if raw_title else "failed",
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[f for f, v in [("title", raw_title), ("company", company), ("location", location)] if v],
                fields_unavailable=["description"],
                redirect_count=redirect_count,
                error_reason="Page loaded, but sufficient job description text could not be extracted.",
                source_bytes=bytes(resp.get("content") or b""),
            ),
        }

    return {
        "url_status": "valid",
        "extraction_status": "completed",
        "title": raw_title[:255] if raw_title else None,
        "company": company[:255] if company else None,
        "location": location[:255] if location else None,
        "description": semantic_desc,
        "raw_text": semantic_desc,
        "source_classification": "employer_verified",
        "metadata": _build_metadata_dict(
            url_info,
            canonical_url=final_url,
            extraction_method=method,
            extraction_status="completed",
            source_classification="employer_verified",
            content_classification="actual_job_description",
            confidence_level="high" if ld.get("description") else "medium",
            fields_extracted=[f for f, v in [("title", raw_title), ("company", company), ("location", location), ("description", semantic_desc)] if v],
            fields_unavailable=[f for f, v in [("company", company), ("location", location)] if not v],
            redirect_count=redirect_count,
            source_bytes=bytes(resp.get("content") or b""),
        ),
    }


def _find_linked_job_detail_url(base_url: str, links: List[str]) -> Optional[str]:
    """Find a same-host JobDetail/posting link from an application-method stub page (e.g. Avature)."""
    base_parsed = urlparse(base_url or "")
    base_host = (base_parsed.hostname or "").lower().lstrip("www.")
    if not base_host:
        return None
    base_qs = parse_qs(base_parsed.query or "")
    job_id = (base_qs.get("jobId") or base_qs.get("jobid") or base_qs.get("id") or [""])[0].strip()

    candidates: List[Tuple[int, str]] = []
    for raw_href in links or []:
        href = (raw_href or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = urljoin(base_url, href)
        p = urlparse(full)
        if p.scheme not in ("http", "https"):
            continue
        if (p.hostname or "").lower().lstrip("www.") != base_host:
            continue
        path_l = (p.path or "").lower()
        if "jobdetail" in path_l or "/job/" in path_l or "/posting/" in path_l:
            score = 2 if (job_id and job_id in full) else 1
            candidates.append((score, full))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    return candidates[0][1]


def _extract_generic_page_via_fetch(
    url_info: Dict[str, Any],
    fetcher: Callable[..., Dict[str, Any]],
) -> Dict[str, Any]:
    resp = fetcher(url_info["url"])
    result = _extract_from_fetched_response(url_info, resp)

    # If the user pasted an apply-method stub (e.g. Avature ApplicationMethods?jobId=...),
    # follow one same-host JobDetail link to pull the official full job description.
    body = str(resp.get("text") or "")
    final_url = str(resp.get("final_url") or url_info["url"])
    path_l = (urlparse(final_url).path or "").lower()
    is_apply_stub = "applicationmethod" in path_l or path_l.endswith("/apply")
    desc_len = len((result.get("description") or "").strip())
    if body and (is_apply_stub or desc_len < 120):
        parser = _CleanJobHtmlParser()
        try:
            parser.feed(body)
        except Exception:
            pass
        detail_url = _find_linked_job_detail_url(final_url, parser.links)
        if detail_url and detail_url != final_url:
            try:
                detail_resp = fetcher(detail_url)
                detail_res = _extract_from_fetched_response(url_info, detail_resp)
                if detail_res.get("description") and len(str(detail_res["description"])) > desc_len:
                    # Preserve clean company/title from stub if detail page omitted them
                    if not detail_res.get("company") and result.get("company"):
                        detail_res["company"] = result["company"]
                    if not detail_res.get("title") and result.get("title"):
                        detail_res["title"] = result["title"]
                    # Clean Avature "Applying to Intern | Harman" style title suffixes if present
                    t = (detail_res.get("title") or "").strip()
                    t = re.sub(r"^applying\s+to\s+", "", t, flags=re.I).strip()
                    if " | " in t:
                        t = t.split(" | ", 1)[0].strip()
                    detail_res["title"] = t[:255] if t else detail_res.get("title")
                    return detail_res
            except Exception:
                pass
    return result


def extract_from_url(
    raw_url: str,
    fetcher: Optional[Callable[..., Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run URL classification and the matching extraction adapter with full SSRF defense and provenance."""
    url_info = classify_job_url(raw_url)
    cls_type = url_info["url_classification"]
    fetch_fn = fetcher or safe_fetch_url

    try:
        if cls_type == "ats_job_posting":
            ats_res = _extract_greenhouse_or_lever(url_info, fetch_fn)
            if ats_res is not None:
                return ats_res
            return _extract_generic_page_via_fetch(url_info, fetch_fn)

        if cls_type == "google_form":
            return _extract_google_form(url_info, fetch_fn)

        if cls_type == "google_document":
            return _extract_google_document(url_info, fetch_fn)

        return _extract_generic_page_via_fetch(url_info, fetch_fn)
    except SSRFError as sec_err:
        if sec_err.code in ("redirect_loop", "too_many_redirects", "redirect_failed"):
            u_stat, e_stat, method = "inaccessible", "redirect_failed", "redirect_error"
        elif sec_err.code == "network_timeout":
            u_stat, e_stat, method = "inaccessible", "network_timeout", "network_timeout"
        elif sec_err.code in ("connection_error", "tls_error"):
            u_stat, e_stat, method = "unreachable", "failed", sec_err.code
        elif sec_err.code in ("unsupported_mime",):
            u_stat, e_stat, method = "invalid", "unsupported_format", "security_blocked"
        else:
            u_stat, e_stat, method = "invalid", "failed", "security_blocked"

        return {
            "url_status": u_stat,
            "extraction_status": e_stat,
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=raw_url,
                extraction_method=method,
                extraction_status=e_stat,
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["title", "company", "location", "description"],
                access_restriction=sec_err.code,
                error_reason=sec_err.message,
            ),
        }
    except (TimeoutError, httpx.TimeoutException) as exc:
        return {
            "url_status": "inaccessible",
            "extraction_status": "network_timeout",
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=raw_url,
                extraction_method="network_timeout",
                extraction_status="network_timeout",
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["title", "company", "location", "description"],
                access_restriction="network_timeout",
                error_reason=f"Network request timed out while fetching URL ({type(exc).__name__}).",
            ),
        }
    except Exception as exc:
        return {
            "url_status": "inaccessible",
            "extraction_status": "failed",
            "title": None,
            "company": None,
            "location": None,
            "description": None,
            "raw_text": "",
            "source_classification": "unknown",
            "metadata": _build_metadata_dict(
                url_info,
                canonical_url=raw_url,
                extraction_method="network_error",
                extraction_status="failed",
                source_classification="unknown",
                content_classification="insufficient_job_information",
                confidence_level="low",
                fields_extracted=[],
                fields_unavailable=["title", "company", "location", "description"],
                access_restriction="network_error",
                error_reason="Could not connect to the job website right now. Check that the link opens in your browser, retry extraction, or enter the job title manually.",
            ),
        }
