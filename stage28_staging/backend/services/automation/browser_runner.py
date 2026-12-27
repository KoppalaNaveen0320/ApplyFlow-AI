"""Isolated Playwright Chromium browser automation runner (Phase 5.8 Evidence Upgrade).

Coordinates:
- SSRF-safe URL & sub-request enforcement (allow_loopback_for_test=False by default)
- Isolated Playwright context per job item via _pw_worker.py subprocess
- Google Forms ARIA + standard ATS control detection (radio, checkbox, listbox, Next/Submit)
- Real post-fill DOM verification using 6 explicit evidence states:
    filled_verified | filled_unverified | missing_information |
    unsupported_field | fill_failed | not_attempted
- Secure bounded PNG screenshot capture (before_fill / after_fill / after_submit)
- Structured Manual Review diagnostics explaining exactly what completed, what paused, and next steps
"""
from __future__ import annotations

from datetime import datetime, timezone
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional
from urllib.parse import urlparse

from services.automation.adapters import BaseApplicationAdapter, select_adapter
from services.automation.profile_mapper import map_form_fields
from services.url_security import SSRFError, validate_public_url

WORKER_SCRIPT = Path(__file__).resolve().parent / "_pw_worker.py"
MAX_FORM_STEPS = 12


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_playwright_python() -> str:
    override = (os.environ.get("AUTOMATION_PLAYWRIGHT_PYTHON") or "").strip()
    if override and Path(override).is_file():
        return override
    if importlib.util.find_spec("playwright") is not None:
        return sys.executable
    for candidate_name in ("python", "python3"):
        found = shutil.which(candidate_name)
        if found and os.path.normcase(found) != os.path.normcase(sys.executable):
            return found
    for fallback in (
        r"C:\Users\koppa\AppData\Local\Programs\Python\Python312\python.exe",
        r"C:\Users\koppa\AppData\Local\Programs\Python\Python311\python.exe",
        r"C:\Program Files\Python312\python.exe",
        r"C:\Program Files\Python311\python.exe",
    ):
        if Path(fallback).is_file():
            return fallback
    return sys.executable


