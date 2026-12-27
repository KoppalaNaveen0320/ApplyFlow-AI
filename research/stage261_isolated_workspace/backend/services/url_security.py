"""SSRF-safe HTTP fetching, DNS validation, redirect revalidation, and file signature guards."""
import ipaddress
import socket
from typing import Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

import httpx

ALLOWED_SCHEMES = {"http", "https"}
ALLOWED_PORTS = {80, 443}
MAX_REDIRECTS = 5
MAX_FETCH_BYTES = 5 * 1024 * 1024  # 5 MB hard cap for pages/documents
DEFAULT_TIMEOUT = httpx.Timeout(connect=4.0, read=7.0, write=4.0, pool=4.0)

BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata.google.internal",
    "metadata",
    "instance-data",
}

DANGEROUS_MAGIC_PREFIXES = (
    b"MZ",          # Windows PE/EXE/DLL
    b"\x7fELF",     # Linux ELF binary
    b"\xca\xfe\xba\xbe",  # Mach-O
    b"\xfe\xed\xfa",      # Mach-O
    b"#!",          # Shell script shebang
)


class SSRFError(Exception):
    """Raised when a target URL or response violates security, DNS, redirect, size, or MIME policies."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _is_ip_public(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str.split("%")[0])
    except ValueError:
        return False
    if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified:
        return False
    return bool(ip_obj.is_global)


def validate_public_url(raw_url: str) -> Tuple[str, str, int, List[str]]:
    """Validate URL scheme, port, hostname, and resolved DNS IP addresses against SSRF rules."""
    if not raw_url or not isinstance(raw_url, str):
        raise SSRFError("invalid_url", "URL is empty.")

    candidate = raw_url.strip()
    try:
        parsed = urlparse(candidate)
    except ValueError as exc:
        raise SSRFError("invalid_url", f"Malformed URL: {exc}")

    scheme = (parsed.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise SSRFError("invalid_scheme", f"Unsupported URL scheme '{scheme or 'none'}'. Only http and https are permitted.")

    if parsed.username or parsed.password:
        raise SSRFError("invalid_url", "URLs containing embedded credentials are not permitted.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise SSRFError("invalid_url", "URL must contain a valid hostname.")

    if hostname in BLOCKED_HOSTNAMES or hostname.endswith((".localhost", ".local", ".internal")):
        raise SSRFError("blocked_host", "Localhost and internal hostnames cannot be fetched.")

    port = parsed.port
    if port is not None and port not in ALLOWED_PORTS:
        raise SSRFError("unsupported_port", f"Port {port} is not permitted. Only ports 80 and 443 are allowed.")

    effective_port = port or (443 if scheme == "https" else 80)

    # Check if hostname is already an IP literal
    try:
        ip_lit = ipaddress.ip_address(hostname)
        if not _is_ip_public(str(ip_lit)):
            raise SSRFError("blocked_ip", "Private, loopback, link-local, or reserved IP addresses cannot be fetched.")
        return candidate, hostname, effective_port, [str(ip_lit)]
    except ValueError:
        pass

    # Resolve DNS safely and verify ALL returned A/AAAA records
    try:
        addr_infos = socket.getaddrinfo(hostname, effective_port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        raise SSRFError("dns_error", f"Could not resolve hostname '{hostname}'.")

    resolved_ips: List[str] = []
    for info in addr_infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        if not _is_ip_public(ip_str):
            raise SSRFError("blocked_ip", "Target host resolves to a non-public IP address and was blocked.")
        if ip_str not in resolved_ips:
            resolved_ips.append(ip_str)

    if not resolved_ips:
        raise SSRFError("dns_error", f"No usable public IP addresses resolved for '{hostname}'.")

    return candidate, hostname, effective_port, resolved_ips


def _check_connected_peer_ip(resp: httpx.Response) -> None:
    """Guard against DNS rebinding by verifying the actual connected socket peer IP when available."""
    try:
        stream = resp.extensions.get("network_stream") if getattr(resp, "extensions", None) else None
        if stream is None:
            return
        peer = stream.get_extra_info("peername")
        if peer and len(peer) >= 1:
            peer_ip = str(peer[0])
            if not _is_ip_public(peer_ip):
                raise SSRFError("dns_rebinding_blocked", "Connection peer resolved to a blocked non-public IP address.")
    except SSRFError:
        raise
    except Exception:
        return


def validate_downloaded_payload(content: bytes, content_type: str, url: str) -> None:
    """Reject executables/scripts and validate magic file signatures where applicable."""
    if len(content) > MAX_FETCH_BYTES:
        raise SSRFError("oversized_response", f"Response exceeds the {MAX_FETCH_BYTES // (1024 * 1024)} MB safety limit.")

    for prefix in DANGEROUS_MAGIC_PREFIXES:
        if content.startswith(prefix):
            raise SSRFError("malicious_file", "Executable or script payloads are blocked.")

    ct_l = (content_type or "").split(";")[0].strip().lower()
    path_l = (urlparse(url).path or "").lower()

    if ct_l.startswith(("audio/", "video/", "image/")) and ct_l not in ("image/svg+xml",):
        raise SSRFError("unsupported_mime", f"Binary media MIME type '{ct_l}' is not a supported job description.")

    if "application/x-msdownload" in ct_l or "application/x-executable" in ct_l or "application/x-sh" in ct_l:
        raise SSRFError("malicious_file", f"Blocked MIME type '{ct_l}'.")

    if path_l.endswith(".pdf") or ct_l == "application/pdf":
        # Allow HTML redirects/error pages to be inspected as HTML; only reject spoofed binary claims
        if content and not content.lstrip().startswith((b"%PDF-", b"<")):
            raise SSRFError("unsupported_mime", "Invalid PDF file signature.")


def safe_fetch_url(
    raw_url: str,
    headers: Optional[Dict[str, str]] = None,
    max_bytes: int = MAX_FETCH_BYTES,
    timeout: httpx.Timeout = DEFAULT_TIMEOUT,
) -> Dict[str, object]:
    """Fetch an HTTP(S) URL with SSRF validation on every redirect hop, IPv4 transport preference, and byte limits."""
    req_headers = {
        "User-Agent": "ApplyFlowAI-JobExtractor/2.0 (+https://applyflow.local)",
        "Accept": "text/html,application/xhtml+xml,application/json,application/pdf,text/plain;q=0.9,*/*;q=0.5",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if headers:
        req_headers.update(headers)

    current_url, hostname, _, _ = validate_public_url(raw_url)
    visited = set()
    redirect_count = 0

    try:
        with httpx.Client(
            transport=httpx.HTTPTransport(local_address="0.0.0.0"),
            timeout=timeout,
            follow_redirects=False,
            headers=req_headers,
        ) as client:
            for _ in range(MAX_REDIRECTS + 1):
                if current_url in visited:
                    raise SSRFError("redirect_loop", "Redirect loop detected while fetching job URL.")
                visited.add(current_url)

                # Re-validate current hop URL & DNS before connecting
                validate_public_url(current_url)

                with client.stream("GET", current_url) as resp:
                    _check_connected_peer_ip(resp)

                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise SSRFError("redirect_failed", "Redirect response missing Location header.")
                        next_url = urljoin(current_url, location.strip())
                        validate_public_url(next_url)
                        current_url = next_url
                        redirect_count += 1
                        continue

                    cl_header = resp.headers.get("content-length")
                    if cl_header:
                        try:
                            if int(cl_header) > max_bytes:
                                raise SSRFError(
                                    "oversized_response",
                                    f"Remote file size exceeds the {max_bytes // (1024 * 1024)} MB safety limit.",
                                )
                        except ValueError:
                            pass

                    chunks: List[bytes] = []
                    total = 0
                    for chunk in resp.iter_bytes():
                        total += len(chunk)
                        if total > max_bytes:
                            raise SSRFError(
                                "oversized_response",
                                f"Response exceeded the {max_bytes // (1024 * 1024)} MB safety limit.",
                            )
                        chunks.append(chunk)
                    content = b"".join(chunks)
                    content_type = (resp.headers.get("content-type") or "").strip()
                    validate_downloaded_payload(content, content_type, current_url)

                    return {
                        "status_code": resp.status_code,
                        "final_url": str(resp.url) if getattr(resp, "url", None) else current_url,
                        "redirect_count": redirect_count,
                        "headers": {k.lower(): v for k, v in resp.headers.items()},
                        "content_type": content_type,
                        "content": content,
                        "text": content.decode("utf-8", errors="replace"),
                    }
    except httpx.TimeoutException as exc:
        raise SSRFError("network_timeout", f"Request timed out while fetching target URL ({type(exc).__name__}).") from exc
    except httpx.TooManyRedirects as exc:
        raise SSRFError("too_many_redirects", f"Exceeded maximum redirect limit ({MAX_REDIRECTS}).") from exc

    raise SSRFError("too_many_redirects", f"Exceeded maximum redirect limit ({MAX_REDIRECTS}).")
