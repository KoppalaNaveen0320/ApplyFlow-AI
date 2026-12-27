"""Self-contained Playwright Chromium JSON-lines worker for isolated form execution.

Upgrades (Phase 5.8 Evidence & Google Forms ARIA support):
- Detects standard buttons AND ARIA <div role="button"> controls (Google Forms Next/Submit
  incl. jsname="OCpkoe" / "M2UYVd", strictly ignoring "Clear form" / "Learn more" / help)
- Discovers ARIA radio groups ([role="radio"]), checkboxes ([role="checkbox"]), and custom
  dropdowns ([role="listbox"]) inside Google Forms / modern ATS forms
- Ignores "Google Docs" / "Google Forms" as employer company name
- Verifies ACTUAL post-fill browser DOM state for every field (never trusts fill alone!)
- Supports bounded PNG screenshot capture (before_fill / after_fill / after_submit)
"""
from __future__ import annotations

import ipaddress
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List
from urllib.parse import urlparse

MAX_SCREENSHOT_BYTES = 5 * 1024 * 1024  # 5 MB safety cap


def _is_blocked_request(url: str, allow_loopback: bool) -> bool:
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    if scheme in ("data", "blob", "about"):
        return False
    if scheme not in ("http", "https"):
        return True
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return True
    if host in ("metadata.google.internal", "metadata", "instance-data") or host.endswith(".internal"):
        return True
    try:
        ip_obj = ipaddress.ip_address(host.split("%")[0])
        if ip_obj.is_link_local or ip_obj.is_multicast or ip_obj.is_reserved or ip_obj.is_unspecified:
            return True
        if ip_obj.is_loopback:
            return not allow_loopback
        if ip_obj.is_private:
            return True
    except ValueError:
        if host in ("localhost", "localhost.localdomain") or host.endswith(".localhost"):
            return not allow_loopback
    return False


