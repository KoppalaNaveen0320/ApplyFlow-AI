"""Honest, SSRF-safe external career-site & ATS application assistance service.

Supports:
- Inspecting any external job/application URL via url_validator + job_extractor.
- Classifying whether a site is publicly readable, login-required, CAPTCHA-restricted,
  unreachable, or an unsupported ATS.
- Preparing safe autofill previews from the authenticated user's ApplyFlow AI profile
  and selected resume — NEVER requesting, storing, or transmitting external website passwords.
- Explicit human-in-the-loop submission confirmation distinguishing:
    * submitted_verified      (genuine external confirmation evidence captured)
    * submitted_user_reported (user manually confirmed submitting on the external site)
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from services import job_extractor, url_validator

SUPPORTED_AUTOFILL_PLATFORMS = {
    "Greenhouse": ["full_name", "email", "location", "resume", "linkedin", "github", "portfolio", "cover_note"],
    "Lever": ["full_name", "email", "location", "resume", "linkedin", "github", "portfolio", "cover_note"],
    "Ashby": ["full_name", "email", "location", "resume", "linkedin", "github", "portfolio"],
    "Google Forms": ["full_name", "email", "location", "resume_link_or_upload", "headline", "summary"],
}

LOGIN_LIKELY_PLATFORMS = {"LinkedIn", "Workday", "Naukri", "Indeed", "Internshala", "Glassdoor"}

EXTERNAL_ASSIST_STAGES = {
    "ready_for_application",
    "external_opened",
    "login_required",
    "captcha_required",
    "form_prepared",
    "awaiting_confirmation",
    "submitted_verified",
    "submitted_user_reported",
    "needs_manual_action",
}


def inspect_external_application(
    raw_url: Optional[str],
    *,
    profile: Any = None,
    user: Any = None,
    selected_resume: Any = None,
    validator_fn=None,
) -> Dict[str, Any]:
    """Inspect external URL safety/platform & build a safe profile/resume autofill preview."""
    now_iso = datetime.now(timezone.utc).isoformat()
    url_clean = (raw_url or "").strip()

    if not url_clean:
        return {
            "url": None,
            "final_url": None,
            "url_status": "unknown",
            "platform": "Manual entry",
            "url_classification": "manual_entry",
            "assistance_mode": "manual",
            "login_required": False,
            "captcha_required": False,
            "credential_collection_allowed": False,
            "auto_submit_allowed": False,
            "supported_fields": [],
            "autofill_preview": _build_autofill_preview(profile, user, selected_resume),
            "guidance": "No external application URL is attached. Add the official career-site URL or track submission manually.",
            "checked_at": now_iso,
        }

    val_fn = validator_fn or url_validator.validate_url
    val = val_fn(url_clean, check_reachability=True)
    url_info = job_extractor.classify_job_url(val.get("final_url") or val.get("normalized_url") or url_clean)
    platform = url_info.get("platform") or val.get("platform") or "Company site"
    url_cls = url_info.get("url_classification") or val.get("url_classification") or "generic_web_page"
    status = val.get("status") or "unknown"
    reason = val.get("reason_code") or ""

    captcha_req = reason == "access_gate"
    login_req = platform in LOGIN_LIKELY_PLATFORMS and status == "unknown" and not captcha_req
    if reason in ("automated_check_blocked",) and platform in LOGIN_LIKELY_PLATFORMS:
        login_req = True

    supported_fields = SUPPORTED_AUTOFILL_PLATFORMS.get(platform, [])
    if status == "invalid":
        mode = "blocked_or_invalid"
        guidance = val.get("message") or "This application URL appears invalid. Verify the link before applying."
    elif status == "unreachable":
        mode = "manual_retry"
        guidance = "Could not verify the external career site right now. You can open it directly or retry later."
    elif captcha_req:
        mode = "manual_handoff"
        guidance = "This site uses verification/CAPTCHA. Open the official link directly to complete verification and apply. ApplyFlow AI never bypasses security checks."
    elif login_req:
        mode = "login_handoff"
        guidance = f"Sign in directly on {platform}. ApplyFlow AI never asks for or stores your external website password."
    elif supported_fields:
        mode = "assisted_prepare"
        guidance = f"Prepared safe autofill values for {platform}. Review every field, open the official page, and confirm submission explicitly."
    else:
        mode = "manual_handoff"
        guidance = f"{platform} uses a custom application workflow. Open the official site using the prepared profile & resume details below, then record your submission honestly."

    return {
        "url": url_clean,
        "final_url": val.get("final_url") or val.get("normalized_url") or url_clean,
        "url_status": status,
        "url_message": val.get("message"),
        "platform": platform,
        "url_classification": url_cls,
        "assistance_mode": mode,
        "login_required": login_req,
        "captcha_required": captcha_req,
        "credential_collection_allowed": False,
        "auto_submit_allowed": False,
        "supported_fields": supported_fields,
        "autofill_preview": _build_autofill_preview(profile, user, selected_resume),
        "guidance": guidance,
        "checked_at": val.get("checked_at") or now_iso,
    }


def _build_autofill_preview(profile: Any, user: Any, selected_resume: Any) -> Dict[str, Any]:
    """Assemble ONLY non-secret user-owned profile values for user review before manual/assisted entry."""
    links = {}
    for lnk in (getattr(profile, "links", None) or []):
        lbl = str(getattr(lnk, "label", "") or "").strip().lower()
        url = str(getattr(lnk, "url", "") or "").strip()
        if lbl and url:
            links[lbl] = url

    return {
        "full_name": getattr(user, "full_name", None) if user else None,
        "email": getattr(user, "email", None) if user else None,
        "headline": getattr(profile, "headline", None) if profile else None,
        "location": getattr(profile, "location", None) if profile else None,
        "work_authorization": getattr(profile, "work_authorization", None) if profile else None,
        "summary": getattr(profile, "summary", None) if profile else None,
        "skills": [getattr(s, "name", "") for s in (getattr(profile, "skills", None) or []) if getattr(s, "name", "")][:15],
        "linkedin_url": links.get("linkedin"),
        "github_url": links.get("github"),
        "portfolio_url": links.get("portfolio") or links.get("website"),
        "selected_resume": {
            "id": getattr(selected_resume, "id", None),
            "name": getattr(selected_resume, "original_name", None) or getattr(selected_resume, "filename", None),
        } if selected_resume else None,
        "external_credentials_stored": False,
    }
