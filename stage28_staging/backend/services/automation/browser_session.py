"""Per-user dedicated persistent browser session helper (Phase 5.8).

Security & privacy design:
- NEVER reads, copies, decrypts, or attaches to the user's personal Chrome/Edge/Brave/Opera
  `User Data` directory.
- Instead, manages isolated per-browser ApplyFlow profile folders under
  `UPLOAD_DIR/automation_browser_profiles/user_<id>/<browser_id>/` (plus legacy root fallback).
- When checking session status or launching automation, if the preferred browser has no saved
  session (`connected: False`), automatically checks all other installed browsers (Chrome, Edge,
  Brave, Opera) and reuses the first connected ApplyFlow session.
- The student signs in to Google/SSO once themselves (including MFA/passkeys).
  ApplyFlow AI never sees, types, or stores external passwords.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import subprocess
import threading
from typing import Any, Dict, List, Optional

from config import settings

_LOCK = threading.Lock()
_OPEN_PROCS: Dict[tuple[int, str], subprocess.Popen] = {}
_PROFILE_LOCKS: Dict[tuple[int, str], threading.Lock] = {}

_BROWSER_DEFS = (
    (
        "chrome",
        "Google Chrome",
        (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            "/usr/bin/google-chrome",
            "/usr/bin/chromium",
            "/usr/bin/chromium-browser",
        ),
    ),
    (
        "edge",
        "Microsoft Edge",
        (
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            "/usr/bin/microsoft-edge",
        ),
    ),
    (
        "brave",
        "Brave",
        (
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
            str(Path.home() / "AppData/Local/BraveSoftware/Brave-Browser/Application/brave.exe"),
            "/usr/bin/brave-browser",
        ),
    ),
    (
        "opera",
        "Opera",
        (
            str(Path.home() / "AppData/Local/Programs/Opera/opera.exe"),
            r"C:\Program Files\Opera\opera.exe",
            "/usr/bin/opera",
        ),
    ),
)

_VALID_BROWSER_IDS = {b[0] for b in _BROWSER_DEFS}


def _profiles_root() -> Path:
    root = (Path(settings.UPLOAD_DIR).resolve() / "automation_browser_profiles").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def get_user_profile_dir(user_id: int) -> Path:
    root = _profiles_root()
    pdir = (root / f"user_{int(user_id)}").resolve()
    if not pdir.is_relative_to(root):
        raise ValueError("Invalid browser profile path")
    return pdir


def get_browser_profile_dir(user_id: int, browser_id: str) -> Path:
    bid = str(browser_id or "").strip().lower()
    if bid not in _VALID_BROWSER_IDS:
        raise ValueError(f"Unsupported browser id: {browser_id}")
    udir = get_user_profile_dir(user_id)
    bdir = (udir / bid).resolve()
    if not bdir.is_relative_to(udir):
        raise ValueError("Invalid browser profile path")
    return bdir


def get_profile_lock(user_id: int, browser_id: Optional[str] = None) -> threading.Lock:
    key = (int(user_id), str(browser_id or "default").strip().lower())
    with _LOCK:
        lk = _PROFILE_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _PROFILE_LOCKS[key] = lk
        return lk


def detect_installed_browsers() -> List[Dict[str, str]]:
    found: List[Dict[str, str]] = []
    for bid, name, paths in _BROWSER_DEFS:
        for p in paths:
            if Path(p).is_file():
                found.append({"id": bid, "name": name, "executable": p})
                break
    return found


def _resolve_browser(browser_id: Optional[str] = None) -> Optional[Dict[str, str]]:
    installed = detect_installed_browsers()
    if not installed:
        return None
    if browser_id:
        want = str(browser_id).strip().lower()
        for b in installed:
            if b["id"] == want:
                return b
    return installed[0]


def _read_meta(pdir: Path) -> Dict[str, Any]:
    mf = pdir / "browser_meta.json"
    if not mf.is_file():
        return {}
    try:
        return json.loads(mf.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_meta(pdir: Path, data: Dict[str, Any]) -> None:
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "browser_meta.json").write_text(json.dumps(data, indent=2), encoding="utf-8")


def _dir_has_session(pdir: Path) -> bool:
    """Check Chromium Cookies DB size ONLY (never reads or decrypts cookie contents).

    A blank Chromium Cookies SQLite DB created on first launch is 20,480 bytes;
    real saved site logins grow it past 24 KB.
    """
    if not pdir.is_dir():
        return False
    for rel in ("Default/Network/Cookies", "Default/Cookies"):
        fp = pdir / rel
        if fp.is_file() and fp.stat().st_size > 24576:
            return True
    return False


def _is_proc_open(user_id: int, browser_id: str) -> bool:
    key = (int(user_id), browser_id)
    with _LOCK:
        proc = _OPEN_PROCS.get(key)
        if proc is None:
            return False
        if proc.poll() is not None:
            _OPEN_PROCS.pop(key, None)
            return False
        return True


def is_signin_window_open(user_id: int, browser_id: Optional[str] = None) -> bool:
    if browser_id:
        return _is_proc_open(user_id, str(browser_id).strip().lower())
    return any(_is_proc_open(user_id, b[0]) for b in _BROWSER_DEFS)


def _candidate_profile_dirs(user_id: int) -> List[Dict[str, Any]]:
    """Return ordered candidate ApplyFlow profiles across all installed browsers + legacy root."""
    installed = detect_installed_browsers()
    udir = get_user_profile_dir(user_id)
    root_meta = _read_meta(udir)
    pref_id = str(root_meta.get("browser_id") or "").strip().lower()

    # Order: preferred browser first, then all remaining installed browsers
    ordered = sorted(installed, key=lambda b: (0 if b["id"] == pref_id else 1))
    candidates: List[Dict[str, Any]] = []
    for b in ordered:
        bdir = get_browser_profile_dir(user_id, b["id"])
        meta = _read_meta(bdir)
        connected = _dir_has_session(bdir)
        is_open = _is_proc_open(user_id, b["id"])
        # Backwards compatibility: check legacy user_<id>/ root profile for its recorded browser_id
        legacy_match = False
        if not connected and pref_id == b["id"] and _dir_has_session(udir):
            connected = True
            bdir = udir
            meta = root_meta
            legacy_match = True
        candidates.append({
            "id": b["id"],
            "name": b["name"],
            "executable": b["executable"],
            "profile_dir": bdir,
            "connected": connected,
            "browser_open": is_open,
            "last_opened_at": meta.get("last_opened_at"),
            "legacy": legacy_match,
        })
    return candidates


def has_saved_session(user_id: int, browser_id: Optional[str] = None) -> bool:
    cands = _candidate_profile_dirs(user_id)
    if browser_id:
        want = str(browser_id).strip().lower()
        return any(c["id"] == want and c["connected"] for c in cands)
    return any(c["connected"] for c in cands)


def get_browser_session_status(user_id: int) -> Dict[str, Any]:
    cands = _candidate_profile_dirs(user_id)
    udir = get_user_profile_dir(user_id)
    root_meta = _read_meta(udir)
    connected_cands = [c for c in cands if c["connected"]]
    active = connected_cands[0] if connected_cands else (cands[0] if cands else None)
    selected_id = root_meta.get("browser_id") or (active["id"] if active else None)
    if selected_id and not any(c["id"] == selected_id and c["connected"] for c in cands) and connected_cands:
        # Auto-select the first connected browser when preferred browser has no session!
        selected_id = connected_cands[0]["id"]
    selected_name = next((c["name"] for c in cands if c["id"] == selected_id), None)
    return {
        "installed_browsers": [
            {
                "id": c["id"],
                "name": c["name"],
                "connected": c["connected"],
                "browser_open": c["browser_open"],
                "last_opened_at": c["last_opened_at"],
            }
            for c in cands
        ],
        "connected_browsers": [c["id"] for c in connected_cands],
        "selected_browser": selected_id,
        "selected_browser_name": selected_name,
        "profile_exists": any(c["profile_dir"].is_dir() for c in cands) or udir.is_dir(),
        "connected": bool(connected_cands),
        "browser_open": any(c["browser_open"] for c in cands),
        "last_opened_at": active["last_opened_at"] if active else None,
        "fallback_used": bool(
            connected_cands
            and root_meta.get("browser_id")
            and connected_cands[0]["id"] != root_meta.get("browser_id")
        ),
    }


def open_signin_browser(
    user_id: int,
    browser_id: Optional[str] = None,
    start_url: str = "https://accounts.google.com/",
) -> Dict[str, Any]:
    """Launch a real visible desktop browser with an isolated per-browser ApplyFlow profile."""
    chosen = _resolve_browser(browser_id)
    if not chosen:
        raise RuntimeError("No supported Chromium browser (Chrome, Edge, Brave, or Opera) was found on this computer.")

    bid = chosen["id"]
    if _is_proc_open(user_id, bid):
        return {
            **get_browser_session_status(user_id),
            "already_open": True,
            "message": f"{chosen['name']} sign-in window is already open. Sign in, then close it to save your session.",
        }

    udir = get_user_profile_dir(user_id)
    bdir = get_browser_profile_dir(user_id, bid)
    bdir.mkdir(parents=True, exist_ok=True)
    now_iso = datetime.now(timezone.utc).isoformat()
    _write_meta(bdir, {"browser_id": bid, "browser_name": chosen["name"], "last_opened_at": now_iso})
    _write_meta(udir, {"browser_id": bid, "browser_name": chosen["name"], "last_opened_at": now_iso})

    # Clean normal desktop launch — NO Playwright automation/webdriver flags!
    cmd = [
        chosen["executable"],
        f"--user-data-dir={str(bdir)}",
        "--no-first-run",
        "--no-default-browser-check",
        start_url,
    ]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with _LOCK:
        _OPEN_PROCS[(int(user_id), bid)] = proc

    return {
        **get_browser_session_status(user_id),
        "launched": True,
        "message": f"Opened {chosen['name']}! Sign in to your Google account once, then close that browser window to save the session for ApplyFlow AI.",
    }


def clear_user_session(user_id: int) -> Dict[str, Any]:
    if is_signin_window_open(user_id):
        raise RuntimeError("Close any open ApplyFlow sign-in browser window before clearing saved sessions.")
    udir = get_user_profile_dir(user_id)
    root = _profiles_root()
    if udir.is_dir() and udir.is_relative_to(root):
        shutil.rmtree(udir, ignore_errors=False)
    return {
        **get_browser_session_status(user_id),
        "cleared": True,
    }


def get_automation_browser_config(user_id: int) -> Dict[str, Optional[str]]:
    """Select the user's connected, unlocked ApplyFlow browser profile across installed browsers.

    If the preferred (most recently opened) browser's sign-in window is still open,
    STOP and ask the user to close it instead of silently falling back to an older empty browser.
    """
    cands = _candidate_profile_dirs(user_id)
    if cands and cands[0]["browser_open"]:
        return {
            "user_data_dir": None,
            "executable_path": None,
            "browser_id": cands[0]["id"],
            "browser_name": cands[0]["name"],
            "window_open": "true",
        }
    for c in cands:
        if c["connected"] and not c["browser_open"]:
            return {
                "user_data_dir": str(c["profile_dir"]),
                "executable_path": c["executable"],
                "browser_id": c["id"],
                "browser_name": c["name"],
                "window_open": "false",
            }
    open_cand = next((c for c in cands if c["browser_open"]), None)
    if open_cand:
        return {
            "user_data_dir": None,
            "executable_path": None,
            "browser_id": open_cand["id"],
            "browser_name": open_cand["name"],
            "window_open": "true",
        }
    return {
        "user_data_dir": None,
        "executable_path": None,
        "browser_id": None,
        "browser_name": None,
        "window_open": "false",
    }
