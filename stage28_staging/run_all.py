"""Single-command launcher for ApplyFlow AI (Phase 5.8 Staging: Frontend + Backend + DB + Mock Sites).

Usage (from project root):
    python stage28_staging/run_all.py

Stops everything cleanly with Ctrl+C.
Never touches production backend/, frontend/, applyflow DB, .env, or .env.staging.
"""
from __future__ import annotations

import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from urllib.parse import urlsplit

STAGING_ROOT = Path(__file__).resolve().parent
BACKEND_DIR = STAGING_ROOT / "backend"
FRONTEND_LAUNCHER = STAGING_ROOT / "start_staging_frontend.py"
DATA_ROOT = STAGING_ROOT / ".local_manual_env"
PG_DATA = DATA_ROOT / "pg_data"
PG_LOG = DATA_ROOT / "pg_server.log"
UPLOAD_DIR = DATA_ROOT / "uploads"
CONFIG_META = DATA_ROOT / "meta.json"
BE_LOG = DATA_ROOT / "backend.log"
FE_LOG = DATA_ROOT / "frontend.log"

PG_BIN = Path(r"C:\Program Files\PostgreSQL\17\bin")
KNOWN_PYJWT_VENV = Path(
    r"C:\Users\koppa\.gemini\antigravity\brain\4ef7f5cb-8838-474c-9996-4dee5a2a1017\scratch\s2154_venv\Scripts\python.exe"
)

MOCK_SUBMISSIONS: list[dict] = []


def _port_open(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.3)
        return s.connect_ex((host, port)) == 0


def _pick_backend_python() -> str:
    env_py = (os.environ.get("APPLYFLOW_BACKEND_PYTHON") or "").strip()
    if env_py and Path(env_py).is_file():
        return env_py
    if KNOWN_PYJWT_VENV.is_file():
        return str(KNOWN_PYJWT_VENV)
    return sys.executable


# ---- Built-in controlled local mock career sites for safe /automation testing ----
_MOCK_PAGES = {
    "/greenhouse/job": (200, """<!doctype html><html><head><title>Backend Engineer — Acme Cloud (Greenhouse)</title></head>
<body data-greenhouse="true"><h1 data-company="Acme Cloud">Backend Engineer</h1><div class="company-name">Acme Cloud</div>
<form id="application_form" method="post" action="/greenhouse/submit" enctype="multipart/form-data">
<label for="fn">First Name *</label><input id="fn" name="first_name" required />
<label for="ln">Last Name *</label><input id="ln" name="last_name" required />
<label for="em">Email *</label><input id="em" name="email" type="email" required />
<label for="ph">Phone *</label><input id="ph" name="phone" type="tel" required />
<label for="rs">Resume/CV *</label><input id="rs" name="resume" type="file" required />
<label for="why">Why are you interested in this role? *</label><textarea id="why" name="why" required></textarea>
<button type="submit">Submit Application</button></form></body></html>"""),
    "/lever/job": (200, """<!doctype html><html><head><title>Python Developer — NovaTech (Lever)</title></head>
<body class="lever-application"><h1 class="posting-headline">Python Developer</h1><div class="company-name">NovaTech</div>
<form method="post" action="/lever/submit" enctype="multipart/form-data">
<label for="nm">Full Name *</label><input id="nm" name="name" required />
<label for="em">Email *</label><input id="em" name="email" type="email" required />
<label for="li">LinkedIn URL *</label><input id="li" name="linkedin" required />
<label for="gh">GitHub URL</label><input id="gh" name="github" />
<label for="rs">Resume *</label><input id="rs" name="resume" type="file" required />
<button type="submit">Submit Application</button></form></body></html>"""),
    "/gforms-aria/job": (200, """<!doctype html><html><head><title>Platform Intern (Google Forms ARIA)</title>
<meta property="og:site_name" content="Google Docs" /></head>
<body data-platform="google_forms"><h1 role="heading">Platform Engineering Intern Application</h1>
<div role="list">
<div role="listitem"><div role="heading">Full Name *</div><input type="text" aria-label="Full Name" required /></div>
<div role="listitem"><div role="heading">Email Address *</div><input type="email" aria-label="Email Address" required /></div>
</div>
<div role="button" jsname="X5DuWc">Clear form</div>
<div role="button" jsname="M2UYVd" onclick="submitAria()">Submit</div>
<script>function submitAria(){fetch('/gforms-aria/submit',{method:'POST'}).then(r=>r.text()).then(h=>{document.open();document.write(h);document.close();});}</script>
</body></html>"""),
    "/manual-review/job": (200, """<!doctype html><html><head><title>Solutions Architect — Manual Review Mock</title></head>
<body><h1>Solutions Architect Application</h1><div class="company-name">CustomCorp</div>
<form><label for="fn">Full Name *</label><input id="fn" name="full_name" required />
<label for="em">Email *</label><input id="em" name="email" type="email" required />
<label for="nt">Optional note</label><input id="nt" name="custom_note" /></form></body></html>"""),
    "/missing/job": (200, """<!doctype html><html><head><title>Product Analyst — BrightPath</title></head>
<body><h1>Product Analyst</h1><div class="company-name">BrightPath</div>
<form method="post" action="/missing/submit">
<label for="fn">Full Name *</label><input id="fn" name="full_name" required />
<label for="sal">Expected Salary (CTC) *</label><input id="sal" name="expected_salary" required />
<button type="submit">Submit Application</button></form></body></html>"""),
    "/workday/job": (200, """<!doctype html><html><head><title>Workday Sign In</title></head>
<body data-platform="workday"><h1>Workday Sign In</h1><p>Sign in to apply.</p>
<form><label for="u">Email</label><input id="u" type="email" /><label for="p">Password</label><input id="p" type="password" />
<button type="submit">Sign In</button></form></body></html>"""),
    "/fail/500": (500, "<html><body>Internal Server Error</body></html>"),
}

