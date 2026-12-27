"""Safe local static HTTP server for ApplyFlow AI's frontend directory.

Features:
- Exclusive port binding on Windows (prevents SO_REUSEADDR silent port shadowing)
- Explicit clean-route mapping without .html extensions
- Query-preserving redirects from legacy *.html paths to clean URLs
- Strict path-traversal protection limited to css/, js/, and assets/
- Proper HTTP 404 responses for unknown routes (no directory listings)
"""
import argparse
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import socket
import sys
from urllib.parse import unquote, urlsplit


FRONTEND_DIR = (Path(__file__).resolve().parent / "frontend").resolve()
DEFAULT_BACKEND_PORT = int(os.environ.get("APPLYFLOW_BACKEND_PORT") or "8089")
MAX_PROXY_BODY_BYTES = 64 * 1024 * 1024  # 64 MB cap for uploads via /api proxy
HOP_BY_HOP_HEADERS = frozenset({
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
})

CLEAN_ROUTES: dict[str, Path] = {
    "/": FRONTEND_DIR / "index.html",
    "/login": FRONTEND_DIR / "pages" / "login.html",
    "/register": FRONTEND_DIR / "pages" / "registration.html",
    "/onboarding": FRONTEND_DIR / "pages" / "onboarding.html",
    "/overview": FRONTEND_DIR / "pages" / "overview.html",
    "/action-center": FRONTEND_DIR / "pages" / "action-center.html",
    "/career": FRONTEND_DIR / "pages" / "career-profile.html",
    "/documents": FRONTEND_DIR / "pages" / "document-studio.html",
    "/job-workspace": FRONTEND_DIR / "pages" / "job-workspace.html",
    "/ai-job-intelligence": FRONTEND_DIR / "pages" / "ai-job-intelligence.html",
    "/application-review": FRONTEND_DIR / "pages" / "application-review.html",
    "/applications": FRONTEND_DIR / "pages" / "applications.html",
    "/automation": FRONTEND_DIR / "pages" / "automation.html",
    "/analytics": FRONTEND_DIR / "pages" / "analytics.html",
    "/interview-prep": FRONTEND_DIR / "pages" / "interview-prep.html",
    "/interview-readiness": FRONTEND_DIR / "pages" / "interview-readiness.html",
    "/settings": FRONTEND_DIR / "pages" / "settings.html",
}

LEGACY_REDIRECTS: dict[str, str] = {
    "/index.html": "/",
    "/login.html": "/login",
    "/pages/login.html": "/login",
    "/register.html": "/register",
    "/registration.html": "/register",
    "/pages/registration.html": "/register",
    "/onboarding.html": "/onboarding",
    "/pages/onboarding.html": "/onboarding",
    "/overview.html": "/overview",
    "/pages/overview.html": "/overview",
    "/action-center.html": "/action-center",
    "/pages/action-center.html": "/action-center",
    "/career.html": "/career",
    "/career-profile.html": "/career",
    "/pages/career-profile.html": "/career",
    "/documents.html": "/documents",
    "/document-studio.html": "/documents",
    "/pages/document-studio.html": "/documents",
    "/job-workspace.html": "/job-workspace",
    "/pages/job-workspace.html": "/job-workspace",
    "/ai-job-intelligence.html": "/ai-job-intelligence",
    "/pages/ai-job-intelligence.html": "/ai-job-intelligence",
    "/application-review.html": "/application-review",
    "/pages/application-review.html": "/application-review",
    "/applications.html": "/applications",
    "/pages/applications.html": "/applications",
    "/automation.html": "/automation",
    "/pages/automation.html": "/automation",
    "/analytics.html": "/analytics",
    "/pages/analytics.html": "/analytics",
    "/interview-prep.html": "/interview-prep",
    "/pages/interview-prep.html": "/interview-prep",
    "/interview-readiness.html": "/interview-readiness",
    "/pages/interview-readiness.html": "/interview-readiness",
    "/settings.html": "/settings",
    "/pages/settings.html": "/settings",
}

ALLOWED_ASSET_DIRS = {"css", "js", "assets"}

EXTRA_MIME_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".woff2": "font/woff2",
    ".woff": "font/woff",
    ".ttf": "font/ttf",
    ".json": "application/json; charset=utf-8",
}

NOT_FOUND_HTML = b"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8" /><title>404 Not Found &mdash; ApplyFlow AI</title></head>
<body style="font-family:system-ui,-apple-system,sans-serif;padding:48px;color:#0f172a;background:#f8fafc;">
  <h1>404 &mdash; Page not found</h1>
  <p>The requested URL does not match a valid ApplyFlow AI route.</p>
  <p><a href="/overview" style="color:#2563eb;">Go to Overview</a> &middot; <a href="/login" style="color:#2563eb;">Sign in</a></p>
