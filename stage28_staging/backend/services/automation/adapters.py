"""Modular platform adapters for the Automated Multi-Job Application Engine (Phase 5.8).

Adapters classify job/ATS pages, detect authentication/CAPTCHA/MFA gates, discover
application form semantics, recognize multi-step navigation & submit actions, and extract
genuine post-submission confirmation evidence (never fabricating confirmations).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse


CAPTCHA_MARKERS = (
    "verify you are human",
    "i am not a robot",
    "complete the captcha",
    "prove you are not a robot",
    "security check",
    "unusual traffic from your computer",
)

# Actual rendered CAPTCHA widgets / challenge iframes (never match passive <script src="...recaptcha__en.js"> preloads!)
CAPTCHA_WIDGET_MARKERS = (
    'class="g-recaptcha',
    "class='g-recaptcha",
    'class="h-captcha',
    "class='h-captcha",
    'class="cf-turnstile',
    "class='cf-turnstile",
    "/recaptcha/api2/anchor",
    "/recaptcha/enterprise/anchor",
    "newassets.hcaptcha.com/captcha",
    "challenges.cloudflare.com/turnstile",
)

MFA_MARKERS = (
    "two-factor",
    "2-factor",
    "verification code",
    "enter the otp",
    "one-time password",
    "authenticator app",
    "multi-factor",
)

SSO_LOGIN_HOSTS = (
    "accounts.google.com",
    "login.microsoftonline.com",
    "login.live.com",
    "appleid.apple.com",
    "login.yahoo.com",
)

LOGIN_MARKERS = (
    "sign in to apply",
    "log in to apply",
    "create an account to apply",
    "sign in to continue",
    "log in to continue",
    "sign in to your account",
    "use your existing account",
    "google forms: sign-in",
    "you need permission",
    "request access to edit",
    "workday sign in",
    "returning applicant",
    "couldn't sign you in",
    "this browser or app may not be secure",
    "use your google account",
    "sign in with google",
)

CONFIRMATION_MARKERS = (
    "thank you for applying",
    "thanks for applying",
    "application received",
    "application submitted",
    "we have received your application",
    "we received your application",
    "your response has been recorded",
    "successfully submitted",
    "submission confirmed",
    "application complete",
    "confirmation number",
    "reference id",
    "reference number",
    "confirmation id",
)

REFERENCE_PATTERNS = (
    re.compile(r"\b(?:ref(?:erence)?|conf(?:irmation)?|app(?:lication)?)\s*(?:id|no\.?|number|#|:)?\s*[:#-]?\s*([A-Z0-9][A-Z0-9_-]{4,28})\b", re.I),
    re.compile(r"\b([A-Z]{2,5}-[A-Z0-9]{2,8}-\d{2,8})\b"),
)


class BaseApplicationAdapter:
    name: str = "generic_html"
    platform_label: str = "Career Site"
    supports_direct_submission: bool = True

    def matches(self, url: str, body_text: str = "", html_lower: str = "") -> bool:
        return True

    def detect_gates(self, url: str, body_text: str, html_lower: str, fields: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        low_url = (url or "").lower()
        host = (urlparse(low_url).hostname or "").lower()
        low_text = (body_text or "").lower()
        low_html = html_lower or ""
        combined = f"{low_text}\n{low_html}"

        # Known identity/SSO login pages (incl. Google Step 1 email-only sign-in before password appears!)
        if any(h == host or host.endswith("." + h) for h in SSO_LOGIN_HOSTS):
            if "accounts.google.com" in host and "forms" in low_url:
                return {
                    "status": "login_required",
                    "reason": (
                        "This Google Form requires signing in to a Google account before opening "
                        "(e.g., it restricts access, limits to 1 response, or includes a Drive file upload). "
                        "ApplyFlow AI never collects Google passwords or bypasses sign-in — click Open app to complete it in your normal browser."
                    ),
                }
            return {
                "status": "login_required",
                "reason": "External site redirected to a sign-in page. ApplyFlow AI never collects external passwords — click Open app to sign in in your normal browser.",
            }

        if any(m in low_text for m in CAPTCHA_MARKERS) or any(w in low_html for w in CAPTCHA_WIDGET_MARKERS):
            return {
                "status": "manual_intervention_required",
                "reason": "CAPTCHA or human-verification challenge detected. Complete it manually on the external site.",
            }
        if any(m in low_text for m in MFA_MARKERS):
            return {
                "status": "login_required",
                "reason": "Multi-factor authentication (MFA) verification is required on the external site.",
            }

        has_password = any(str(f.get("type") or "").lower() == "password" for f in fields)
        has_non_auth_fields = any(
            str(f.get("type") or "").lower() not in ("password", "hidden", "submit", "button")
            and not re.search(r"(user|email|login)", str(f.get("name") or f.get("id") or ""), re.I)
            for f in fields
        )
        if has_password and not has_non_auth_fields:
            return {
                "status": "login_required",
                "reason": "External site requires sign-in before accessing the application form. ApplyFlow AI never collects external passwords.",
            }
        if any(m in low_text for m in LOGIN_MARKERS) and (has_password or len(fields) <= 2):
            return {
                "status": "login_required",
                "reason": "Authentication or account creation is required before applying on this site.",
            }
        return None

    def extract_confirmation(self, url: str, body_text: str, previous_url: str = "") -> Dict[str, Any]:
        text = re.sub(r"\s+", " ", (body_text or "").strip())
        low = text.lower()
        matched_phrase = next((m for m in CONFIRMATION_MARKERS if m in low), None)
        ref = None
        if matched_phrase:
            for pat in REFERENCE_PATTERNS:
                m = pat.search(text)
                if m:
                    candidate = m.group(1).strip()
                    if len(candidate) >= 5 and any(ch.isdigit() for ch in candidate):
                        ref = candidate
                        break
        if matched_phrase:
            idx = low.find(matched_phrase)
            start = max(0, idx - 30)
            if start > 0:
                sp = text.find(" ", start, idx)
                start = sp + 1 if sp != -1 else idx
            end = min(len(text), idx + 200)
            snippet = text[start:end].strip()
            return {
                "confirmed": True,
                "reference": ref,
                "evidence": snippet[:350],
            }
        return {
            "confirmed": False,
            "reference": None,
            "evidence": (
                f"Page changed from {previous_url} to {url}, but no explicit confirmation message was found."
                if url != previous_url
                else "No explicit confirmation message was detected after clicking submit."
            ),
        }


class GreenhouseAdapter(BaseApplicationAdapter):
    name = "greenhouse"
    platform_label = "Greenhouse"

    def matches(self, url: str, body_text: str = "", html_lower: str = "") -> bool:
        host = (urlparse(url).hostname or "").lower()
        return (
            "greenhouse.io" in host
            or "gh_jid=" in url.lower()
            or "greenhouse" in html_lower[:4000]
            or "data-greenhouse" in html_lower
            or "id=\"application_form\"" in html_lower
        )


class LeverAdapter(BaseApplicationAdapter):
    name = "lever"
    platform_label = "Lever"

    def matches(self, url: str, body_text: str = "", html_lower: str = "") -> bool:
        host = (urlparse(url).hostname or "").lower()
        return (
            "lever.co" in host
            or "lever-application" in html_lower
            or "posting-headline" in html_lower
            or "jobs.lever" in host
        )


class GoogleFormsAdapter(BaseApplicationAdapter):
    name = "google_forms"
    platform_label = "Google Forms"

    def matches(self, url: str, body_text: str = "", html_lower: str = "") -> bool:
        low_url = (url or "").lower()
        host = (urlparse(low_url).hostname or "").lower()
        return (
            ("docs.google.com" in host and "/forms" in low_url)
            or "forms.gle" in host
            or ("accounts.google.com" in host and ("docs.google.com%2fforms" in low_url or "docs.google.com/forms" in low_url))
            or "freebirdformviewer" in html_lower
            or "google-form" in html_lower
            or "data-platform=\"google_forms\"" in html_lower
        )


class WorkdayAdapter(BaseApplicationAdapter):
    name = "workday"
    platform_label = "Workday"
    supports_direct_submission = False  # Commonly requires tenant account + MFA

    def matches(self, url: str, body_text: str = "", html_lower: str = "") -> bool:
        host = (urlparse(url).hostname or "").lower()
        return (
            "myworkdayjobs.com" in host
            or "workday.com" in host
            or "data-automation-id=\"signIn" in html_lower
            or "data-platform=\"workday\"" in html_lower
        )

    def detect_gates(self, url: str, body_text: str, html_lower: str, fields: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        gate = super().detect_gates(url, body_text, html_lower, fields)
        if gate:
            return gate
        low_text = (body_text or "").lower()
        if any(tok in low_text for tok in ("create account", "sign in", "apply manually", "autofill with resume")):
            if any(str(f.get("type") or "").lower() == "password" for f in fields) or "sign in" in low_text:
                return {
                    "status": "login_required",
                    "reason": "Workday requires signing in to an applicant account. Please sign in directly on the Workday site.",
                }
        return None


class GenericHTMLAdapter(BaseApplicationAdapter):
    name = "generic_html"
    platform_label = "Career Site"


ADAPTER_ORDER = (
    WorkdayAdapter(),
    GoogleFormsAdapter(),
    GreenhouseAdapter(),
    LeverAdapter(),
    GenericHTMLAdapter(),
)


def select_adapter(url: str, body_text: str = "", html_lower: str = "") -> BaseApplicationAdapter:
    for adapter in ADAPTER_ORDER:
        if adapter.matches(url, body_text, html_lower):
            return adapter
    return GenericHTMLAdapter()