def _is_loopback_http(url: str) -> bool:
    parsed = urlparse(url)
    if (parsed.scheme or "").lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if host in ("localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _validate_target_url(url: str, allow_loopback_for_test: bool) -> None:
    if allow_loopback_for_test and _is_loopback_http(url):
        return
    validate_public_url(url)


def _source_label(raw_source: str) -> str:
    s = str(raw_source or "")
    if s.startswith("user:") or s.startswith("profile") or s.startswith("education:") or s.startswith("experience:"):
        return "saved_profile"
    if s.startswith("document:"):
        return "resume"
    if s.startswith("saved_answer:"):
        return "saved_answer"
    if s.startswith("ai_ollama:"):
        return "ollama_ai"
    if s.startswith("unsupported:"):
        return "unsupported"
    if s.startswith("blocked:") or s.startswith("escalated:"):
        return "policy_blocked"
    return "none"


def build_evidence_summary(
    *,
    field_log: List[Dict[str, Any]],
    missing_fields: List[Dict[str, Any]],
    resume_doc: Optional[Dict[str, Any]],
    status: str,
    manual_review_reason: Optional[str],
    platform: str,
) -> Dict[str, Any]:
    """Compute exact truthful counts, document upload proof, AI answer log, and review guidance."""
    field_entries = [e for e in field_log if e.get("record_type") == "field"]
    verified_count = sum(1 for e in field_entries if e.get("evidence_state") == "filled_verified")
    unverified_count = sum(1 for e in field_entries if e.get("evidence_state") == "filled_unverified")
    filled_count = verified_count + unverified_count
    missing_count = sum(1 for e in field_entries if e.get("evidence_state") == "missing_information")
    unsupported_count = sum(1 for e in field_entries if e.get("evidence_state") == "unsupported_field")
    failed_count = sum(1 for e in field_entries if e.get("evidence_state") == "fill_failed")
    not_attempted_count = sum(1 for e in field_entries if e.get("evidence_state") == "not_attempted")

    upload_entries = [e for e in field_entries if e.get("action") == "upload"]
    if upload_entries:
        u0 = upload_entries[-1]
        doc_info = {
            "selected_filename": (resume_doc or {}).get("name") or u0.get("value"),
            "attempted": True,
            "status": u0.get("evidence_state"),
            "verified": bool(u0.get("dom_verified")),
            "reason": u0.get("reason"),
        }
    elif any(e.get("field_type") == "file" and e.get("evidence_state") == "unsupported_field" for e in field_entries):
        doc_info = {
            "selected_filename": (resume_doc or {}).get("name"),
            "attempted": False,
            "status": "unsupported_field",
            "verified": False,
            "reason": "Form file upload requires manual upload (e.g. Google Drive sign-in).",
        }
    else:
        doc_info = {
            "selected_filename": (resume_doc or {}).get("name"),
            "attempted": False,
            "status": "not_required" if resume_doc else "no_resume_selected",
            "verified": False,
            "reason": None,
        }

    ai_answers = [
        {
            "question": e.get("field"),
            "answer": e.get("value") or "",
            "inserted": e.get("evidence_state") in ("filled_verified", "filled_unverified"),
            "dom_verified": bool(e.get("dom_verified")),
            "review_required": e.get("evidence_state") != "filled_verified",
            "source": e.get("source"),
        }
        for e in field_entries
        if e.get("source_category") == "ollama_ai"
    ]

    what_completed: List[str] = []
    if verified_count:
        what_completed.append(f"Filled and DOM-verified {verified_count} field(s) using your saved profile/resume data.")
    if unverified_count:
        what_completed.append(f"Attempted filling {unverified_count} field(s) where browser DOM verification could not confirm the final value.")
    if doc_info["verified"]:
        what_completed.append(f"Uploaded and verified document: {doc_info['selected_filename']}.")
    if ai_answers:
        what_completed.append(f"Generated {len(ai_answers)} grounded answer(s) using local Ollama qwen2.5:3b.")

    what_could_not: List[str] = []
    if missing_count:
        what_could_not.append(f"{missing_count} required field(s) had no matching verified profile data.")
    if unsupported_count:
        what_could_not.append(f"{unsupported_count} control(s) require manual interaction (unsupported or sign-in protected).")
    if failed_count:
        what_could_not.append(f"{failed_count} field(s) failed to populate during browser execution.")
    if status in ("manual_review_required", "manual_intervention_required") and manual_review_reason:
        what_could_not.append(manual_review_reason)

    fields_needing_attention = [
        {
            "label": m.get("label"),
            "field_key": m.get("field_key"),
            "field_type": m.get("field_type"),
            "options": m.get("options") or [],
            "reason": m.get("reason"),
            "unsupported": bool(m.get("unsupported")),
            "sensitive": bool(m.get("sensitive")),
        }
        for m in (missing_fields or [])
    ]
    for e in field_entries:
        if e.get("evidence_state") in ("fill_failed", "unsupported_field", "filled_unverified"):
            if not any(x.get("label") == e.get("field") for x in fields_needing_attention):
                fields_needing_attention.append({
                    "label": e.get("field"),
                    "field_key": e.get("field_key"),
                    "reason": e.get("reason") or f"State: {e.get('evidence_state')}",
                    "unsupported": e.get("evidence_state") == "unsupported_field",
                    "sensitive": False,
                })

    next_steps: List[str] = []
    if status in ("manual_review_required", "manual_intervention_required"):
        next_steps.append("Inspect the filled fields and before/after screenshots under View Filling Evidence.")
        next_steps.append(f"Open the original {platform} application link (note: the automated browser session has closed, so you may need to re-enter values).")
        if fields_needing_attention:
            next_steps.append("Complete the fields listed under Fields Requiring Attention directly on the portal.")
        next_steps.append("Submit the form manually only if you agree with every answer, then click Mark Review Complete.")
    elif status == "awaiting_student_information":
        next_steps.append("Click Provide info to save the missing non-credential value once for reuse.")
        next_steps.append("ApplyFlow AI will resume the application automatically after saving.")
    elif status == "login_required":
        next_steps.append(f"Sign in directly on the {platform} website (ApplyFlow AI never collects or stores external passwords).")
    elif status == "ready_to_submit":
        next_steps.append("Enable Auto-submit supported forms and click Retry to submit automatically, or open the link to submit manually.")
    elif status == "submission_uncertain":
        next_steps.append("Open the original portal or check your email confirmation before retrying to avoid duplicate submissions.")

    return {
        "total_fields": len(field_entries),
        "filled_count": filled_count,
        "verified_count": verified_count,
        "unverified_count": unverified_count,
        "missing_count": missing_count,
        "unsupported_count": unsupported_count,
        "failed_count": failed_count,
        "not_attempted_count": not_attempted_count,
        "document_upload": doc_info,
        "ai_answers": ai_answers,
        "manual_review": {
            "reason": manual_review_reason,
            "what_completed": what_completed,
            "what_could_not_complete": what_could_not,
            "why_paused": manual_review_reason,
            "fields_requiring_attention": fields_needing_attention,
            "next_steps": next_steps,
        },
    }


class _SubprocessPWClient:
    def __init__(self, python_bin: str):
        self.python_bin = python_bin
        self.proc: Optional[subprocess.Popen[str]] = None

    def start(self) -> None:
        self.proc = subprocess.Popen(
            [self.python_bin, str(WORKER_SCRIPT)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
        )

    def send(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        if self.proc is None or self.proc.stdin is None or self.proc.stdout is None:
            raise RuntimeError("Playwright worker not started.")
        self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            err = ""
            try:
                if self.proc.stderr:
                    err = self.proc.stderr.read()[:300]
            except Exception:
                pass
            raise RuntimeError(f"Playwright worker exited unexpectedly: {err or 'no output'}")
        return json.loads(line)

    def close(self) -> None:
        proc = self.proc
        self.proc = None
        if proc is None:
            return
        try:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.write(json.dumps({"op": "close"}) + "\n")
                proc.stdin.flush()
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=4)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass


def run_application_in_browser(
    *,
    url: str,
    student_data: Dict[str, Any],
    resume_doc: Optional[Dict[str, Any]] = None,
    cover_letter_doc: Optional[Dict[str, Any]] = None,
    answer_generator: Optional[Callable[[str], Dict[str, Any]]] = None,
    choice_selector: Optional[Callable[[str, List[str]], Dict[str, Any]]] = None,
    checkbox_selector: Optional[Callable[[str, List[str]], Dict[str, Any]]] = None,
    auto_submit_enabled: bool = False,
    allow_loopback_for_test: bool = False,
    screenshot_dir: Optional[Path] = None,
    timeout_ms: int = 35000,
    persistent_profile_dir: Optional[str] = None,
    browser_executable: Optional[str] = None,
    on_status: Optional[Callable[..., None]] = None,
) -> Dict[str, Any]:
    """Execute one job application end-to-end with verified DOM evidence & screenshots."""
    field_log: List[Dict[str, Any]] = []
    missing_all: List[Dict[str, Any]] = []
    screenshots: List[Dict[str, Any]] = []
    steps_completed = 0

    def _step(st: str, *, push_log: bool = False) -> None:
        if on_status:
            try:
                if push_log:
                    on_status(st, list(field_log), steps_completed, list(screenshots))
                else:
                    on_status(st)
            except TypeError:
                try:
                    if push_log:
                        on_status(st, list(field_log), steps_completed)
                    else:
                        on_status(st)
                except Exception:
                    pass
            except Exception:
                pass
    screenshots: List[Dict[str, Any]] = []
    resolved_url = url
    adapter: BaseApplicationAdapter = select_adapter(url)
    extracted: Dict[str, Any] = {}

    def _capture(kind: str, label: str, page_url: str, client_obj: _SubprocessPWClient) -> None:
        if screenshot_dir is None:
            return
        shot_id = f"{kind}_{len(screenshots) + 1}"
        filename = f"{shot_id}.png"
        target_path = screenshot_dir / filename
        try:
            res = client_obj.send({"op": "screenshot", "path": str(target_path), "full_page": True})
            if res.get("ok"):
                screenshots.append({
                    "id": shot_id,
                    "kind": kind,
                    "label": label,
                    "filename": filename,
                    "stored_path": str(target_path),
                    "page_url": res.get("page_url") or page_url,
                    "captured_at": _now_iso(),
                    "size_bytes": int(res.get("size_bytes") or 0),
                    "error": None,
                })
            else:
                screenshots.append({
                    "id": shot_id,
                    "kind": kind,
                    "label": label,
                    "filename": None,
                    "stored_path": None,
                    "page_url": page_url,
                    "captured_at": _now_iso(),
                    "size_bytes": 0,
                    "error": str(res.get("error") or "capture_failed"),
                })
        except Exception as exc:
            screenshots.append({
                "id": shot_id,
                "kind": kind,
                "label": label,
                "filename": None,
                "stored_path": None,
                "page_url": page_url,
                "captured_at": _now_iso(),
                "size_bytes": 0,
                "error": str(exc)[:180],
            })

    def _finish(
        status: str,
        last_error: Optional[str] = None,
        conf_ref: Optional[str] = None,
        conf_ev: Optional[str] = None,
    ) -> Dict[str, Any]:
        manual_reason = last_error if status in (
            "manual_review_required",
            "manual_intervention_required",
            "awaiting_student_information",
            "login_required",
            "submission_uncertain",
        ) else None
        ev_summary = build_evidence_summary(
            field_log=field_log,
            missing_fields=missing_all,
            resume_doc=resume_doc,
            status=status,
            manual_review_reason=manual_reason,
            platform=adapter.platform_label,
        )
        return {
            "status": status,
            "resolved_url": resolved_url,
            "platform": adapter.platform_label,
            "adapter_name": adapter.name,
            "last_error": last_error,
            "manual_review_reason": manual_reason,
            "review_status": (
                "pending_review"
                if status in ("manual_review_required", "manual_intervention_required", "submission_uncertain")
                else None
            ),
            "extracted_details": extracted,
            "missing_fields": missing_all,
            "field_execution_log": field_log,
            "evidence_summary": ev_summary,
            "screenshots": screenshots,
            "steps_completed": steps_completed,
            "confirmation_reference": conf_ref,
            "confirmation_evidence": conf_ev,
        }

    _step("validating")
    try:
        _validate_target_url(url, allow_loopback_for_test)
    except SSRFError as exc:
        return _finish("failed", exc.message)

    client = _SubprocessPWClient(_resolve_playwright_python())
    try:
        _step("opening")
        client.start()
        opened = client.send({
            "op": "open",
            "url": url,
            "allow_loopback": allow_loopback_for_test,
            "timeout_ms": timeout_ms,
            "user_data_dir": persistent_profile_dir,
            "executable_path": browser_executable,
        })
        if not opened.get("ok"):
            return _finish("failed", f"Could not open application page: {opened.get('error')}")

        resolved_url = str(opened.get("url") or url)
        http_status = int(opened.get("status_code") or 0)
        if http_status >= 400:
            extracted["http_status"] = http_status
            return _finish("failed", f"Target site returned HTTP {http_status}.")

        if persistent_profile_dir:
            student_data["_has_browser_session"] = (True, "session:persistent")

        _step("extracting")
        snap = client.send({"op": "inspect"})
        if not snap.get("ok"):
            raise RuntimeError(snap.get("error") or "Page inspection failed")
        data = snap["data"]
        resolved_url = str(data.get("url") or resolved_url)
        adapter = select_adapter(resolved_url, data.get("body_text", ""), data.get("html_lower", ""))

        if not data.get("fields") and data.get("apply_link"):
            apply_url = str(data["apply_link"])
            try:
                _validate_target_url(apply_url, allow_loopback_for_test)
                nav = client.send({"op": "goto", "url": apply_url, "timeout_ms": timeout_ms})
                if nav.get("ok") and int(nav.get("status_code") or 0) < 400:
                    snap2 = client.send({"op": "inspect"})
                    if snap2.get("ok"):
                        data = snap2["data"]
                        resolved_url = str(data.get("url") or apply_url)
                        adapter = select_adapter(resolved_url, data.get("body_text", ""), data.get("html_lower", ""))
                        field_log.append({
                            "record_type": "navigation",
                            "step": 0,
                            "field": "apply_link_redirect",
                            "source": "adapter:discovery",
                            "action": "followed",
                            "value": resolved_url,
                            "status": "ok",
                            "timestamp": _now_iso(),
                        })
            except SSRFError:
                pass

        extracted = {
            "page_title": (data.get("title") or "")[:200],
            "heading": (data.get("h1") or "")[:200],
            "company": (data.get("company") or "")[:160],
            "location": (data.get("location") or "")[:160],
            "http_status": http_status,
            "platform": adapter.platform_label,
        }
        # Populate applying_position from the live form heading when not already set (fixes stale "Sign in" or blank titles!)
        live_heading = (extracted["heading"] or extracted["page_title"] or "").strip()
        if live_heading and live_heading.lower() not in ("sign in", "log in", "google forms", "google accounts", "job application form", "application form"):
            if "applying_position" not in student_data:
                student_data["applying_position"] = (live_heading[:160], "form:heading")
            if "_job_context_title" not in student_data:
                student_data["_job_context_title"] = (live_heading[:160], "form:heading")

        _capture("before_fill", "Before filling (Step 1)", resolved_url, client)
        _step("opening", push_log=True)

        for step_idx in range(1, MAX_FORM_STEPS + 1):
            fields = data.get("fields") or []
            gate = adapter.detect_gates(resolved_url, data.get("body_text", ""), data.get("html_lower", ""), fields)
            if gate:
                return _finish(gate["status"], gate["reason"])

            if not fields:
                conf = adapter.extract_confirmation(resolved_url, data.get("body_text", ""), url)
                if conf.get("confirmed"):
                    return _finish("submitted_verified", None, conf.get("reference"), conf.get("evidence"))
                if step_idx > 1:
                    import time as _time
                    for _ in range(3):
                        _time.sleep(1.2)
                        retry_snap = client.send({"op": "inspect"})
                        if retry_snap.get("ok"):
                            data = retry_snap["data"]
                            resolved_url = str(data.get("url") or resolved_url)
                            fields = data.get("fields") or []
                            if fields:
                                break
                            conf = adapter.extract_confirmation(resolved_url, data.get("body_text", ""), url)
                            if conf.get("confirmed"):
                                return _finish("submitted_verified", None, conf.get("reference"), conf.get("evidence"))
                if not fields:
                    return _finish(
                        "manual_review_required",
                        "No standard or ARIA application form controls were detected on this page.",
                    )

            _step("form_detected")
            _step("mapping_fields")
            mapped = map_form_fields(
                fields,
                student_data,
                resume_doc=resume_doc,
                cover_letter_doc=cover_letter_doc,
                answer_generator=answer_generator,
                choice_selector=choice_selector,
                checkbox_selector=checkbox_selector,
            )

            fill_actions: List[Dict[str, Any]] = []
            mapped_by_idx = {m["field"]["af_idx"]: m for m in mapped["mappings"]}
            missing_by_label = {str(mf.get("label") or "").strip().lower(): mf for mf in mapped["missing_fields"]}

            # Record EVERY detected field truthfully (filled, missing, unsupported, skipped, or not_attempted)
            for fld in fields:
                idx_key = fld["af_idx"]
                lbl = str(fld.get("label") or fld.get("name") or fld.get("id") or "Field").strip()
                ftype = str(fld.get("type") or "text")
                m = mapped_by_idx.get(idx_key)
                if m is not None:
                    action = m["action"]
                    if action in ("fill", "upload"):
                        fill_actions.append({
                            "af_idx": idx_key,
                            "tag": fld.get("tag"),
                            "type": ftype,
                            "control_kind": fld.get("control_kind") or "native",
                            "name": fld.get("name"),
                            "options": fld.get("options") or [],
                            "value": m["value"],
                            "display_name": m.get("display_value") or (Path(str(m["value"])).name if action == "upload" else None),
                            "label": lbl,
                            "source": m["source"],
                            "field_key": m.get("field_key"),
                            "action": action,
                        })
                    elif action == "unsupported":
                        field_log.append({
                            "record_type": "field",
                            "step": step_idx,
                            "field": lbl,
                            "field_type": ftype,
                            "field_key": m.get("field_key"),
                            "matched": False,
                            "source": m.get("source"),
                            "source_category": "unsupported",
                            "action": "unsupported",
                            "value": None,
                            "verified_value": None,
                            "dom_verified": False,
                            "skipped": True,
                            "evidence_state": "unsupported_field",
                            "status": "skipped",
                            "reason": m.get("reason"),
                            "timestamp": _now_iso(),
                        })
                    else:
                        # skip_sensitive / escalate
                        field_log.append({
                            "record_type": "field",
                            "step": step_idx,
                            "field": lbl,
                            "field_type": ftype,
                            "field_key": m.get("field_key"),
                            "matched": False,
                            "source": m.get("source"),
                            "source_category": "policy_blocked",
                            "action": action,
                            "value": None,
                            "verified_value": None,
                            "dom_verified": False,
                            "skipped": True,
                            "evidence_state": "unsupported_field" if action == "escalate" else "not_attempted",
                            "status": "skipped",
                            "reason": m.get("reason"),
                            "timestamp": _now_iso(),
                        })
                else:
                    mf = missing_by_label.get(lbl.lower())
                    if mf:
                        field_log.append({
                            "record_type": "field",
                            "step": step_idx,
                            "field": lbl,
                            "field_type": ftype,
                            "field_key": mf.get("field_key"),
                            "matched": False,
                            "source": "none",
                            "source_category": "none",
                            "action": "missing",
                            "value": None,
                            "verified_value": None,
                            "dom_verified": False,
                            "skipped": True,
                            "evidence_state": "missing_information",
                            "status": "missing",
                            "reason": mf.get("reason"),
                            "timestamp": _now_iso(),
                        })
                    else:
                        field_log.append({
                            "record_type": "field",
                            "step": step_idx,
                            "field": lbl,
                            "field_type": ftype,
                            "field_key": None,
                            "matched": False,
                            "source": "none",
                            "source_category": "none",
                            "action": "skip_optional",
                            "value": None,
                            "verified_value": None,
                            "dom_verified": False,
                            "skipped": True,
                            "evidence_state": "not_attempted",
                            "status": "skipped",
                            "reason": "Optional field with no matching verified profile data.",
                            "timestamp": _now_iso(),
                        })

            # Always execute fills for fields we DO have verified values for BEFORE pausing for missing/unsupported info
            # so students get maximum honest progress + real after-fill screenshot evidence!
            fill_failed_msg: Optional[str] = None
            if fill_actions:
                _step("filling")
                fill_resp = client.send({"op": "fill", "actions": fill_actions})
                if not fill_resp.get("ok"):
                    raise RuntimeError(fill_resp.get("error") or "Form filling failed")
                res_by_idx = {r["af_idx"]: r for r in (fill_resp.get("results") or [])}
                for act in fill_actions:
                    r = res_by_idx.get(act["af_idx"], {})
                    st = r.get("status", "error")
                    dom_ver = bool(r.get("dom_verified"))
                    if st == "filled":
                        ev_state = "filled_verified" if dom_ver else "filled_unverified"
                    elif act.get("control_kind") == "unsupported_drive_upload":
                        ev_state = "unsupported_field"
                        if not fill_failed_msg:
                            fill_failed_msg = f"DRIVE_FALLBACK:{r.get('error') or 'Google Drive upload requires manual attachment.'}"
                    else:
                        ev_state = "fill_failed"
                        if not fill_failed_msg:
                            fill_failed_msg = f"Failed filling '{act['label']}': {r.get('error')}"
                    val_disp = (
                        ""
                        if act["type"] == "password"
                        else ((act.get("display_name") or Path(str(act["value"])).name) if act["action"] == "upload" else str(act["value"])[:360])
                    )
                    field_log.append({
                        "record_type": "field",
                        "step": step_idx,
                        "field": act["label"],
                        "field_type": act["type"],
                        "field_key": act.get("field_key"),
                        "matched": True,
                        "source": act["source"],
                        "source_category": _source_label(act["source"]),
                        "action": act["action"],
                        "value": val_disp,
                        "verified_value": r.get("verified_value"),
                        "dom_verified": dom_ver,
                        "skipped": False,
                        "evidence_state": ev_state,
                        "status": st,
                        "reason": r.get("error") or (None if dom_ver else "Browser DOM value could not be confirmed after fill."),
                        "timestamp": _now_iso(),
                    })

            _capture("after_fill", f"After filling (Step {step_idx})", resolved_url, client)
            _step("filling", push_log=True)

            if fill_failed_msg:
                if fill_failed_msg.startswith("DRIVE_FALLBACK:"):
                    return _finish("manual_review_required", fill_failed_msg.replace("DRIVE_FALLBACK:", "", 1).strip())
                return _finish("failed", fill_failed_msg)

            if mapped["missing_fields"]:
                missing_all.extend(mapped["missing_fields"])
                has_unsupported = any(m.get("unsupported") for m in missing_all)
                has_sensitive = any(m.get("sensitive") for m in missing_all)
                if has_unsupported and not any(not m.get("unsupported") and not m.get("sensitive") for m in missing_all):
                    return _finish(
                        "manual_review_required",
                        f"{len(missing_all)} required field(s) use unsupported controls (e.g. Google Drive upload) requiring manual completion.",
                    )
                if has_sensitive and not any(not m.get("sensitive") for m in missing_all):
                    return _finish(
                        "awaiting_student_information",
                        f"{len(missing_all)} required legal/sensitive field(s) require direct student decision.",
                    )
                return _finish(
                    "awaiting_student_information",
                    f"{len(missing_all)} required field(s) need student input before continuing.",
                )

            steps_completed = step_idx
            _step("validating_form", push_log=True)

            next_btn = data.get("next_button")
            submit_btn = data.get("submit_button")

            if next_btn and not submit_btn and step_idx < MAX_FORM_STEPS:
                prev_labels = [str(f.get("label") or "") for f in fields]
                click_r = client.send({"op": "click_action", "marker": next_btn["marker"]})
                if not click_r.get("ok"):
                    raise RuntimeError(click_r.get("error") or "Failed advancing form step")
                field_log.append({
                    "record_type": "navigation",
                    "step": step_idx,
                    "field": next_btn.get("text") or "Next",
                    "source": "adapter:multi_step",
                    "action": "click_next",
                    "value": click_r.get("url"),
                    "status": "ok",
                    "timestamp": _now_iso(),
                })
                snap = client.send({"op": "inspect"})
                if not snap.get("ok"):
                    raise RuntimeError(snap.get("error") or "Inspect after Next failed")
                data = snap["data"]
                resolved_url = str(data.get("url") or resolved_url)
                new_labels = [str(f.get("label") or "") for f in (data.get("fields") or [])]
                val_errs = data.get("validation_errors") or []
                if new_labels == prev_labels and not click_r.get("advanced"):
                    err_detail = "; ".join(val_errs[:2]) if val_errs else "Page did not advance after clicking Next."
                    return _finish(
                        "manual_review_required",
                        f"Clicked Next on Step {step_idx}, but the form stayed on the same page: {err_detail}",
                    )
                continue

            if not submit_btn:
                return _finish(
                    "manual_review_required",
                    "Supported form fields were filled and verified, but no safe submit button could be identified on this page.",
                )

            # Auto-enable Google Forms "Send me a copy of my responses." toggle when available
            if submit_btn:
                copy_r = client.send({"op": "enable_copy_toggle"})
                if copy_r.get("ok") and copy_r.get("present"):
                    enabled_ok = bool(copy_r.get("enabled"))
                    field_log.append({
                        "record_type": "field",
                        "step": step_idx,
                        "field": "Send me a copy of my responses",
                        "field_type": "checkbox",
                        "field_key": "send_response_copy",
                        "matched": True,
                        "source": "automation:preference",
                        "source_category": "saved_profile",
                        "action": "fill",
                        "value": "ON" if enabled_ok else "OFF",
                        "verified_value": "ON" if enabled_ok else None,
                        "dom_verified": enabled_ok,
                        "skipped": False,
                        "evidence_state": "filled_verified" if enabled_ok else "filled_unverified",
                        "status": "filled",
                        "reason": None,
                        "timestamp": _now_iso(),
                    })

            if not auto_submit_enabled:
                return _finish("ready_to_submit", None)

            _step("submitting")
            prev_url = resolved_url
            sub_r = client.send({"op": "click_action", "marker": submit_btn["marker"]})
            if not sub_r.get("ok"):
                return _finish(
                    "submission_uncertain",
                    f"Submit click encountered an error: {sub_r.get('error')}",
                )

            field_log.append({
                "record_type": "navigation",
                "step": step_idx,
                "field": submit_btn.get("text") or "Submit",
                "source": "automation:authorized_submit",
                "action": "submit",
                "value": sub_r.get("url"),
                "status": "clicked",
                "timestamp": _now_iso(),
            })

            after_snap = client.send({"op": "inspect"})
            after_data = after_snap.get("data") if after_snap.get("ok") else {}
            after_url = str(after_data.get("url") or sub_r.get("url") or prev_url)
            conf = adapter.extract_confirmation(after_url, after_data.get("body_text", ""), prev_url)
            if not conf.get("confirmed"):
                import time as _time
                for _ in range(4):
                    _time.sleep(1.2)
                    retry_after = client.send({"op": "inspect"})
                    if retry_after.get("ok"):
                        after_data = retry_after.get("data") or {}
                        after_url = str(after_data.get("url") or after_url)
                        conf = adapter.extract_confirmation(after_url, after_data.get("body_text", ""), prev_url)
                        if conf.get("confirmed"):
                            break
            resolved_url = after_url
            _capture("after_submit", "After submitting", after_url, client)
            _step("submitting", push_log=True)

            if conf.get("confirmed"):
                return _finish("submitted_verified", None, conf.get("reference"), conf.get("evidence"))

            return _finish(
                "submission_uncertain",
                "Submit button was clicked, but no explicit portal confirmation message was detected.",
                None,
                conf.get("evidence"),
            )

        return _finish(
            "manual_review_required",
            f"Exceeded maximum multi-step form depth ({MAX_FORM_STEPS}). Complete the remaining sections manually.",
        )
    except Exception as exc:
        return _finish("failed", str(exc)[:300])
    finally:
        client.close()