INSPECT_JS = r"""
() => {
  const isVisible = (el) => {
    if (!el) return false;
    const style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden' || style.opacity === '0') return false;
    if (el.type === 'file') return true;
    const rect = el.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0;
  };

  const cleanLabel = (txt) => (txt || '').replace(/\s+/g, ' ').replace(/\s*\*+\s*$/, '').trim();

  const hasRequiredMark = (container, el) => {
    if (el && (el.required || el.getAttribute('aria-required') === 'true')) return true;
    if (!container) return false;
    if (container.querySelector('[aria-label*="Required" i], [aria-required="true"], .vnumgf')) return true;
    const h = container.querySelector('[role="heading"], legend, label');
    return Boolean(h && /\*\s*$/.test((h.innerText || '').trim()));
  };

  const genericSubLabels = new Set(['date', 'time', 'day', 'month', 'year', 'hour', 'minute', 'your answer', 'answer', 'text']);

  const getGroupHeading = (el) => {
    const group = el.closest('.field, .form-group, .question, [role="listitem"], fieldset');
    if (!group) return '';
    const heading = group.querySelector('[role="heading"], legend, .question-title, h3, h4');
    return heading ? (heading.innerText || '').trim() : '';
  };

  const getLabelText = (el) => {
    const groupHeading = getGroupHeading(el);
    if (el.id) {
      const lbl = document.querySelector(`label[for="${CSS.escape(el.id)}"]`);
      if (lbl && lbl.innerText.trim()) {
        const lt = lbl.innerText.trim();
        return (genericSubLabels.has(cleanLabel(lt).toLowerCase()) && groupHeading) ? groupHeading : lt;
      }
    }
    const wrapLbl = el.closest('label');
    if (wrapLbl && wrapLbl.innerText.trim()) {
      const wt = wrapLbl.innerText.trim();
      return (genericSubLabels.has(cleanLabel(wt).toLowerCase()) && groupHeading) ? groupHeading : wt;
    }
    const aria = el.getAttribute('aria-label');
    if (aria && aria.trim()) {
      return (genericSubLabels.has(cleanLabel(aria).toLowerCase()) && groupHeading) ? groupHeading : aria.trim();
    }
    const ariaBy = el.getAttribute('aria-labelledby');
    if (ariaBy) {
      const parts = ariaBy.split(/\s+/).map((id) => document.getElementById(id)?.innerText || '').filter(Boolean);
      if (parts.length) {
        const joined = parts.join(' ').trim();
        return (genericSubLabels.has(cleanLabel(joined).toLowerCase()) && groupHeading) ? groupHeading : joined;
      }
    }
    if (groupHeading) return groupHeading;
    const group = el.closest('.field, .form-group, .question, [role="listitem"], fieldset');
    if (group) {
      const lbl2 = group.querySelector('label');
      if (lbl2 && lbl2.innerText.trim()) return lbl2.innerText.trim();
    }
    return '';
  };

  // Clear markers from any previous step so hidden Step 1 inputs never collide with Step 2!
  document.querySelectorAll('[data-af-idx]').forEach((e) => e.removeAttribute('data-af-idx'));
  document.querySelectorAll('[data-af-opt]').forEach((e) => e.removeAttribute('data-af-opt'));
  document.querySelectorAll('[data-af-action]').forEach((e) => e.removeAttribute('data-af-action'));

  const fields = [];
  let idx = 0;
  const seenRadioGroups = new Set();
  const seenContainers = new Set();

  // 1. Standard HTML controls (<input>, <textarea>, <select>)
  const nodes = Array.from(document.querySelectorAll('input, textarea, select'));
  for (const el of nodes) {
    const tag = el.tagName.toLowerCase();
    const type = (el.getAttribute('type') || (tag === 'textarea' ? 'textarea' : tag === 'select' ? 'select' : 'text')).toLowerCase();
    if (['hidden', 'submit', 'button', 'reset', 'image'].includes(type)) continue;
    if (!isVisible(el)) continue;

    const lblTextPre = cleanLabel(getLabelText(el));
    const isOtherPre = /^other(\s+response|\s+option)?$/i.test(lblTextPre) || /^other(\s+response|\s+option)?$/i.test((el.getAttribute('aria-label') || '').trim());
    const listItem = el.closest('[role="listitem"], .field, .form-group, fieldset');
    // Do NOT mark the parent listitem as "seen" for an "Other:" companion text input,
    // otherwise Pass 2 skips the ARIA radio/checkbox group inside the same question!
    if (listItem && !isOtherPre) seenContainers.add(listItem);

    if (type === 'radio' && el.name) {
      if (seenRadioGroups.has(el.name)) continue;
      seenRadioGroups.add(el.name);
      const groupEls = Array.from(document.querySelectorAll(`input[type="radio"][name="${CSS.escape(el.name)}"]`));
      const options = groupEls.map((r) => ({ value: r.value, label: cleanLabel(getLabelText(r) || r.value) }));
      const marker = `af-r-${idx++}`;
      el.setAttribute('data-af-idx', marker);
      const groupLabel = listItem ? (listItem.querySelector('legend, .question-title, [role="heading"]')?.innerText || '').trim() : '';
      fields.push({
        af_idx: marker,
        tag: 'input',
        type: 'radio',
        control_kind: 'native',
        name: el.name,
        id: el.id || '',
        label: cleanLabel(groupLabel || getLabelText(el)),
        aria_label: el.getAttribute('aria-label') || '',
        description: el.getAttribute('aria-description') || '',
        required: groupEls.some((r) => hasRequiredMark(listItem, r)),
        options,
      });
      continue;
    }

    const marker = `af-${idx++}`;
    el.setAttribute('data-af-idx', marker);
    const descEl = el.getAttribute('aria-describedby') ? document.getElementById(el.getAttribute('aria-describedby').split(/\s+/)[0]) : null;
    const lblText = cleanLabel(getLabelText(el));
    const isOtherInput = /^other(\s+response|\s+option)?$/i.test(lblText) || /^other(\s+response|\s+option)?$/i.test((el.getAttribute('aria-label') || '').trim());
    const options = tag === 'select'
      ? Array.from(el.options).map((o) => ({ value: o.value, label: (o.text || '').trim() }))
      : [];
    fields.push({
      af_idx: marker,
      tag,
      type,
      control_kind: 'native',
      name: el.getAttribute('name') || '',
      id: el.getAttribute('id') || '',
      label: lblText,
      aria_label: el.getAttribute('aria-label') || '',
      description: descEl ? (descEl.innerText || '').trim() : '',
      required: isOtherInput ? false : hasRequiredMark(listItem, el),
      options,
    });
  }

  // 2. ARIA Google Forms / modern ATS controls inside [role="listitem"] or standalone groups
  const ariaContainers = Array.from(document.querySelectorAll('[role="listitem"]'));
  for (const li of ariaContainers) {
    if (seenContainers.has(li)) continue;
    const headingEl = li.querySelector('[role="heading"], legend');
    const qLabel = cleanLabel(headingEl ? headingEl.innerText : '');
    if (!qLabel) continue;
    const req = hasRequiredMark(li, null);

    const radios = Array.from(li.querySelectorAll('[role="radio"]')).filter(isVisible);
    if (radios.length) {
      const marker = `af-ar-${idx++}`;
      li.setAttribute('data-af-idx', marker);
      const options = radios.map((r, rIdx) => {
        const val = (r.getAttribute('data-value') || r.getAttribute('aria-label') || r.innerText || '').trim();
        r.setAttribute('data-af-opt', `${marker}-${rIdx}`);
        return { value: val, label: val, opt_marker: `${marker}-${rIdx}` };
      });
      fields.push({
        af_idx: marker,
        tag: 'div',
        type: 'radio',
        control_kind: 'aria_radio',
        name: qLabel.toLowerCase().replace(/[^a-z0-9]+/g, '_').slice(0, 48),
        id: '',
        label: qLabel,
        aria_label: '',
        description: '',
        required: req,
        options,
      });
      continue;
    }

    const checkboxes = Array.from(li.querySelectorAll('[role="checkbox"]')).filter(isVisible);
    if (checkboxes.length) {
      const marker = `af-ac-${idx++}`;
      li.setAttribute('data-af-idx', marker);
      const options = checkboxes.map((c, cIdx) => {
        const val = (c.getAttribute('data-answer-value') || c.getAttribute('aria-label') || c.innerText || '').trim();
        c.setAttribute('data-af-opt', `${marker}-${cIdx}`);
        return { value: val, label: val, opt_marker: `${marker}-${cIdx}` };
      });
      fields.push({
        af_idx: marker,
        tag: 'div',
        type: 'checkbox',
        control_kind: 'aria_checkbox',
        name: qLabel.toLowerCase().replace(/[^a-z0-9]+/g, '_').slice(0, 48),
        id: '',
        label: qLabel,
        aria_label: '',
        description: '',
        required: req,
        options,
      });
      continue;
    }

    const listbox = li.querySelector('[role="listbox"]');
    if (listbox && isVisible(listbox)) {
      const marker = `af-al-${idx++}`;
      listbox.setAttribute('data-af-idx', marker);
      const opts = Array.from(listbox.querySelectorAll('[role="option"]'))
        .map((o) => ({ value: (o.getAttribute('data-value') || o.innerText || '').trim(), label: (o.innerText || '').trim() }))
        .filter((o) => o.value && !/^choose$/i.test(o.label));
      fields.push({
        af_idx: marker,
        tag: 'div',
        type: 'select',
        control_kind: 'aria_listbox',
        name: qLabel.toLowerCase().replace(/[^a-z0-9]+/g, '_').slice(0, 48),
        id: '',
        label: qLabel,
        aria_label: listbox.getAttribute('aria-label') || '',
        description: '',
        required: req,
        options: opts,
      });
      continue;
    }

    // File upload control: prefer a real <input type="file"> (even hidden) so onboarding resume auto-uploads!
    const realFileInp = li.querySelector('input[type="file"]');
    if (realFileInp) {
      const marker = `af-f-${idx++}`;
      realFileInp.setAttribute('data-af-idx', marker);
      seenContainers.add(li);
      fields.push({
        af_idx: marker,
        tag: 'input',
        type: 'file',
        control_kind: 'native',
        name: realFileInp.getAttribute('name') || 'file_upload',
        id: realFileInp.getAttribute('id') || '',
        label: qLabel,
        aria_label: realFileInp.getAttribute('aria-label') || '',
        description: '',
        required: req,
        options: [],
      });
      continue;
    }

    // Google Forms Drive-backed "Add file" control (check if a file chip is already attached first!)
    const fileChip = Array.from(li.querySelectorAll('[aria-label], [title], a, span, div')).find((el) => {
      if (!isVisible(el)) return false;
      const meta = `${el.getAttribute('aria-label') || ''} ${el.getAttribute('title') || ''} ${(el.innerText || '').trim()}`;
      return /\.(pdf|docx?|txt)\b/i.test(meta) && meta.length < 180;
    });
    const addFileBtn = Array.from(li.querySelectorAll('[role="button"], button')).find(
      (b) => isVisible(b) && /add file|upload file/i.test((b.innerText || b.getAttribute('aria-label') || '').trim())
    );
    if (addFileBtn || fileChip) {
      const targetEl = addFileBtn || fileChip;
      const marker = `af-uf-${idx++}`;
      targetEl.setAttribute('data-af-idx', marker);
      fields.push({
        af_idx: marker,
        tag: 'div',
        type: 'file',
        control_kind: 'unsupported_drive_upload',
        name: 'file_upload',
        id: '',
        label: qLabel,
        aria_label: fileChip ? (fileChip.getAttribute('aria-label') || fileChip.getAttribute('title') || fileChip.innerText || '').trim().slice(0, 120) : '',
        description: 'Google Forms file upload (Drive Picker when signed in).',
        required: req,
        options: [],
      });
    }
  }

  // 2b. Standalone Google Forms header "Record <email> as the email to be included with my response" checkbox
  const recordEmailRe = /(record\s+.+?\s+as\s+the\s+email\s+to\s+be\s+included\s+with\s+my\s+response|record\s+my\s+email\s+address|include\s+my\s+email\s+with\s+(?:my|this)\s+response)/i;
  for (const cb of Array.from(document.querySelectorAll('[role="checkbox"]'))) {
    if (!isVisible(cb) || cb.hasAttribute('data-af-opt')) continue;
    const parentText = (cb.closest('label, div')?.innerText || '').replace(/\s+/g, ' ').trim();
    const cbLabel = cleanLabel(cb.getAttribute('aria-label') || cb.getAttribute('data-answer-value') || cb.innerText || parentText);
    const fullText = `${cbLabel} ${parentText}`.trim();
    if (recordEmailRe.test(fullText)) {
      const marker = `af-rec-${idx++}`;
      cb.setAttribute('data-af-idx', marker);
      cb.setAttribute('data-af-opt', `${marker}-0`);
      const optLabel = cbLabel || parentText || 'Record email with response';
      fields.push({
        af_idx: marker,
        tag: 'div',
        type: 'checkbox',
        control_kind: 'aria_checkbox',
        field_key_hint: 'record_email_checkbox',
        name: 'record_email_checkbox',
        id: '',
        label: 'Email',
        aria_label: optLabel,
        description: optLabel,
        required: true,
        options: [{ value: optLabel, label: optLabel, opt_marker: `${marker}-0` }],
      });
    }
  }

  // 3. Robust button discovery (native + ARIA <div role="button">, safe exclusions!)
  const btns = Array.from(document.querySelectorAll('button, input[type="submit"], [role="button"]')).filter(isVisible);
  let nextBtn = null;
  let submitBtn = null;
  const ignoreRe = /(clear form|learn more|report abuse|privacy|terms|help and feedback|sign in|log in|cancel|back|previous|search)/i;
  for (const b of btns) {
    const txt = ((b.innerText || b.value || b.getAttribute('aria-label') || '')).replace(/\s+/g, ' ').trim();
    const low = txt.toLowerCase();
    const bType = (b.getAttribute('type') || '').toLowerCase();
    const jsname = b.getAttribute('jsname') || '';
    if (!txt && bType !== 'submit') continue;
    if (ignoreRe.test(low)) continue;

    if (!nextBtn && (jsname === 'OCpkoe' || /^(next|continue|proceed|save & continue|next step)\b/.test(low))) {
      const m = `af-next-${idx++}`;
      b.setAttribute('data-af-action', m);
      nextBtn = { marker: m, text: txt || 'Next', role: b.getAttribute('role') || b.tagName.toLowerCase(), jsname };
      continue;
    }
    if (!submitBtn && (jsname === 'M2UYVd' || bType === 'submit' || /^(submit|submit application|send application|apply now|finish & submit|send)$/.test(low) || /submit application|send application/.test(low))) {
      const m = `af-sub-${idx++}`;
      b.setAttribute('data-af-action', m);
      submitBtn = { marker: m, text: txt || 'Submit', role: b.getAttribute('role') || b.tagName.toLowerCase(), jsname };
    }
  }

  let applyLink = null;
  const links = Array.from(document.querySelectorAll('a[href]')).filter(isVisible);
  for (const a of links) {
    const txt = (a.innerText || a.getAttribute('aria-label') || '').trim().toLowerCase();
    if (/(^apply$|apply now|apply for this|start application|continue to application)/.test(txt)) {
      applyLink = a.href;
      break;
    }
  }

  const h1 = document.querySelector('h1, [role="heading"]');
  const metaCompany = document.querySelector('.company-name, .posting-categories .company, meta[property="og:site_name"]');
  const h1Company = document.querySelector('h1[data-company]')?.getAttribute('data-company') || '';
  let companyText = (metaCompany ? (metaCompany.content || metaCompany.innerText || '') : h1Company).trim();
  if (/^(google docs|google forms|google)$/i.test(companyText)) {
    companyText = '';
  }
  const metaLoc = document.querySelector('[data-location], .job-location, .location');
  const locationText = metaLoc ? (metaLoc.innerText || '').trim() : '';

  const validationErrors = Array.from(document.querySelectorAll('[role="alert"], .RHiNfe, .SL4Sz'))
    .filter(isVisible)
    .map((el) => (el.innerText || '').replace(/\s+/g, ' ').trim())
    .filter((t) => t && /required|invalid|must be|please enter|please select/i.test(t))
    .slice(0, 6);

  return {
    url: window.location.href,
    title: document.title || '',
    h1: h1 ? (h1.innerText || '').trim() : '',
    company: companyText,
    location: locationText,
    body_text: (document.body ? document.body.innerText : '').slice(0, 8000),
    html_lower: (document.documentElement ? document.documentElement.outerHTML : '').slice(0, 12000).toLowerCase(),
    fields,
    next_button: nextBtn,
    submit_button: submitBtn,
    apply_link: applyLink,
    validation_errors: validationErrors,
  };
}
"""


