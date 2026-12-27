"""Regression tests for stage28_staging frontend routing & deterministic module loading.

Verifies:
- Explicit loader resolves stage28_staging/serve_staging_frontend.py from ANY CWD
  (project root with duplicate serve_frontend.py, backend/, and system temp dir)
- /automation returns 200 with exact automation.html bytes
- /automation/, /automation.html, /pages/automation.html redirect (302) -> /automation
- Automation JS, CSS, and navigation.js return 200 with proper MIME types
- Existing routes (/overview, /applications, /login, etc.) return 200
- Unknown routes and traversal attempts return 404
- Occupied port is refused cleanly without terminating existing listeners
"""
from __future__ import annotations

import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import urllib.error
import urllib.request

STAGING_ROOT = Path(__file__).resolve().parent
PROJECT_ROOT = STAGING_ROOT.parent
EXPECTED_SERVER_FILE = (STAGING_ROOT / "serve_staging_frontend.py").resolve()
EXPECTED_AUTO_HTML = (STAGING_ROOT / "frontend" / "pages" / "automation.html").resolve()
LAUNCHER = (STAGING_ROOT / "start_staging_frontend.py").resolve()

sys.path.insert(0, str(STAGING_ROOT))
from start_staging_frontend import load_staging_frontend_module  # noqa: E402


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _http_get(url: str):
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        resp = opener.open(url, timeout=5)
        return resp.status, dict(resp.headers), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def main() -> int:
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, cond: bool, detail: str = "") -> None:
        checks.append((name, bool(cond), detail))
        print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" :: {detail}" if detail else ""))

    # 1. CWD-independent deterministic loading (project root, backend/, temp dir)
    orig_cwd = os.getcwd()
    try:
        for label, cwd_path in (
            ("project_root", PROJECT_ROOT),
            ("staging_backend", STAGING_ROOT / "backend"),
            ("temp_dir", Path(tempfile.gettempdir())),
        ):
            os.chdir(cwd_path)
            mod = load_staging_frontend_module(force_reload=True)
            ok = (
                Path(mod.__file__).resolve() == EXPECTED_SERVER_FILE
                and "/automation" in mod.CLEAN_ROUTES
                and Path(mod.CLEAN_ROUTES["/automation"]).resolve() == EXPECTED_AUTO_HTML
            )
            check(f"Deterministic module load from {label}", ok, f"file={mod.__file__}")
    finally:
        os.chdir(orig_cwd)

    # 2. Spin up server on isolated free port
    mod = load_staging_frontend_module(force_reload=True)
    server = mod.create_server("127.0.0.1", 0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        # /automation serves exact automation.html
        st, hdrs, body = _http_get(f"{base}/automation")
        expected_bytes = EXPECTED_AUTO_HTML.read_bytes()
        check(
            "GET /automation returns 200 with exact automation.html",
            st == 200 and body == expected_bytes and "text/html" in hdrs.get("Content-Type", ""),
            f"status={st} bytes={len(body)} expected={len(expected_bytes)}",
        )

        # Query string preserved on trailing-slash and legacy redirects
        for src, expected_loc in (
            ("/automation/", "/automation"),
            ("/automation/?tab=queue", "/automation?tab=queue"),
            ("/automation.html", "/automation"),
            ("/pages/automation.html", "/automation"),
            ("/pages/automation.html?foo=1", "/automation?foo=1"),
        ):
            st, hdrs, _ = _http_get(f"{base}{src}")
            check(
                f"GET {src} redirects 302 -> {expected_loc}",
                st == 302 and hdrs.get("Location") == expected_loc,
                f"status={st} loc={hdrs.get('Location')}",
            )

        # Automation assets
        for asset, expected_ct in (
            ("/js/pages/automation.js", "application/javascript"),
            ("/css/pages/automation.css", "text/css"),
            ("/js/navigation.js", "application/javascript"),
        ):
            st, hdrs, body = _http_get(f"{base}{asset}")
            check(
                f"GET {asset} returns 200 ({expected_ct})",
                st == 200 and expected_ct in hdrs.get("Content-Type", "") and len(body) > 100,
                f"status={st} ct={hdrs.get('Content-Type')} bytes={len(body)}",
            )

        # Existing core routes regression
        for route in (
            "/", "/login", "/register", "/overview", "/action-center", "/career",
            "/documents", "/job-workspace", "/ai-job-intelligence",
            "/application-review", "/applications", "/analytics",
            "/interview-prep", "/interview-readiness", "/settings",
        ):
            st, _, body = _http_get(f"{base}{route}")
            check(f"Core route {route} returns 200", st == 200 and len(body) > 100, f"status={st}")

        # Unknown & traversal routes return 404
        for bad in ("/does-not-exist", "/automation/unknown", "/../serve_staging_frontend.py", "/js/../pages/automation.html"):
            st, _, _ = _http_get(f"{base}{bad}")
            check(f"Bad route {bad} returns 404", st == 404, f"status={st}")

        # 3. Occupied-port safety check (must fail cleanly without stealing port)
        proc = subprocess.run(
            [sys.executable, str(LAUNCHER), "--port", str(port)],
            capture_output=True,
            text=True,
            timeout=5,
        )
        check(
            "Launcher refuses already-occupied port cleanly",
            proc.returncode != 0 and "already in use" in (proc.stderr or "").lower(),
            f"rc={proc.returncode} err={proc.stderr.strip()[:120]}",
        )
    finally:
        server.shutdown()
        server.server_close()

    # 4. Also verify launcher refuses occupied port 5588 cleanly (without disturbing PID 8788!)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        port_5588_busy = sock.connect_ex(("127.0.0.1", 5588)) == 0
    if port_5588_busy:
        proc5588 = subprocess.run(
            [sys.executable, str(LAUNCHER), "--port", "5588"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        check(
            "Launcher leaves live port 5588 untouched",
            proc5588.returncode != 0 and "already in use" in (proc5588.stderr or "").lower(),
            f"rc={proc5588.returncode}",
        )

    passed = sum(1 for _, ok, _ in checks if ok)
    print(f"\nROUTE REGRESSION SUMMARY: {passed}/{len(checks)} passed")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