_MOCK_POSTS = {
    "/greenhouse/submit": "<html><body><h1>Thank you for applying!</h1><p>Confirmation number: GH-TEST-1001</p></body></html>",
    "/lever/submit": "<html><body><h1>Application submitted</h1><p>Reference ID: LV-TEST-2002</p></body></html>",
    "/gforms-aria/submit": "<html><body><h1>Your response has been recorded.</h1><p>Confirmation number: GFA-TEST-6006</p></body></html>",
    "/missing/submit": "<html><body><h1>Application submitted</h1><p>Reference ID: BP-TEST-5005</p></body></html>",
}


class _MockHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):  # noqa: A002
        return

    def _send_html(self, code: int, body: str) -> None:
        raw = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path in _MOCK_PAGES:
            code, html = _MOCK_PAGES[path]
            self._send_html(code, html)
            return
        self._send_html(404, "<html><body>Not Found</body></html>")

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or "0")
        if length > 0:
            self.rfile.read(length)
        path = urlsplit(self.path).path
        MOCK_SUBMISSIONS.append({"path": path, "bytes": length})
        body = _MOCK_POSTS.get(path)
        self._send_html(200 if body else 404, body or "<html><body>Not Found</body></html>")


def _ensure_postgres(pg_port: int) -> tuple[str, str, str, bool]:
    """Initialize (once) and start the isolated PostgreSQL 17 cluster."""
    DATA_ROOT.mkdir(parents=True, exist_ok=True)
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

    initdb = str(PG_BIN / "initdb.exe")
    pg_ctl = str(PG_BIN / "pg_ctl.exe")
    psql = str(PG_BIN / "psql.exe")
    pg_user = "applyflow_local"
    pg_db = "applyflow_p58_local"

    first_time = not (PG_DATA / "PG_VERSION").is_file()
    if CONFIG_META.is_file() and not first_time:
        meta = json.loads(CONFIG_META.read_text(encoding="utf-8"))
        pg_pass = meta["pg_pass"]
        jwt_secret = meta["jwt_secret"]
    else:
        pg_pass = secrets.token_urlsafe(24)
        jwt_secret = secrets.token_hex(32)
        if PG_DATA.exists():
            subprocess.run([pg_ctl, "-D", str(PG_DATA), "-m", "fast", "stop"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            shutil.rmtree(PG_DATA, ignore_errors=True)
        pw_file = DATA_ROOT / ".pgpw_tmp"
        pw_file.write_text(pg_pass, encoding="utf-8")
        try:
            subprocess.run(
                [initdb, "-D", str(PG_DATA), "-U", pg_user, f"--pwfile={pw_file}", "--auth=scram-sha-256", "--encoding=UTF8", "--no-locale"],
                check=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        finally:
            pw_file.unlink(missing_ok=True)
        with (PG_DATA / "postgresql.conf").open("a", encoding="utf-8") as f:
            f.write(f"\nlisten_addresses = '127.0.0.1'\nport = {pg_port}\nmax_connections = 50\n")
        CONFIG_META.write_text(json.dumps({"pg_pass": pg_pass, "jwt_secret": jwt_secret}), encoding="utf-8")
        first_time = True

    if not _port_open(pg_port):
        subprocess.run(
            [pg_ctl, "-D", str(PG_DATA), "-l", str(PG_LOG), "-o", f"-h 127.0.0.1 -p {pg_port}", "start", "-w"],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    if first_time:
        pg_env = os.environ.copy()
        pg_env["PGPASSWORD"] = pg_pass
        subprocess.run(
            [psql, "-h", "127.0.0.1", "-p", str(pg_port), "-U", pg_user, "-d", "postgres", "-v", "ON_ERROR_STOP=1", "-c", f"CREATE DATABASE {pg_db};"],
            env=pg_env,
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    return f"postgresql+psycopg2://{pg_user}:{pg_pass}@127.0.0.1:{pg_port}/{pg_db}", jwt_secret, pg_db, first_time


def _seed_demo_account(be_py: str, be_env: dict[str, str]) -> None:
    seed_code = f"""
import sys
from pathlib import Path
sys.path.insert(0, r"{BACKEND_DIR}")
import models
from models.database import SessionLocal
from models.user import User
from models.profile import Profile, Education, Experience, Skill, Link
from models.document import Document
from security.password import get_password_hash

db = SessionLocal()
if not db.query(User).filter(User.email == "demo@applyflow.local").first():
    u = User(full_name="Aarav Nair", email="demo@applyflow.local", hashed_password=get_password_hash("ApplyFlowDemo!2026"), is_active=True)
    db.add(u)
    db.flush()
    p = Profile(
        user_id=u.id, headline="Python & FastAPI Backend Engineer",
        summary="Built scalable REST APIs using Python, FastAPI, PostgreSQL, and Docker.",
        phone="+91 9876543210", address="Bengaluru, India", target_role="Backend Engineer",
        work_authorization="Authorized to work in India", notice_period="Immediate",
        onboarding_completed=True, completeness=90,
    )
    db.add(p)
    db.flush()
    db.add(Education(profile_id=p.id, institution="PES University", degree="B.Tech Computer Science", start_year=2022, end_year=2026))
    db.add(Experience(profile_id=p.id, company="CampusCloud", title="Backend Intern", start_date="2025-05", end_date="2025-08", description="Built FastAPI endpoints and automated tests."))
    for sk in ("Python", "FastAPI", "PostgreSQL", "Docker", "SQL", "Git"):
        db.add(Skill(profile_id=p.id, name=sk, category="Technical", level=4))
    db.add(Link(profile_id=p.id, platform="LinkedIn", url="https://linkedin.com/in/aarav-nair-demo"))
    db.add(Link(profile_id=p.id, platform="GitHub", url="https://github.com/aarav-nair-demo"))
    res_path = Path(r"{UPLOAD_DIR}") / "aarav_nair_resume.txt"
    res_bytes = b"Aarav Nair\\nPython & FastAPI Backend Engineer\\nSkills: Python, FastAPI, PostgreSQL, Docker, SQL, Git\\n"
    res_path.write_bytes(res_bytes)
    db.add(Document(user_id=u.id, filename="aarav_nair_resume.txt", original_name="Aarav_Nair_Resume.txt", category="resume", file_type="text/plain", size_bytes=len(res_bytes), is_default=True, url="/documents/1/download", stored_path=str(res_path)))
    db.commit()
db.close()
"""
    tmp_seed = DATA_ROOT / "_seed_once.py"
    tmp_seed.write_text(seed_code, encoding="utf-8")
    try:
        subprocess.run([be_py, str(tmp_seed)], env=be_env, check=True)
    finally:
        tmp_seed.unlink(missing_ok=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run ApplyFlow AI frontend + backend + isolated DB + mock sites together.")
    parser.add_argument("--frontend-port", type=int, default=5589)
    parser.add_argument("--backend-port", type=int, default=8089)
    parser.add_argument("--pg-port", type=int, default=55491)
    parser.add_argument("--mock-port", type=int, default=18958)
    args = parser.parse_args()

    for label, p in (("frontend", args.frontend_port), ("backend", args.backend_port)):
        if _port_open(p):
            print(f"ERROR: {label} port {p} is already in use. Stop the existing process or pass another port.", file=sys.stderr)
            return 1

    be_py = _pick_backend_python()
    print("Starting isolated PostgreSQL 17...", flush=True)
    db_url, jwt_secret, pg_db, first_time = _ensure_postgres(args.pg_port)

    be_env = os.environ.copy()
    be_env.update({
        "ENVIRONMENT": "development",
        "DEBUG": "false",
        "DATABASE_URL": db_url,
        "JWT_SECRET": jwt_secret,
        "UPLOAD_DIR": str(UPLOAD_DIR),
        "AUTH_RATE_LIMIT_ENABLED": "false",
        "ALLOWED_ORIGINS": f"http://127.0.0.1:{args.frontend_port},http://localhost:{args.frontend_port}",
        "LOCAL_AI_ENABLED": "true",
        "LOCAL_AI_PROVIDER": "ollama",
        "LOCAL_AI_OLLAMA_BASE_URL": "http://127.0.0.1:11434",
        "LOCAL_AI_MODEL": "qwen2.5:3b",
        "LOCAL_AI_EMBED_MODEL": "nomic-embed-text",
        "LOCAL_AI_WARMUP_ON_STARTUP": "true",
        "LOCAL_AI_REQUEST_TIMEOUT_SECONDS": "60",
        "AUTOMATION_ALLOW_LOOPBACK_FOR_TEST": "true",
        "AUTOMATION_PLAYWRIGHT_PYTHON": sys.executable,
        "PYTHONPATH": str(BACKEND_DIR),
    })

    print("Applying Alembic migrations...", flush=True)
    subprocess.run([be_py, "-m", "alembic", "-c", str(BACKEND_DIR / "alembic.ini"), "upgrade", "head"], cwd=str(BACKEND_DIR), env=be_env, check=True)
    if first_time:
        print("Seeding demo account (demo@applyflow.local)...", flush=True)
        _seed_demo_account(be_py, be_env)

    be_log = BE_LOG.open("w", encoding="utf-8")
    fe_log = FE_LOG.open("w", encoding="utf-8")

    be_proc = subprocess.Popen(
        [be_py, "-u", "-m", "uvicorn", "app:app", "--host", "127.0.0.1", "--port", str(args.backend_port)],
        cwd=str(BACKEND_DIR),
        env=be_env,
        stdout=be_log,
        stderr=subprocess.STDOUT,
    )
    fe_proc = subprocess.Popen(
        [sys.executable, "-u", str(FRONTEND_LAUNCHER), "--host", "127.0.0.1", "--port", str(args.frontend_port), "--backend-port", str(args.backend_port)],
        cwd=str(STAGING_ROOT),
        stdout=fe_log,
        stderr=subprocess.STDOUT,
    )

    mock_srv = None
    if not _port_open(args.mock_port):
        mock_srv = ThreadingHTTPServer(("127.0.0.1", args.mock_port), _MockHandler)
        threading.Thread(target=mock_srv.serve_forever, daemon=True).start()

    for _ in range(60):
        ok_be = ok_fe = False
        try:
            ok_be = urllib.request.urlopen(f"http://127.0.0.1:{args.backend_port}/health", timeout=1).status == 200
        except Exception:
            pass
        try:
            ok_fe = urllib.request.urlopen(f"http://127.0.0.1:{args.frontend_port}/automation", timeout=1).status == 200
        except Exception:
            pass
        if ok_be and ok_fe:
            break
        time.sleep(0.25)

    print("\n============================================================")
    print("  ApplyFlow AI is RUNNING (press Ctrl+C to stop all)")
    print("============================================================")
    print(f"  App URL         : http://127.0.0.1:{args.frontend_port}")
    print(f"  Onboarding      : http://127.0.0.1:{args.frontend_port}/onboarding")
    print(f"  Auto-Apply      : http://127.0.0.1:{args.frontend_port}/automation")
    print(f"  Backend API     : http://127.0.0.1:{args.backend_port}/docs")
    print(f"  Mock Job Sites  : http://127.0.0.1:{args.mock_port}/greenhouse/job")
    print(f"  Database (iso)  : {pg_db} (127.0.0.1:{args.pg_port})")
    print("  Demo Login      : demo@applyflow.local / ApplyFlowDemo!2026")
    print("============================================================\n", flush=True)

    try:
        while True:
            time.sleep(1)
            if be_proc.poll() is not None or fe_proc.poll() is not None:
                print(f"A server exited unexpectedly (backend={be_proc.returncode}, frontend={fe_proc.returncode}). Check {DATA_ROOT}.", file=sys.stderr)
                break
    except KeyboardInterrupt:
        print("\nStopping ApplyFlow AI...")
    finally:
        if mock_srv:
            mock_srv.shutdown()
        for proc in (fe_proc, be_proc):
            try:
                proc.terminate()
            except Exception:
                pass
        subprocess.run([str(PG_BIN / "pg_ctl.exe"), "-D", str(PG_DATA), "-m", "fast", "stop"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        be_log.close()
        fe_log.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