def _emit(obj: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def _resolve_chrome_executable() -> str | None:
    override = (os.environ.get("AUTOMATION_CHROME_EXECUTABLE") or "").strip()
    if override and Path(override).is_file():
        return override
    for candidate in (
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome",
        "/usr/bin/chromium",
        "/usr/bin/chromium-browser",
    ):
        if Path(candidate).is_file():
            return candidate
    return None


def _norm_cmp(val: Any) -> str:
    s = str(val or "").replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    return " ".join(s.strip().lower().split())


def _normalize_iso_date(val: Any) -> str:
    from datetime import date as _date, datetime as _dt, timedelta as _td
    import re as _re
    s = str(val or "").strip()
    low = s.lower()
    if _re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        return s
    if any(tok in low for tok in ("immediate", "asap", "right away", "available now")) or low in ("now", "today"):
        return _date.today().isoformat()
    m_rel = _re.search(r"\b(\d{1,3})\s*(day|days|week|weeks|month|months)\b", low)
    if m_rel:
        n = int(m_rel.group(1))
        unit = m_rel.group(2)
        days = n if unit.startswith("day") else (n * 7 if unit.startswith("week") else n * 30)
        return (_date.today() + _td(days=days)).isoformat()
    # Common textual formats e.g. "January 15, 2027", "15 Jan 2027"
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y"):
        try:
            return _dt.strptime(_re.sub(r"(\d)(st|nd|rd|th)\b", r"\1", s, flags=_re.I), fmt).date().isoformat()
        except Exception:
            pass
    m = _re.match(r"^(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})$", s)
    if m:
        d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    m2 = _re.match(r"^(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})$", s)
    if m2:
        y, mo, d = int(m2.group(1)), int(m2.group(2)), int(m2.group(3))
        if 1 <= mo <= 12 and 1 <= d <= 31:
            return f"{y:04d}-{mo:02d}-{d:02d}"
    return s


def _match_option_item(opts: List[Dict[str, Any]], val: Any):
    import re as _re
    want = _norm_cmp(val)
    if not want:
        return None
    # 1. Exact value or label match
    for o in opts:
        if want == _norm_cmp(o.get("value")) or want == _norm_cmp(o.get("label")):
            return o
    # 2. Word-boundary match (prevents 'no' matching 'not sure' or 'none')
    pat = _re.compile(r"\b" + _re.escape(want) + r"\b")
    for o in opts:
        if pat.search(_norm_cmp(o.get("value"))) or pat.search(_norm_cmp(o.get("label"))):
            return o
    return None


def main() -> int:
    from playwright.sync_api import sync_playwright

    pw = browser = context = page = None
    allow_loopback = False

    def _cleanup() -> None:
        nonlocal page, context, browser, pw
        for obj, fn in ((page, "close"), (context, "close"), (browser, "close"), (pw, "stop")):
            try:
                if obj is not None:
                    getattr(obj, fn)()
            except Exception:
                pass
        page = context = browser = pw = None

    try:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                cmd = json.loads(line)
            except Exception as exc:
                _emit({"ok": False, "error": f"invalid_json:{exc}"})
                continue

            op = cmd.get("op")
            try:
                if op == "open":
                    allow_loopback = bool(cmd.get("allow_loopback"))
                    timeout_ms = int(cmd.get("timeout_ms") or 20000)
                    user_data_dir = (cmd.get("user_data_dir") or "").strip() or None
                    exec_path = (cmd.get("executable_path") or "").strip() or _resolve_chrome_executable()
                    pw = sync_playwright().start()
                    if user_data_dir and Path(user_data_dir).is_dir():
                        context = pw.chromium.launch_persistent_context(
                            user_data_dir=user_data_dir,
                            executable_path=exec_path,
                            headless=True,
                            viewport={"width": 1280, "height": 900},
                            ignore_default_args=["--enable-automation"],
                        )
                        page = context.pages[0] if context.pages else context.new_page()
                    else:
                        browser = pw.chromium.launch(headless=True, executable_path=exec_path)
                        context = browser.new_context(viewport={"width": 1280, "height": 900})
                        page = context.new_page()
                    page.set_default_timeout(timeout_ms)

                    def _route_guard(route):
                        if _is_blocked_request(route.request.url, allow_loopback):
                            route.abort("blockedbyclient")
                        else:
                            route.continue_()

                    page.route("**/*", _route_guard)
                    resp = page.goto(cmd["url"], wait_until="domcontentloaded", timeout=timeout_ms)
                    try:
                        page.wait_for_load_state("networkidle", timeout=4000)
                    except Exception:
                        pass
                    _emit({"ok": True, "url": page.url, "status_code": resp.status if resp else 0})

                elif op == "goto":
                    timeout_ms = int(cmd.get("timeout_ms") or 20000)
                    resp = page.goto(cmd["url"], wait_until="domcontentloaded", timeout=timeout_ms)
                    try:
                        page.wait_for_load_state("networkidle", timeout=3500)
                    except Exception:
                        pass
                    _emit({"ok": True, "url": page.url, "status_code": resp.status if resp else 0})

                elif op == "inspect":
                    data = page.evaluate(INSPECT_JS)
                    _emit({"ok": True, "data": data})

                elif op == "screenshot":
                    out_path = Path(str(cmd.get("path") or ""))
                    out_path.parent.mkdir(parents=True, exist_ok=True)
                    full_page = bool(cmd.get("full_page", True))
                    page.screenshot(path=str(out_path), full_page=full_page, type="png")
                    sz = out_path.stat().st_size if out_path.is_file() else 0
                    if sz > MAX_SCREENSHOT_BYTES:
                        # Retry viewport-only if full-page PNG exceeded safety cap
                        page.screenshot(path=str(out_path), full_page=False, type="png")
                        sz = out_path.stat().st_size if out_path.is_file() else 0
                    if sz <= 0 or sz > MAX_SCREENSHOT_BYTES:
                        try:
                            out_path.unlink(missing_ok=True)
                        except Exception:
                            pass
                        _emit({"ok": False, "error": f"screenshot_size_invalid:{sz}"})
                    else:
                        _emit({"ok": True, "size_bytes": sz, "page_url": page.url})

                elif op == "fill":
                    actions = cmd.get("actions") or []
                    results: List[Dict[str, Any]] = []
                    for act in actions:
                        marker = act["af_idx"]
                        ftype = (act.get("type") or "text").lower()
                        tag = (act.get("tag") or "input").lower()
                        kind = (act.get("control_kind") or "native").lower()
                        val = act.get("value")
                        opts = act.get("options") or []
                        loc = page.locator(f'[data-af-idx="{marker}"]').first
                        try:
                            if kind == "aria_radio":
                                hit = _match_option_item(opts, val)
                                if not hit or not hit.get("opt_marker"):
                                    raise ValueError(f"ARIA radio option '{val}' not matched")
                                opt_loc = page.locator(f'[data-af-opt="{hit["opt_marker"]}"]').first
                                opt_loc.scroll_into_view_if_needed()
                                opt_loc.click()
                                page.wait_for_timeout(150)
                                checked = opt_loc.get_attribute("aria-checked") == "true"
                                results.append({
                                    "af_idx": marker,
                                    "status": "filled",
                                    "dom_verified": checked,
                                    "verified_value": hit.get("label") if checked else None,
                                })
                            elif kind == "aria_checkbox":
                                import re as _re
                                want_list = [_norm_cmp(p) for p in str(val or "").split(",") if p.strip()]
                                checked_labels: List[str] = []
                                for o in opts:
                                    ol = _norm_cmp(o.get("label"))
                                    if not o.get("opt_marker"):
                                        continue
                                    is_match = any(
                                        w == ol or bool(_re.search(r"(?<![a-z0-9])" + _re.escape(w) + r"(?![a-z0-9])", ol))
                                        for w in want_list
                                    )
                                    if is_match:
                                        c_loc = page.locator(f'[data-af-opt="{o["opt_marker"]}"]').first
                                        c_loc.scroll_into_view_if_needed()
                                        if c_loc.get_attribute("aria-checked") != "true":
                                            c_loc.click()
                                            page.wait_for_timeout(120)
                                        if c_loc.get_attribute("aria-checked") == "true":
                                            checked_labels.append(str(o.get("label")))
                                if not checked_labels:
                                    raise ValueError(f"ARIA checkbox option '{val}' not matched")
                                results.append({
                                    "af_idx": marker,
                                    "status": "filled",
                                    "dom_verified": True,
                                    "verified_value": ", ".join(checked_labels),
                                })
                            elif kind == "aria_listbox":
                                loc.click()
                                page.wait_for_timeout(200)
                                want = _norm_cmp(val)
                                opt_els = page.locator('[role="option"]').all()
                                picked_text = None
                                for oe in opt_els:
                                    ot = _norm_cmp(oe.inner_text())
                                    if ot and ot != "choose" and (want == ot or want in ot):
                                        picked_text = oe.inner_text().strip()
                                        oe.click()
                                        page.wait_for_timeout(150)
                                        break
                                if not picked_text:
                                    page.keyboard.press("Escape")
                                    raise ValueError(f"Listbox option '{val}' not matched")
                                cur_txt = _norm_cmp(loc.inner_text())
                                verified = _norm_cmp(picked_text) in cur_txt
                                results.append({
                                    "af_idx": marker,
                                    "status": "filled",
                                    "dom_verified": verified,
                                    "verified_value": picked_text if verified else None,
                                })
                            elif kind == "unsupported_drive_upload":
                                import shutil as _shutil, tempfile as _tempfile, re as _re
                                orig_path = Path(str(val))
                                raw_disp = str(act.get("display_name") or orig_path.name).strip()
                                clean_disp = _re.sub(r'[<>:"/\\|?*]+', "_", raw_disp) or orig_path.name
                                if not clean_disp.lower().endswith(orig_path.suffix.lower()):
                                    clean_disp = f"{Path(clean_disp).stem}{orig_path.suffix}"
                                expected_name = clean_disp
                                expected_stem = Path(clean_disp).stem
                                # Copy to temp dir with clean human filename so employers see "Resume-Koppala Naveen.pdf" (not UUID hash!)
                                tmp_dir = Path(_tempfile.mkdtemp(prefix="af_resume_"))
                                upload_path = tmp_dir / clean_disp
                                _shutil.copy2(str(orig_path), str(upload_path))
                                last_err = None
                                def _card_has_file() -> bool:
                                    # Check loc itself + ancestor-or-self listitem (innerText + title + aria-label)
                                    try:
                                        blob = loc.evaluate(
                                            """(node) => {
                                                const el = node.closest('[role="listitem"]') || node;
                                                const parts = [el.innerText || '', node.innerText || ''];
                                                el.querySelectorAll('[aria-label],[title]').forEach(n => {
                                                    if (n.getAttribute('aria-label')) parts.push(n.getAttribute('aria-label'));
                                                    if (n.getAttribute('title')) parts.push(n.getAttribute('title'));
                                                });
                                                return parts.join(' ');
                                            }"""
                                        ) or ""
                                    except Exception:
                                        blob = ""
                                    low_b = blob.lower()
                                    if expected_name.lower() in low_b or expected_stem.lower() in low_b:
                                        return True
                                    if len(expected_stem) >= 8 and expected_stem[:10].lower() in low_b and (".pdf" in low_b or "pdf" in low_b or ".doc" in low_b):
                                        return True
                                    return False

                                try:
                                    # If Google Forms draft ALREADY shows the file chip attached, verify & skip re-opening picker!
                                    if _card_has_file():
                                        results.append({
                                            "af_idx": marker,
                                            "status": "filled",
                                            "dom_verified": True,
                                            "verified_value": expected_name,
                                        })
                                        continue

                                    loc.scroll_into_view_if_needed()
                                    loc.click(force=False)

                                    def _find_picker_frame():
                                        for fr in page.frames:
                                            furl = (fr.url or "").lower()
                                            if fr != page.main_frame and ("/picker" in furl or "picker?" in furl):
                                                return fr
                                        return None

                                    target_frame = None
                                    for attempt_i in range(28):
                                        page.wait_for_timeout(500)
                                        target_frame = _find_picker_frame()
                                        if target_frame is not None:
                                            break
                                        # Retry clicking visible Add File button once after 3s in case first click hit before listener bound
                                        if attempt_i == 5:
                                            try:
                                                af_btn = page.locator('[role="button"]:has-text("Add File"), [role="button"]:has-text("Add file")').first
                                                if af_btn.count() > 0 and af_btn.is_visible():
                                                    af_btn.click()
                                            except Exception:
                                                pass

                                    uploaded_via = None
                                    frames_to_try = ([target_frame] if target_frame is not None else []) + [fr for fr in page.frames if fr != target_frame]
                                    # Wait up to 10s for Google's Drive Picker iframe UI to finish rendering Upload/Browse
                                    for _wait_i in range(20):
                                        if uploaded_via:
                                            break
                                        for fr in frames_to_try:
                                            if uploaded_via:
                                                break
                                            # 1. Click Upload tab if needed
                                            try:
                                                up_tab = fr.locator('[role="tab"]:has-text("Upload"), button:has-text("Upload")').first
                                                if up_tab.count() > 0 and up_tab.is_visible():
                                                    up_tab.click()
                                                    page.wait_for_timeout(400)
                                            except Exception:
                                                pass
                                            # 2. Preferred: click Browse via expect_file_chooser
                                            try:
                                                bbtn = fr.locator('button:has-text("Browse"), [role="button"]:has-text("Browse")').first
                                                if bbtn.count() > 0 and bbtn.is_visible():
                                                    with page.expect_file_chooser(timeout=10000) as fc_info:
                                                        bbtn.click()
                                                    fc_info.value.set_files(str(upload_path))
                                                    uploaded_via = "file_chooser:Browse"
                                                    break
                                            except Exception as exc_fc:
                                                last_err = f"file_chooser:{str(exc_fc)[:120]}"
                                            # 3. Fallback: direct <input type="file"> inside picker frame
                                            try:
                                                finp = fr.locator('input[type="file"]').first
                                                if finp.count() > 0:
                                                    finp.set_input_files(str(upload_path))
                                                    uploaded_via = "input_file"
                                                    break
                                            except Exception as exc_in:
                                                last_err = f"input_file:{str(exc_in)[:120]}"
                                        if not uploaded_via:
                                            page.wait_for_timeout(500)

                                    if not uploaded_via:
                                        seen_urls = [fr.url[:80] for fr in page.frames]
                                        try:
                                            page.keyboard.press("Escape")
                                        except Exception:
                                            pass
                                        raise ValueError(f"Google Drive upload picker did not expose an Upload/Browse control ({last_err or 'frames=' + str(seen_urls)}).")

                                    # Wait up to 25s for upload to finish and file chip to appear inside the form DOM
                                    attached = False
                                    for _ in range(50):
                                        page.wait_for_timeout(500)
                                        if _card_has_file():
                                            attached = True
                                            break
                                        try:
                                            body_txt = page.evaluate("() => document.body ? document.body.innerText : ''") or ""
                                            if expected_name.lower() in body_txt.lower() or expected_stem.lower() in body_txt.lower():
                                                attached = True
                                                break
                                        except Exception:
                                            pass

                                    results.append({
                                        "af_idx": marker,
                                        "status": "filled",
                                        "dom_verified": attached,
                                        "verified_value": expected_name if attached else None,
                                        "error": None if attached else f"Uploaded via {uploaded_via}, but '{expected_name}' could not be confirmed in the form DOM.",
                                    })
                                finally:
                                    try:
                                        _shutil.rmtree(str(tmp_dir), ignore_errors=True)
                                    except Exception:
                                        pass
                            elif ftype == "file":
                                expected_name = Path(str(val)).name
                                loc.set_input_files(str(val))
                                actual_names = loc.evaluate("(el) => Array.from(el.files || []).map(f => f.name)")
                                verified = any(expected_name == n for n in (actual_names or []))
                                results.append({
                                    "af_idx": marker,
                                    "status": "filled",
                                    "dom_verified": verified,
                                    "verified_value": ", ".join(actual_names) if actual_names else None,
                                })
                            elif tag == "select":
                                val_s = str(val).strip()
                                try:
                                    loc.select_option(value=val_s)
                                except Exception:
                                    hit = next(
                                        (o["value"] for o in opts if _norm_cmp(val_s) in _norm_cmp(o.get("label")) or _norm_cmp(val_s) == _norm_cmp(o.get("value"))),
                                        None,
                                    )
                                    if hit is None:
                                        raise ValueError(f"Option '{val_s}' not found")
                                    loc.select_option(value=hit)
                                actual_sel = loc.evaluate("(el) => el.options[el.selectedIndex]?.text || el.value")
                                verified = bool(actual_sel) and (
                                    _norm_cmp(val_s) in _norm_cmp(actual_sel)
                                    or _norm_cmp(val_s) == _norm_cmp(loc.input_value())
                                )
                                results.append({
                                    "af_idx": marker,
                                    "status": "filled",
                                    "dom_verified": verified,
                                    "verified_value": str(actual_sel)[:160],
                                })
                            elif ftype == "checkbox":
                                want_chk = str(val).strip().lower() in ("true", "1", "yes", "checked", "agree")
                                loc.set_checked(want_chk)
                                actual_chk = loc.is_checked()
                                results.append({
                                    "af_idx": marker,
                                    "status": "filled",
                                    "dom_verified": (actual_chk == want_chk),
                                    "verified_value": "checked" if actual_chk else "unchecked",
                                })
                            elif ftype == "radio":
                                name = act.get("name") or ""
                                hit_obj = _match_option_item(opts, val)
                                hit = hit_obj.get("value") if hit_obj else None
                                if hit is not None and name:
                                    r_loc = page.locator(f'input[type="radio"][name="{name}"][value="{hit}"]').first
                                    r_loc.scroll_into_view_if_needed()
                                    r_loc.check()
                                    verified = r_loc.is_checked()
                                    results.append({
                                        "af_idx": marker,
                                        "status": "filled",
                                        "dom_verified": verified,
                                        "verified_value": str(hit),
                                    })
                                else:
                                    raise ValueError(f"Radio option '{val}' not matched")
                            else:
                                expected_str = _normalize_iso_date(val) if ftype == "date" else str(val)
                                loc.scroll_into_view_if_needed()
                                loc.fill(expected_str)
                                if ftype == "date":
                                    loc.dispatch_event("input")
                                    loc.dispatch_event("change")
                                    loc.dispatch_event("blur")
                                    page.wait_for_timeout(120)
                                actual_val = loc.input_value()
                                verified = _norm_cmp(actual_val) == _norm_cmp(expected_str)
                                results.append({
                                    "af_idx": marker,
                                    "status": "filled",
                                    "dom_verified": verified,
                                    "verified_value": ("" if ftype == "password" else actual_val[:260]),
                                })
                        except Exception as exc:
                            results.append({
                                "af_idx": marker,
                                "status": "error",
                                "dom_verified": False,
                                "error": str(exc)[:220],
                            })
                    _emit({"ok": True, "results": results})

                elif op == "enable_copy_toggle":
                    res = page.evaluate(
                        """() => {
                            const isVis = (el) => {
                                if (!el) return false;
                                const s = window.getComputedStyle(el);
                                if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
                                const r = el.getBoundingClientRect();
                                return r.width > 0 && r.height > 0;
                            };
                            const pat = /send me a copy of my responses/i;
                            const cands = Array.from(document.querySelectorAll('[role="checkbox"], [role="switch"], input[type="checkbox"]')).filter(isVis);
                            for (const el of cands) {
                                const ctx = `${el.getAttribute('aria-label') || ''} ${el.closest('label, [role="listitem"], div')?.innerText || ''} ${el.parentElement?.parentElement?.innerText || ''}`;
                                if (!pat.test(ctx)) continue;
                                const isOn = el.getAttribute('aria-checked') === 'true' || el.checked === true;
                                if (isOn) return { present: true, enabled: true, already_on: true };
                                el.scrollIntoView({ block: 'center' });
                                el.click();
                                return { present: true, enabled: el.getAttribute('aria-checked') === 'true' || el.checked === true, clicked: true };
                            }
                            return { present: false, enabled: false };
                        }"""
                    )
                    if res.get("present") and res.get("clicked") and not res.get("enabled"):
                        page.wait_for_timeout(180)
                        chk = page.evaluate(
                            """() => {
                                const pat = /send me a copy of my responses/i;
                                const cands = Array.from(document.querySelectorAll('[role="checkbox"], [role="switch"], input[type="checkbox"]'));
                                for (const el of cands) {
                                    const ctx = `${el.getAttribute('aria-label') || ''} ${el.closest('label, [role="listitem"], div')?.innerText || ''} ${el.parentElement?.parentElement?.innerText || ''}`;
                                    if (pat.test(ctx)) return el.getAttribute('aria-checked') === 'true' || el.checked === true;
                                }
                                return false;
                            }"""
                        )
                        res["enabled"] = bool(chk)
                    _emit({"ok": True, **res})

                elif op == "click_action":
                    marker = cmd["marker"]
                    prev_url = page.url
                    const_sig_js = """() => {
                        const vis = (el) => {
                            const s = window.getComputedStyle(el);
                            if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
                            const r = el.getBoundingClientRect();
                            return r.width > 0 && r.height > 0;
                        };
                        const h = Array.from(document.querySelectorAll('h1, [role="heading"]')).filter(vis).slice(0, 3).map(e => (e.innerText || '').trim()).join('|');
                        const c = Array.from(document.querySelectorAll('input,textarea,select,[role="radio"],[role="checkbox"]')).filter(vis).length;
                        return window.location.href + '::' + h + '::' + c;
                    }"""
                    prev_sig = page.evaluate(const_sig_js)
                    btn = page.locator(f'[data-af-action="{marker}"]').first
                    btn.scroll_into_view_if_needed()
                    btn.click()
                    # Wait for either navigation or Google Forms AJAX step transition (up to ~4.5s)
                    changed = False
                    for _ in range(18):
                        page.wait_for_timeout(250)
                        try:
                            cur_sig = page.evaluate(const_sig_js)
                            if cur_sig != prev_sig:
                                changed = True
                                break
                        except Exception:
                            changed = True
                            break
                    try:
                        page.wait_for_load_state("domcontentloaded", timeout=3000)
                    except Exception:
                        pass
                    try:
                        page.wait_for_load_state("networkidle", timeout=2500)
                    except Exception:
                        pass
                    _emit({"ok": True, "previous_url": prev_url, "url": page.url, "advanced": changed})

                elif op == "close":
                    _cleanup()
                    _emit({"ok": True})
                    return 0

                else:
                    _emit({"ok": False, "error": f"unknown_op:{op}"})
            except Exception as exc:
                _emit({"ok": False, "error": str(exc)[:400]})
    finally:
        _cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
