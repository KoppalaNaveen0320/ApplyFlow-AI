"""Centralized, SSRF-safe, source-agnostic Job URL validation service.

Supports Google Forms (incl. forms.gle short links), Google Docs/Drive, LinkedIn, Indeed,
Naukri, Wellfound, Internshala, Greenhouse, Lever, Workday, company career sites, and any
other standard HTTP/HTTPS job or application URL without a hardcoded domain allowlist.

Classification states:
- valid:       Syntax valid and public external reachability confirmed (HTTP 2xx, no gate).
- invalid:     Malformed syntax, unsafe scheme, SSRF-blocked target, or confirmed 404/410.
- unreachable: Timeout, DNS failure, connection failure, or temporary 5xx server error.
- unknown:     Site blocks automated checks (401/403/429/CAPTCHA/login wall) or reachability skipped.
- pending:     Validation has not yet completed.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import httpx

from services.url_security import (
    ALLOWED_PORTS,
    ALLOWED_SCHEMES,
    MAX_REDIRECTS,
    SSRFError,
    _check_connected_peer_ip,
    _is_tls_chain_error,
    _schannel_fetch_hop,
    validate_public_url,
)

# Strip ONLY known analytics/tracking parameters; preserve job/application identifiers (e.g. gh_jid).
TRACKING_QUERY_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "trk",
    "ref",
    "refid",
    "source",
}

DEFAULT_CHECK_TIMEOUT = httpx.Timeout(connect=4.0, read=6.0, write=4.0, pool=4.0)
MAX_PROBE_BYTES = 16 * 1024  # Read at most 16 KB during GET fallback to detect challenge/login walls

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x1f\x7f]")
_AUTH_OR_CHALLENGE_MARKERS = (
    "verify you are human",
    "cf-browser-verification",
    "/cdn-cgi/challenge-platform",
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "unusual traffic from your computer network",
    "please complete the captcha",
    "authwall",
    "google forms: sign-in",
    "you need permission",
    "request access",
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_job_url(raw_url: str) -> Optional[str]:
    """Strictly validate HTTP/HTTPS syntax and normalize without losing job/application IDs."""
    if not raw_url or not isinstance(raw_url, str):
        return None
    candidate = raw_url.strip()
    if not candidate or _CONTROL_CHAR_RE.search(candidate) or any(ch.isspace() for ch in candidate):
        return None
    try:
        parsed = urlparse(candidate)
    except ValueError:
        return None

    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        return None
    if parsed.username or parsed.password:
        return None

    try:
        port = parsed.port
    except ValueError:
        return None
    if port is not None and port not in ALLOWED_PORTS:
        return None

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return None
    if hostname.startswith(".") or hostname.endswith(".") or ".." in hostname:
        return None

    # Format netloc cleanly (preserve IPv6 brackets)
    if ":" in hostname:
        host_fmt = f"[{hostname}]"
    else:
        host_fmt = hostname[4:] if hostname.startswith("www.") else hostname

    netloc = host_fmt
    if port is not None and not ((scheme == "http" and port == 80) or (scheme == "https" and port == 443)):
        netloc = f"{host_fmt}:{port}"

    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")

    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if k.lower() not in TRACKING_QUERY_PARAMS
    ]
    filtered_qs.sort()
    query = urlencode(filtered_qs)
    return urlunparse((scheme, netloc, path, "", query, ""))


def _classify_syntax_error(raw_url: str) -> Dict[str, Any]:
    """Explain precisely why a URL failed syntax validation."""
    text = (raw_url or "").strip() if isinstance(raw_url, str) else ""
    if not text:
        return {"reason_code": "empty_url", "message": "Please enter a job or application URL."}
    if any(ch.isspace() for ch in text) or _CONTROL_CHAR_RE.search(text):
        return {"reason_code": "malformed_url", "message": "This URL contains spaces or invalid characters."}
    try:
        parsed = urlparse(text)
        _ = parsed.port
    except ValueError:
        return {"reason_code": "invalid_port", "message": "This URL has an invalid port or malformed format."}
    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        return {
            "reason_code": "invalid_scheme",
            "message": f"Unsupported URL scheme '{scheme or 'none'}'. Only http:// and https:// links are allowed.",
        }
    if parsed.username or parsed.password:
        return {"reason_code": "embedded_credentials", "message": "URLs with embedded credentials are not allowed."}
    if parsed.port is not None and parsed.port not in ALLOWED_PORTS:
        return {"reason_code": "unsupported_port", "message": f"Port {parsed.port} is not allowed. Use standard HTTP/HTTPS ports."}
    if not (parsed.hostname or "").strip():
        return {"reason_code": "missing_hostname", "message": "This URL is missing a valid hostname."}
    return {"reason_code": "malformed_url", "message": "This URL appears malformed."}


def _result(
    *,
    status: str,
    raw_url: str,
    normalized_url: Optional[str],
    final_url: Optional[str],
    http_status: Optional[int],
    redirect_count: int,
    reason_code: str,
    message: str,
    save_allowed: bool,
    platform: Optional[str] = None,
    url_classification: Optional[str] = None,
) -> Dict[str, Any]:
    return {
        "status": status,
        "url": raw_url,
        "normalized_url": normalized_url,
        "final_url": final_url,
        "http_status": http_status,
        "redirect_count": redirect_count,
        "reason_code": reason_code,
        "message": message,
        "checked_at": _now_iso(),
        "platform": platform,
        "url_classification": url_classification,
        "save_allowed": save_allowed,
    }


def _detect_access_gate(body_sample: str) -> bool:
    low = (body_sample or "").lower()
    if not low:
        return False
    return any(marker in low for marker in _AUTH_OR_CHALLENGE_MARKERS)


def _default_transport(
    method: str,
    url: str,
    timeout: httpx.Timeout,
    headers: Dict[str, str],
) -> Dict[str, Any]:
    """Perform a single non-redirect-following HTTP hop with strict TLS verification and 16 KB cap."""
    try:
        with httpx.Client(
            transport=httpx.HTTPTransport(local_address="0.0.0.0"),
            timeout=timeout,
            follow_redirects=False,
            verify=True,
            headers=headers,
        ) as client:
            if method == "HEAD":
                resp = client.head(url)
                _check_connected_peer_ip(resp)
                return {
                    "status_code": resp.status_code,
                    "headers": {k.lower(): v for k, v in resp.headers.items()},
                    "body_sample": "",
                }
            with client.stream("GET", url) as resp:
                _check_connected_peer_ip(resp)
                status_code = resp.status_code
                hdrs = {k.lower(): v for k, v in resp.headers.items()}
                sample = ""
                if 200 <= status_code < 300:
                    chunks: List[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes():
                        remaining = MAX_PROBE_BYTES - total
                        if remaining <= 0:
                            break
                        piece = chunk[:remaining]
                        chunks.append(piece)
                        total += len(piece)
                        if total >= MAX_PROBE_BYTES:
                            break
                    sample = b"".join(chunks).decode("utf-8", errors="replace")
                return {
                    "status_code": status_code,
                    "headers": hdrs,
                    "body_sample": sample,
                }
    except httpx.ConnectError as conn_exc:
        if not _is_tls_chain_error(conn_exc):
            raise
        hop = _schannel_fetch_hop(method, url, headers, timeout, MAX_PROBE_BYTES)
        raw_content = bytes(hop.get("content") or b"") if 200 <= int(hop["status_code"]) < 300 else b""
        return {
            "status_code": int(hop["status_code"]),
            "headers": dict(hop.get("headers") or {}),
            "body_sample": raw_content.decode("utf-8", errors="replace"),
        }


def validate_url(
    raw_url: str,
    *,
    check_reachability: bool = True,
    timeout: httpx.Timeout = DEFAULT_CHECK_TIMEOUT,
    transport: Optional[Callable[[str, str, httpx.Timeout, Dict[str, str]], Dict[str, Any]]] = None,
    host_validator: Optional[Callable[[str], Any]] = None,
) -> Dict[str, Any]:
    """Validate syntax, SSRF safety, redirects, and optional reachability of any external job URL."""
    from services.job_extractor import classify_job_url

    raw_clean = (raw_url or "").strip() if isinstance(raw_url, str) else ""
    norm = normalize_job_url(raw_clean)
    if not norm:
        err = _classify_syntax_error(raw_clean)
        return _result(
            status="invalid",
            raw_url=raw_clean,
            normalized_url=None,
            final_url=None,
            http_status=None,
            redirect_count=0,
            reason_code=err["reason_code"],
            message=err["message"],
            save_allowed=False,
        )

    url_info = classify_job_url(norm)
    platform = url_info.get("platform")
    url_cls = url_info.get("url_classification")
    validate_hop = host_validator or validate_public_url

    # Always enforce SSRF/host/IP safety even when reachability check is skipped.
    try:
        validate_hop(norm)
    except SSRFError as exc:
        if exc.code == "dns_error":
            return _result(
                status="unreachable",
                raw_url=raw_clean,
                normalized_url=norm,
                final_url=None,
                http_status=None,
                redirect_count=0,
                reason_code="dns_error",
                message="Could not verify this link. Check your connection or try again.",
                save_allowed=True,
                platform=platform,
                url_classification=url_cls,
            )
        return _result(
            status="invalid",
            raw_url=raw_clean,
            normalized_url=norm,
            final_url=None,
            http_status=None,
            redirect_count=0,
            reason_code=exc.code,
            message=exc.message,
            save_allowed=False,
            platform=platform,
            url_classification=url_cls,
        )

    if not check_reachability:
        return _result(
            status="unknown",
            raw_url=raw_clean,
            normalized_url=norm,
            final_url=None,
            http_status=None,
            redirect_count=0,
            reason_code="not_checked",
            message="Link saved without automated verification. Open or click Verify link to check reachability.",
            save_allowed=True,
            platform=platform,
            url_classification=url_cls,
        )

    send = transport or _default_transport
    headers = {
        "User-Agent": "ApplyFlowAI-URLValidator/1.0 (+https://applyflow.local)",
        "Accept": "text/html,application/xhtml+xml,application/pdf,application/json;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9",
    }

    current_url = norm
    visited = set()
    redirect_count = 0

    try:
        for _ in range(MAX_REDIRECTS + 1):
            if current_url in visited:
                return _result(
                    status="invalid",
                    raw_url=raw_clean,
                    normalized_url=norm,
                    final_url=current_url,
                    http_status=None,
                    redirect_count=redirect_count,
                    reason_code="redirect_loop",
                    message="This URL redirects in a loop and could not be verified.",
                    save_allowed=True,
                    platform=platform,
                    url_classification=url_cls,
                )
            visited.add(current_url)
            validate_hop(current_url)

            # Try lightweight HEAD first; fall back to bounded 16 KB GET when HEAD is blocked/unsupported.
            resp = send("HEAD", current_url, timeout, headers)
            code = int(resp.get("status_code") or 0)
            resp_headers = {str(k).lower(): str(v) for k, v in (resp.get("headers") or {}).items()}
            body_sample = str(resp.get("body_sample") or "")

            if code in (400, 403, 405, 501):
                resp = send("GET", current_url, timeout, headers)
                code = int(resp.get("status_code") or 0)
                resp_headers = {str(k).lower(): str(v) for k, v in (resp.get("headers") or {}).items()}
                body_sample = str(resp.get("body_sample") or "")

            if code in (301, 302, 303, 307, 308):
                location = (resp_headers.get("location") or "").strip()
                if not location:
                    return _result(
                        status="invalid",
                        raw_url=raw_clean,
                        normalized_url=norm,
                        final_url=current_url,
                        http_status=code,
                        redirect_count=redirect_count,
                        reason_code="redirect_missing_location",
                        message="This URL redirected without a valid destination.",
                        save_allowed=True,
                        platform=platform,
                        url_classification=url_cls,
                    )
                next_url = urljoin(current_url, location)
                next_norm = normalize_job_url(next_url)
                if not next_norm:
                    return _result(
                        status="invalid",
                        raw_url=raw_clean,
                        normalized_url=norm,
                        final_url=next_url,
                        http_status=code,
                        redirect_count=redirect_count + 1,
                        reason_code="invalid_redirect",
                        message="This URL redirects to an invalid or unsupported destination.",
                        save_allowed=False,
                        platform=platform,
                        url_classification=url_cls,
                    )
                # Re-validate redirect hop strictly against SSRF before following!
                validate_hop(next_norm)
                current_url = next_norm
                redirect_count += 1
                continue

            if 200 <= code < 300:
                if _detect_access_gate(body_sample):
                    return _result(
                        status="unknown",
                        raw_url=raw_clean,
                        normalized_url=norm,
                        final_url=current_url,
                        http_status=code,
                        redirect_count=redirect_count,
                        reason_code="access_gate",
                        message="The website prevents automated verification. Open the link to verify manually.",
                        save_allowed=True,
                        platform=platform,
                        url_classification=url_cls,
                    )
                return _result(
                    status="valid",
                    raw_url=raw_clean,
                    normalized_url=norm,
                    final_url=current_url,
                    http_status=code,
                    redirect_count=redirect_count,
                    reason_code="ok",
                    message="Link is reachable.",
                    save_allowed=True,
                    platform=platform,
                    url_classification=url_cls,
                )

            if code in (404, 410):
                return _result(
                    status="invalid",
                    raw_url=raw_clean,
                    normalized_url=norm,
                    final_url=current_url,
                    http_status=code,
                    redirect_count=redirect_count,
                    reason_code="not_found",
                    message="This URL does not appear to exist.",
                    save_allowed=True,
                    platform=platform,
                    url_classification=url_cls,
                )

            if code in (401, 403, 429, 999):
                return _result(
                    status="unknown",
                    raw_url=raw_clean,
                    normalized_url=norm,
                    final_url=current_url,
                    http_status=code,
                    redirect_count=redirect_count,
                    reason_code="automated_check_blocked",
                    message="The website prevents automated verification. Open the link to verify manually.",
                    save_allowed=True,
                    platform=platform,
                    url_classification=url_cls,
                )

            if 500 <= code < 600:
                return _result(
                    status="unreachable",
                    raw_url=raw_clean,
                    normalized_url=norm,
                    final_url=current_url,
                    http_status=code,
                    redirect_count=redirect_count,
                    reason_code="server_error",
                    message="Could not verify this link. Check your connection or try again.",
                    save_allowed=True,
                    platform=platform,
                    url_classification=url_cls,
                )

            return _result(
                status="unknown",
                raw_url=raw_clean,
                normalized_url=norm,
                final_url=current_url,
                http_status=code or None,
                redirect_count=redirect_count,
                reason_code="unexpected_status",
                message="The website prevents automated verification. Open the link to verify manually.",
                save_allowed=True,
                platform=platform,
                url_classification=url_cls,
            )

        return _result(
            status="invalid",
            raw_url=raw_clean,
            normalized_url=norm,
            final_url=current_url,
            http_status=None,
            redirect_count=redirect_count,
            reason_code="too_many_redirects",
            message="This URL redirected too many times to verify.",
            save_allowed=True,
            platform=platform,
            url_classification=url_cls,
        )
    except SSRFError as exc:
        if exc.code == "dns_error":
            return _result(
                status="unreachable",
                raw_url=raw_clean,
                normalized_url=norm,
                final_url=current_url,
                http_status=None,
                redirect_count=redirect_count,
                reason_code="dns_error",
                message="Could not verify this link. Check your connection or try again.",
                save_allowed=True,
                platform=platform,
                url_classification=url_cls,
            )
        return _result(
            status="invalid",
            raw_url=raw_clean,
            normalized_url=norm,
            final_url=current_url,
            http_status=None,
            redirect_count=redirect_count,
            reason_code=exc.code,
            message=exc.message,
            save_allowed=False,
            platform=platform,
            url_classification=url_cls,
        )
    except (httpx.TimeoutException, TimeoutError):
        return _result(
            status="unreachable",
            raw_url=raw_clean,
            normalized_url=norm,
            final_url=current_url,
            http_status=None,
            redirect_count=redirect_count,
            reason_code="network_timeout",
            message="Could not verify this link. Check your connection or try again.",
            save_allowed=True,
            platform=platform,
            url_classification=url_cls,
        )
    except (httpx.RequestError, OSError):
        return _result(
            status="unreachable",
            raw_url=raw_clean,
            normalized_url=norm,
            final_url=current_url,
            http_status=None,
            redirect_count=redirect_count,
            reason_code="connection_error",
            message="Could not verify this link. Check your connection or try again.",
            save_allowed=True,
            platform=platform,
            url_classification=url_cls,
        )