</body>
</html>
"""


def _guess_mime(file_path: Path) -> str:
    ext = file_path.suffix.lower()
    if ext in EXTRA_MIME_TYPES:
        return EXTRA_MIME_TYPES[ext]
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def _resolve_static_asset(clean_path: str) -> Path | None:
    rel = clean_path.lstrip("/")
    if not rel or "\\" in clean_path or "\x00" in rel:
        return None
    parts = rel.split("/")
    if len(parts) < 2 or parts[0] not in ALLOWED_ASSET_DIRS:
        return None
    if any(part in ("", ".", "..") for part in parts):
        return None
    candidate = (FRONTEND_DIR / rel).resolve()
    try:
        if not candidate.is_relative_to(FRONTEND_DIR):
            return None
    except AttributeError:
        if FRONTEND_DIR not in candidate.parents:
            return None
    if not candidate.is_file():
        return None
    return candidate


class ApplyFlowHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, server_address, RequestHandlerClass, backend_port: int = DEFAULT_BACKEND_PORT):
        self.backend_port = int(backend_port)
        super().__init__(server_address, RequestHandlerClass)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class ApplyFlowRequestHandler(BaseHTTPRequestHandler):
    def end_headers(self):
        if not getattr(self, "_is_api_proxy", False):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", "frame-ancestors 'none'; object-src 'none'; base-uri 'self'; script-src 'self'")
        super().end_headers()

    def _is_api_path(self) -> bool:
        parsed = urlsplit(self.path)
        raw_req_path = parsed.path or "/"
        return raw_req_path == "/api" or raw_req_path.startswith("/api/")

    def _send_json_error(self, status: int, detail: str, send_body: bool = True) -> None:
        self._is_api_proxy = True
        payload = json.dumps({"detail": detail}).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if send_body:
                self.wfile.write(payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _proxy_api(self, method: str, send_body: bool = True) -> None:
        """Reverse-proxy /api/* strictly to the local FastAPI backend on 127.0.0.1."""
        self._is_api_proxy = True
        parsed = urlsplit(self.path)
        raw_req_path = parsed.path or "/"
        upstream_path = raw_req_path[4:] or "/"
        if parsed.query:
            upstream_path = f"{upstream_path}?{parsed.query}"

        backend_port = int(getattr(self.server, "backend_port", DEFAULT_BACKEND_PORT))

        body: bytes | None = None
        if method in ("POST", "PUT", "PATCH", "DELETE"):
            length_hdr = self.headers.get("Content-Length")
            if length_hdr is not None:
                try:
                    content_length = int(length_hdr)
                except ValueError:
                    self._send_json_error(400, "Invalid Content-Length header.", send_body)
                    return
                if content_length < 0 or content_length > MAX_PROXY_BODY_BYTES:
                    self._send_json_error(413, "Request payload exceeds allowed size.", send_body)
                    return
                if content_length > 0:
                    body = self.rfile.read(content_length)

        fwd_headers: dict[str, str] = {}
        for key, value in self.headers.items():
            lk = key.lower()
            if lk in HOP_BY_HOP_HEADERS or lk in ("host", "content-length", "accept-encoding"):
                continue
            fwd_headers[key] = value
        fwd_headers["Host"] = f"127.0.0.1:{backend_port}"
        fwd_headers["Connection"] = "close"
        if body is not None:
            fwd_headers["Content-Length"] = str(len(body))

        conn: http.client.HTTPConnection | None = None
        try:
            conn = http.client.HTTPConnection("127.0.0.1", backend_port, timeout=120)
            conn.request(method, upstream_path, body=body, headers=fwd_headers)
            resp = conn.getresponse()
            resp_body = resp.read() if send_body and resp.status not in (204, 304) else b""
            self.send_response(resp.status, resp.reason)
            has_nosniff = False
            for h_key, h_val in resp.getheaders():
                lh = h_key.lower()
                if lh in HOP_BY_HOP_HEADERS or lh in ("content-length", "date", "server"):
                    continue
                if lh == "x-content-type-options":
                    has_nosniff = True
                self.send_header(h_key, h_val)
            if not has_nosniff:
                self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(resp_body)))
            self.end_headers()
            if send_body and resp_body:
                self.wfile.write(resp_body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except (ConnectionError, TimeoutError, OSError, http.client.HTTPException):
            self._send_json_error(502, "ApplyFlow backend API is unreachable.", send_body)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _send_method_not_allowed(self, send_body: bool = True) -> None:
        self._is_api_proxy = False
        body = b"Method Not Allowed"
        try:
            self.send_response(405)
            self.send_header("Allow", "GET, HEAD")
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if send_body:
                self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _handle(self, send_body: bool) -> None:
        self._is_api_proxy = False
        if self._is_api_path():
            self._proxy_api("GET" if send_body else "HEAD", send_body=send_body)
            return

        parsed = urlsplit(self.path)
        raw_path = unquote(parsed.path or "/")
        if "\\" in raw_path or "\x00" in raw_path:
            self._send_not_found(send_body)
            return

        normalized = "/" if raw_path == "/" else raw_path.rstrip("/")

        if normalized in LEGACY_REDIRECTS:
            target = LEGACY_REDIRECTS[normalized]
            if parsed.query:
                target = f"{target}?{parsed.query}"
            self.send_response(302)
            self.send_header("Location", target)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if normalized in CLEAN_ROUTES:
            # Canonicalize trailing slash (e.g. /overview/ -> /overview)
            if raw_path != "/" and raw_path.endswith("/"):
                target = f"{normalized}?{parsed.query}" if parsed.query else normalized
                self.send_response(302)
                self.send_header("Location", target)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            target_file = CLEAN_ROUTES[normalized].resolve()
            if not target_file.is_relative_to(FRONTEND_DIR) or not target_file.is_file():
                self._send_not_found(send_body)
                return
            self._send_file(target_file, send_body, cache_control="no-cache")
            return

        asset_file = _resolve_static_asset(raw_path)
        if asset_file is not None:
            self._send_file(asset_file, send_body)
            return

        self._send_not_found(send_body)

    def _send_file(self, file_path: Path, send_body: bool, cache_control: str = "no-cache") -> None:
        data = file_path.read_bytes()
        try:
            self.send_response(200)
            self.send_header("Content-Type", _guess_mime(file_path))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", cache_control)
            self.end_headers()
            if send_body:
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _send_not_found(self, send_body: bool) -> None:
        try:
            self.send_response(404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(NOT_FOUND_HTML)))
            self.end_headers()
            if send_body:
                self.wfile.write(NOT_FOUND_HTML)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self) -> None:
        self._handle(send_body=True)

    def do_HEAD(self) -> None:
        self._handle(send_body=False)

    def do_POST(self) -> None:
        if self._is_api_path():
            self._proxy_api("POST", send_body=True)
        else:
            self._send_method_not_allowed()

    def do_PUT(self) -> None:
        if self._is_api_path():
            self._proxy_api("PUT", send_body=True)
        else:
            self._send_method_not_allowed()

    def do_PATCH(self) -> None:
        if self._is_api_path():
            self._proxy_api("PATCH", send_body=True)
        else:
            self._send_method_not_allowed()

    def do_DELETE(self) -> None:
        if self._is_api_path():
            self._proxy_api("DELETE", send_body=True)
        else:
            self._send_method_not_allowed()

    def do_OPTIONS(self) -> None:
        if self._is_api_path():
            self._proxy_api("OPTIONS", send_body=True)
        else:
            self._send_method_not_allowed()


def create_server(host: str = "127.0.0.1", port: int = 5588, backend_port: int = DEFAULT_BACKEND_PORT) -> ApplyFlowHTTPServer:
    """Create the staging HTTP server with explicit exclusive port binding."""
    return ApplyFlowHTTPServer((host, port), ApplyFlowRequestHandler, backend_port=backend_port)


def log_startup_info(host: str, port: int, backend_port: int = DEFAULT_BACKEND_PORT) -> None:
    """Emit deterministic diagnostics confirming the loaded module, root, and routes."""
    module_path = Path(__file__).resolve()
    auto_file = CLEAN_ROUTES.get("/automation")
    print(f"Staging frontend module : {module_path}")
    print(f"Frontend root           : {FRONTEND_DIR}")
    print(f"Clean routes registered : {len(CLEAN_ROUTES)} (/automation={'OK' if auto_file and auto_file.is_file() else 'MISSING'})")
    print(f"API proxy target        : /api/* -> http://127.0.0.1:{backend_port}/*")
    print(f"Listening URL           : http://{host}:{port}/")


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve ApplyFlow AI staging static frontend")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5588, help="Bind port (default: 5588)")
    parser.add_argument("--backend-port", type=int, default=DEFAULT_BACKEND_PORT, help="Local FastAPI port for /api proxy")
    args = parser.parse_args()

    index_file = FRONTEND_DIR / "index.html"
    if not index_file.is_file():
        print(f"ERROR: Frontend entry file not found: {index_file}", file=sys.stderr)
        return 1

    try:
        server = create_server(args.host, args.port, backend_port=args.backend_port)
    except OSError as exc:
        print(
            f"ERROR: Port {args.port} on {args.host} is already in use ({exc}). "
            f"Stop the existing process occupying port {args.port} and retry.",
            file=sys.stderr,
        )
        return 1

    log_startup_info(args.host, args.port, backend_port=args.backend_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping frontend server...")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
