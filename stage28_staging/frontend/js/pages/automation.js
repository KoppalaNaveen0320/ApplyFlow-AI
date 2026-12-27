/**
 * ApplyFlow AI — Automated Multi-Job Application Engine UI (Phase 5.8 Evidence Upgrade)
 * Strict CSP safe (no inline handlers), XSS safe (escapeHtml/textContent), Fresh Horizon theme.
 */
(function () {
  const esc = (v) =>
    window.ApplyFlow?.utils?.escapeHtml
      ? window.ApplyFlow.utils.escapeHtml(v)
      : String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  const api = () => window.ApplyFlow.api;

  const STATUS_META = {
    queued: { label: "Queued", tone: "" },
    validating: { label: "Validating", tone: "info" },
    opening: { label: "Opening", tone: "info" },
    extracting: { label: "Extracting", tone: "info" },
    form_detected: { label: "Form detected", tone: "info" },
    mapping_fields: { label: "Mapping fields", tone: "info" },
    filling: { label: "Filling form", tone: "info" },
    validating_form: { label: "Validating form", tone: "info" },
    submitting: { label: "Submitting", tone: "info" },
    ready_to_submit: { label: "Ready to submit", tone: "info" },
    submitted_verified: { label: "Submitted (verified)", tone: "success" },
    submission_uncertain: { label: "Submission uncertain", tone: "warn" },
    awaiting_student_information: { label: "Needs info", tone: "warn" },
    login_required: { label: "Login required", tone: "warn" },
    manual_review_required: { label: "Manual review", tone: "warn" },
    manual_intervention_required: { label: "Manual review", tone: "warn" },
    failed: { label: "Failed", tone: "danger" },
    cancelled: { label: "Cancelled", tone: "" },
  };

  const EVIDENCE_STATE_LABELS = {
    filled_verified: "Filled (verified)",
    filled_unverified: "Filled (unverified)",
    missing_information: "Missing info",
    unsupported_field: "Unsupported",
    fill_failed: "Fill failed",
    not_attempted: "Not attempted",
  };

  const SOURCE_CAT_LABELS = {
    saved_profile: "Saved profile",
    resume: "Resume",
    saved_answer: "Saved answer",
    ollama_ai: "Ollama AI",
    unsupported: "Unsupported",
    policy_blocked: "Policy block",
    none: "—",
  };

  let currentFilter = "all";
  let lastQueue = { counts: {}, settings: {}, items: [] };
  let pollTimer = null;
  let activeObjectUrls = [];
  let liveItemId = null;
  let liveShotKey = "";
  let liveShotObjUrl = null;
  let liveAdvanceTimer = null;
  let dismissedLiveIds = new Set();

  const ACTIVE_STATUSES = new Set([
    "validating", "opening", "extracting", "form_detected",
    "mapping_fields", "filling", "validating_form", "submitting",
  ]);
  const STAGE_PCT = {
    queued: 8, validating: 15, opening: 28, extracting: 40,
    form_detected: 52, mapping_fields: 62, filling: 76,
    validating_form: 86, submitting: 94, submitted_verified: 100,
    ready_to_submit: 100, awaiting_student_information: 100,
    manual_review_required: 100, manual_intervention_required: 100,
    submission_uncertain: 100, login_required: 100, failed: 100, cancelled: 100,
  };

  const $ = (id) => document.getElementById(id);

  function fmtTime(iso) {
    if (!iso) return "—";
    try {
      return new Date(iso).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
    } catch {
      return iso;
    }
  }

  function revokeShots() {
    activeObjectUrls.forEach((u) => URL.revokeObjectURL(u));
    activeObjectUrls = [];
  }

  function setMsg(text, type = "") {
    const el = $("auto-batch-msg");
    if (!el) return;
    el.textContent = text || "";
    el.dataset.type = type;
  }

  function parseInputUrls() {
    const raw = ($("auto-urls-input")?.value || "").split(/[\r\n,;]+/);
    const clean = raw.map((s) => s.trim()).filter(Boolean);
    const seen = new Set();
    const valid = [];
    const dupes = [];
    const invalid = [];
    for (const u of clean) {
      let ok = false;
      try {
        const p = new URL(u);
        ok = (p.protocol === "http:" || p.protocol === "https:") && Boolean(p.hostname);
      } catch {
        ok = false;
      }
      if (!ok) {
        invalid.push(u);
        continue;
      }
      const key = u.replace(/\/+$/, "").toLowerCase();
      if (seen.has(key)) {
        dupes.push(u);
        continue;
      }
      seen.add(key);
      valid.push(u);
    }
    return { valid, dupes, invalid };
  }

  function renderPreview() {
    const preview = $("auto-url-preview");
    if (!preview) return;
    const { valid, dupes, invalid } = parseInputUrls();
    if (!valid.length && !dupes.length && !invalid.length) {
      preview.hidden = true;
      return;
    }
    preview.hidden = false;
    preview.innerHTML =
      `<span class="is-ok">${valid.length} ready</span>` +
      (dupes.length ? `<span class="is-dup">${dupes.length} duplicate(s) skipped</span>` : "") +
      (invalid.length ? `<span class="is-bad">${invalid.length} invalid</span>` : "");
  }

  function renderCountsAndSettings(data) {
    const c = data.counts || {};
    $("ak-total").textContent = c.total_links || 0;
    $("ak-queued").textContent = c.queued || 0;
    $("ak-processing").textContent = c.processing || 0;
    $("ak-ready").textContent = c.ready_to_submit || 0;
    $("ak-submitted").textContent = c.submitted_verified || 0;
    $("ak-info").textContent = c.awaiting_student_information || 0;
    $("ak-login").textContent = c.login_required || 0;
    $("ak-manual").textContent = c.manual_intervention_required || 0;
    $("ak-failed").textContent = c.failed || 0;

    const s = data.settings || {};
    const tog = $("auto-submit-toggle");
    if (tog) tog.checked = Boolean(s.auto_submit_enabled);
    const sel = $("auto-concurrency-select");
    if (sel) sel.value = String(s.max_concurrency || 2);
    const pbtn = $("auto-pause-btn");
    if (pbtn) pbtn.textContent = s.is_paused ? "Resume queue" : "Pause queue";
  }

  function isManualReview(status) {
    return status === "manual_review_required" || status === "manual_intervention_required" || status === "submission_uncertain";
  }

  function renderTable(data) {
    const tbody = $("auto-queue-tbody");
    const sub = $("auto-queue-subtitle");
    const items = data.items || [];
    if (sub) {
      const pausedText = data.settings?.is_paused ? " · PAUSED" : "";
      sub.textContent = `Showing ${items.length} of ${data.total || 0} item(s)${pausedText}`;
    }
    if (!tbody) return;
    if (!items.length) {
      tbody.innerHTML = `<tr><td colspan="6" class="auto-empty">No automation items match this filter. Paste job URLs above to start your first batch.</td></tr>`;
      return;
    }
    tbody.innerHTML = items
      .map((it) => {
        const meta = STATUS_META[it.processing_status] || { label: it.processing_status, tone: "" };
        const badgeCls = meta.tone ? `auto-badge auto-badge--${meta.tone}` : "auto-badge";
        const reviewDone = it.review_status === "review_completed";
        const roleLabel = it.job_title || it.company || "Pending extraction";
        const showCompany = it.company && it.job_title && it.company.toLowerCase() !== it.job_title.toLowerCase();
        const subLabel = showCompany ? `${it.company} · ` : "";
        const evc = it.evidence_counts || {};
        const docChip =
          evc.document_upload_status === "filled_verified"
            ? `<span class="auto-chip auto-chip--ok">Resume ✓</span>`
            : evc.document_upload_status === "unsupported_field"
            ? `<span class="auto-chip auto-chip--warn">Upload manual</span>`
            : "";
        const chipsHtml = `<div class="auto-ev-chips">
          <span class="auto-chip auto-chip--info">Filled ${esc(evc.filled_count || 0)}</span>
          <span class="auto-chip ${evc.verified_count ? "auto-chip--ok" : ""}">Verified ${esc(evc.verified_count || 0)}</span>
          ${evc.missing_count ? `<span class="auto-chip auto-chip--warn">Missing ${esc(evc.missing_count)}</span>` : ""}
          ${evc.unsupported_count ? `<span class="auto-chip auto-chip--warn">Unsupported ${esc(evc.unsupported_count)}</span>` : ""}
          ${docChip}
        </div>
        <span class="auto-time">${esc(fmtTime(it.last_executed_at))}</span>`;

        const refHtml = it.confirmation_reference
          ? `<span class="auto-ref">Ref: ${esc(it.confirmation_reference)}</span>`
          : "";
        const noteText =
          it.processing_status === "submitted_verified"
            ? it.confirmation_evidence || "Confirmed submitted on portal."
            : it.manual_review_reason || it.last_error ||
              (it.processing_status === "ready_to_submit"
                ? "Verified fields filled. Enable Auto-submit or open link to finish."
                : "");

        const needsInfoBtn =
          it.processing_status === "awaiting_student_information" && (it.missing_fields || []).length
            ? `<button type="button" class="button button--primary" data-act="info" data-id="${it.id}">Provide info</button>`
            : "";
        const completeReviewBtn =
          isManualReview(it.processing_status) && !reviewDone
            ? `<button type="button" class="button button--primary" data-act="complete-review" data-id="${it.id}">Complete review</button>`
            : "";
        const retryBtn =
          it.processing_status !== "submitted_verified" && it.processing_status !== "queued"
            ? `<button type="button" class="button button--secondary" data-act="retry" data-id="${it.id}">Retry</button>`
            : "";
        const cancelBtn =
          it.processing_status !== "submitted_verified" && it.processing_status !== "cancelled"
            ? `<button type="button" class="button button--ghost" data-act="cancel" data-id="${it.id}">Cancel</button>`
            : "";
        const deleteBtn = `<button type="button" class="button button--danger-outline" data-act="delete" data-id="${it.id}" aria-label="Delete ${esc(roleLabel)}">Delete</button>`;

        return `
          <tr>
            <td>
              <span class="auto-role-title">${esc(subLabel)}${esc(roleLabel)}</span>
              <a class="auto-role-url" href="${esc(it.resolved_url || it.original_url)}" target="_blank" rel="noopener noreferrer">${esc(it.original_url)}</a>
            </td>
            <td><span class="auto-badge">${esc(it.platform || "Career Site")}</span></td>
            <td>
              <span class="${badgeCls}">${esc(meta.label)}</span>
              ${reviewDone ? `<div style="margin-top:4px"><span class="auto-chip auto-chip--ok">Review done</span></div>` : ""}
            </td>
            <td>${chipsHtml}</td>
            <td>${refHtml}<div class="auto-detail-note">${esc(noteText || "—")}</div></td>
            <td>
              <div class="auto-row-actions">
                <button type="button" class="button button--secondary" data-act="details" data-id="${it.id}">View evidence</button>
                <a class="button button--ghost" href="${esc(it.original_url)}" target="_blank" rel="noopener noreferrer">Open app</a>
                ${needsInfoBtn}
                ${completeReviewBtn}
                ${retryBtn}
                ${cancelBtn}
                ${deleteBtn}
              </div>
            </td>
          </tr>
        `;
      })
      .join("");
  }

  function revokeLiveShot() {
    if (liveShotObjUrl) {
      URL.revokeObjectURL(liveShotObjUrl);
      liveShotObjUrl = null;
    }
    liveShotKey = "";
  }

  function clearLiveAdvance() {
    if (liveAdvanceTimer) {
      clearTimeout(liveAdvanceTimer);
      liveAdvanceTimer = null;
    }
  }

  async function updateLivePreviewImage(itemId, screenshots, isRunning) {
    const img = $("auto-live-preview-img");
    const empty = $("auto-live-preview-empty");
    const lbl = $("auto-live-shot-label");
    if (!img || !empty || !lbl) return;
    const avail = (screenshots || []).filter((s) => s && s.available && s.url);
    const latest = avail.length ? avail[avail.length - 1] : null;
    if (!latest) {
      img.hidden = true;
      empty.hidden = false;
      empty.textContent = isRunning ? "Opening application page in Chrome…" : "No form preview screenshot captured for this run.";
      lbl.textContent = isRunning ? "Waiting for form…" : "No preview";
      return;
    }
    lbl.textContent = latest.label || "Live form view";
    const key = `${itemId}:${latest.id}:${latest.captured_at || ""}`;
    if (key === liveShotKey) return;
    try {
      const base = api().getApiBase ? api().getApiBase() : "";
      const tok = api().getToken ? api().getToken() : (localStorage.getItem("applyflow_token") || sessionStorage.getItem("applyflow_token") || "");
      const resp = await fetch(`${base}${latest.url}`, {
        headers: tok ? { Authorization: `Bearer ${tok}` } : {},
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const blob = await resp.blob();
      revokeLiveShot();
      liveShotObjUrl = URL.createObjectURL(blob);
      liveShotKey = key;
      img.src = liveShotObjUrl;
      img.hidden = false;
      empty.hidden = true;
    } catch {
      if (!liveShotObjUrl) {
        img.hidden = true;
        empty.hidden = false;
        empty.textContent = "Preview unavailable — click View screenshots after completion.";
      }
    }
  }

  async function updateLiveModal(items) {
    const modal = $("auto-live-modal");
    if (!modal) return;
    const allItems = items || [];
    const runningItems = allItems.filter((x) => ACTIVE_STATUSES.has(x.processing_status));
    const queuedItems = allItems.filter((x) => x.processing_status === "queued");
    const queuePaused = Boolean(lastQueue.settings?.is_paused);

    // If nothing is currently pinned in the modal, auto-open on the first actively running item
    if (!liveItemId) {
      const firstRun = runningItems.find((x) => !dismissedLiveIds.has(x.id));
      if (firstRun) {
        liveItemId = firstRun.id;
        revokeLiveShot();
      } else {
        return;
      }
    }

    const target = allItems.find((x) => x.id === liveItemId);
    if (!target) return;

    let detail = target;
    try {
      detail = await api().get(`/automation/queue/${target.id}`);
    } catch {
      detail = target;
    }

    const st = detail.processing_status;
    const isRunning = ACTIVE_STATUSES.has(st);
    const meta = STATUS_META[st] || { label: st, tone: "" };
    const dot = $("auto-live-dot");
    if (dot) {
      dot.classList.remove("is-success", "is-warn", "is-danger");
      if (!isRunning) {
        if (st === "submitted_verified") dot.classList.add("is-success");
        else if (st === "failed") dot.classList.add("is-danger");
        else dot.classList.add("is-warn");
      }
    }
    $("auto-live-title").textContent = isRunning
      ? `Filling: ${detail.job_title || detail.company || "Application"}`
      : `${meta.label}: ${detail.job_title || detail.company || "Application"}`;
    $("auto-live-subtitle").textContent = `${detail.platform || "Website"} · ${detail.original_url || ""}`;
    $("auto-live-bar").style.width = `${STAGE_PCT[st] || 50}%`;
    $("auto-live-stage").textContent = meta.label;
    const stepNum = Math.max(1, Number(detail.steps_completed || 0) + (isRunning ? 1 : 0));
    $("auto-live-step-meta").textContent = detail.steps_completed ? `Page ${detail.steps_completed} completed` : `Step ${stepNum}`;

    // Queue counter pill (shows remaining links automatically!)
    const pill = $("auto-live-queue-pill");
    const pendingOthers = [...runningItems, ...queuedItems].filter((x) => x.id !== target.id && !dismissedLiveIds.has(x.id));
    if (pill) {
      const remaining = runningItems.length + (queuePaused ? 0 : queuedItems.length);
      if (remaining > 1 || (isRunning && pendingOthers.length > 0)) {
        pill.hidden = false;
        pill.textContent = `${pendingOthers.length} more link${pendingOthers.length === 1 ? "" : "s"} queued`;
      } else {
        pill.hidden = true;
      }
    }

    // Update live side-by-side form preview image
    await updateLivePreviewImage(detail.id, detail.screenshots || [], isRunning);

    const fields = (detail.field_execution_log || []).filter((e) => e.record_type === "field");
    const fc = $("auto-live-field-count");
    if (fc) {
      const ver = fields.filter((f) => f.evidence_state === "filled_verified").length;
      fc.textContent = `${ver} verified / ${fields.length} field${fields.length === 1 ? "" : "s"}`;
    }
    const body = $("auto-live-body");
    if (body) {
      if (!fields.length) {
        body.innerHTML = `<p class="text text--small" style="padding:12px;">${isRunning ? "Opening application page and detecting form controls…" : esc(detail.last_error || "No fields recorded yet.")}</p>`;
      } else {
        body.innerHTML = `<table class="auto-log-table">
          <thead><tr><th>Pg</th><th>Field</th><th>Status</th><th>Value filled</th></tr></thead>
          <tbody>${fields.map((f) => {
            const evLabel = EVIDENCE_STATE_LABELS[f.evidence_state] || f.evidence_state || "Pending";
            const tone = f.evidence_state === "filled_verified" ? "ok" : f.evidence_state === "fill_failed" ? "bad" : f.evidence_state === "missing_information" ? "warn" : "info";
            return `<tr>
              <td>${esc(f.step || 1)}</td>
              <td><strong>${esc(f.field || "Field")}</strong></td>
              <td><span class="auto-chip auto-chip--${tone}">${esc(evLabel)}</span></td>
              <td>${esc(f.verified_value || f.value || f.reason || "—")}</td>
            </tr>`;
          }).join("")}</tbody>
        </table>`;
        if (isRunning) body.scrollTop = body.scrollHeight;
      }
    }

    // Auto-advance seamlessly to the second/next link after the current application finishes!
    const nextBanner = $("auto-live-next-banner");
    const nextTarget = !isRunning && !queuePaused ? pendingOthers[0] : null;
    if (nextTarget && !dismissedLiveIds.has(target.id)) {
      if (nextBanner) {
        nextBanner.hidden = false;
        nextBanner.textContent = `Finished this application (${meta.label}) — opening next link automatically: ${nextTarget.job_title || nextTarget.platform || nextTarget.original_url}…`;
      }
      if (!liveAdvanceTimer) {
        const nextId = nextTarget.id;
        liveAdvanceTimer = setTimeout(() => {
          liveAdvanceTimer = null;
          if (!dismissedLiveIds.has(liveItemId)) {
            dismissedLiveIds.add(target.id);
            liveItemId = nextId;
            revokeLiveShot();
            loadQueue();
          }
        }, 2200);
      }
    } else {
      clearLiveAdvance();
      if (nextBanner) nextBanner.hidden = true;
    }

    const openLink = $("auto-live-open-link");
    if (openLink) {
      openLink.hidden = false;
      openLink.href = detail.resolved_url || detail.original_url || "#";
    }
    const evBtn = $("auto-live-evidence-btn");
    const infoBtn = $("auto-live-info-btn");
    if (evBtn) {
      evBtn.hidden = isRunning;
      evBtn.onclick = () => {
        clearLiveAdvance();
        dismissedLiveIds.add(target.id);
        modal.hidden = true;
        liveItemId = null;
        revokeLiveShot();
        openDetailModal(target.id);
      };
    }
    if (infoBtn) {
      const canProvide = !isRunning && st === "awaiting_student_information";
      infoBtn.hidden = !canProvide;
      infoBtn.onclick = () => {
        clearLiveAdvance();
        dismissedLiveIds.add(target.id);
        modal.hidden = true;
        liveItemId = null;
        revokeLiveShot();
        openInfoModal(detail);
      };
    }
    const signInBtn = $("auto-live-signin-btn");
    if (signInBtn) {
      signInBtn.hidden = isRunning || st !== "login_required";
      signInBtn.onclick = async () => {
        signInBtn.disabled = true;
        try {
          const sel = $("auto-browser-select");
          const res = await api().post("/automation/browser-session/open", { browser: sel?.value || null });
          setMsg(res?.message || "Opened sign-in browser window. Sign in, close it, then click Retry.", "success");
          await loadBrowserSessionStatus();
          closeModal("auto-live-modal");
        } catch (err) {
          setMsg(err?.message || "Could not launch sign-in browser.", "error");
        } finally {
          signInBtn.disabled = false;
        }
      };
    }
    const minBtn = $("auto-live-minimize");
    if (minBtn) minBtn.hidden = !isRunning;

    if (!dismissedLiveIds.has(target.id)) {
      modal.hidden = false;
    }
  }

  async function loadQueue() {
    try {
      const qs = currentFilter && currentFilter !== "all" ? `?status=${encodeURIComponent(currentFilter)}` : "";
      const data = await api().get(`/automation/queue${qs}`);
      lastQueue = data;
      renderCountsAndSettings(data);
      renderTable(data);
      await updateLiveModal(data.items || []);

      const activeCount = (data.counts?.processing || 0) + (data.settings?.is_paused ? 0 : data.counts?.queued || 0);
      if (activeCount > 0 && !pollTimer) {
        pollTimer = setInterval(loadQueue, 1200);
      } else if (activeCount === 0 && pollTimer) {
        clearInterval(pollTimer);
        pollTimer = null;
      }
    } catch (err) {
      setMsg(err?.message || "Could not load automation queue.", "error");
    }
  }

  function closeModal(id) {
    const el = $(id);
    if (el) el.hidden = true;
    if (id === "auto-detail-modal") revokeShots();
    if (id === "auto-live-modal") {
      clearLiveAdvance();
      revokeLiveShot();
      if (liveItemId) {
        dismissedLiveIds.add(liveItemId);
        liveItemId = null;
      }
    }
  }

  function openDeleteModal(item) {
    const modal = $("auto-delete-modal");
    const titleEl = $("auto-delete-job-title");
    const urlEl = $("auto-delete-job-url");
    const warnEl = $("auto-delete-submitted-warn");
    const errEl = $("auto-delete-error");
    const confirmBtn = $("auto-delete-confirm-btn");
    const cancelBtn = $("auto-delete-cancel-btn");
    if (!modal || !confirmBtn) return;

    const label = [item.company, item.job_title].filter(Boolean).join(" · ") || item.job_title || "Job link";
    if (titleEl) titleEl.textContent = label;
    if (urlEl) urlEl.textContent = item.original_url || "";
    if (warnEl) warnEl.hidden = item.processing_status !== "submitted_verified";
    if (errEl) {
      errEl.hidden = true;
      errEl.textContent = "";
    }
    confirmBtn.dataset.deleteId = String(item.id);
    confirmBtn.disabled = false;
    confirmBtn.textContent = "Delete job link";
    modal.hidden = false;
    cancelBtn?.focus();
  }

  function openInfoModal(item) {
    const modal = $("auto-info-modal");
    const form = $("auto-info-form");
    if (!modal || !form) return;
    const fields = (item.missing_fields || []).filter((f) => f.field_key !== "credential_blocked" && !f.unsupported);
    const blockedFields = (item.missing_fields || []).filter((f) => f.field_key === "credential_blocked" || f.unsupported);
    if (!fields.length) {
      const blockedList = blockedFields.length
        ? `<ul style="margin:6px 0 12px;padding-left:18px;font-size:12.5px;color:#334155;">${blockedFields.map((b) => `<li><strong>${esc(b.label || "Field")}:</strong> ${esc(b.reason || "Complete directly on the external site.")}</li>`).join("")}</ul>`
        : "";
      form.innerHTML = `<p class="text text--small">This item requires direct action on the external site (passwords, CAPTCHAs, or Drive file uploads cannot be entered here).</p>
        ${blockedList}
        <div class="auto-batch-btns"><a class="button button--primary" href="${esc(item.resolved_url || item.original_url)}" target="_blank" rel="noopener noreferrer">Open original application</a></div>`;
    } else {
      form.innerHTML =
        fields
          .map((f, idx) => {
            const opts = Array.isArray(f.options) ? f.options.filter(Boolean) : [];
            const isDate = (f.field_type || "").toLowerCase() === "date" || /date_of_birth|dob/i.test(f.field_key || "");
            const isSensitive = Boolean(f.sensitive);
            const isTextQuestion = !opts.length && !isDate && !isSensitive;
            let controlHtml = `<input type="text" id="af-miss-${idx}" data-key="${esc(f.field_key)}" required autocomplete="off" placeholder="${isSensitive ? "Enter your personal confirmation" : ""}" />`;
            if (opts.length) {
              controlHtml = `<select id="af-miss-${idx}" data-key="${esc(f.field_key)}" required>
                <option value="">Choose an option…</option>
                ${opts.map((o) => `<option value="${esc(o)}">${esc(o)}</option>`).join("")}
              </select>`;
            } else if (isDate) {
              controlHtml = `<input type="date" id="af-miss-${idx}" data-key="${esc(f.field_key)}" required autocomplete="off" />`;
            } else if (isTextQuestion) {
              controlHtml = `<textarea rows="3" id="af-miss-${idx}" data-key="${esc(f.field_key)}" data-question="${esc(f.label)}" required placeholder="Generating AI draft from your resume… or type your answer"></textarea>
                <div class="auto-ai-draft-bar">
                  <button type="button" class="button button--ghost auto-ai-draft-btn" data-draft-idx="${idx}" data-draft-q="${esc(f.label)}">Draft with AI</button>
                  <span class="auto-ai-draft-status" id="af-draft-status-${idx}"></span>
                </div>`;
            }
            return `
          <div class="auto-field-group">
            <label for="af-miss-${idx}">${esc(f.label)}</label>
            <small>${esc(f.reason || "")}</small>
            ${controlHtml}
          </div>`;
          })
          .join("") +
        `<div class="auto-batch-btns">
          <button type="button" class="button button--ghost" data-close-modal="auto-info-modal">Cancel</button>
          <button type="submit" class="button button--primary">Save &amp; resume</button>
        </div>`;

      async function generateDraftForField(idx, questionText) {
        const inputEl = $(`af-miss-${idx}`);
        const statusEl = $(`af-draft-status-${idx}`);
        const btn = form.querySelector(`button[data-draft-idx="${idx}"]`);
        if (!inputEl || !questionText) return;
        if (btn) btn.disabled = true;
        if (statusEl) {
          statusEl.textContent = "Drafting from your resume via local Ollama…";
          statusEl.dataset.tone = "info";
        }
        try {
          const res = await api().post(`/automation/queue/${item.id}/draft-answer`, {
            question: questionText,
          });
          if (res && res.answer && !res.escalate) {
            inputEl.value = res.answer;
            inputEl.placeholder = "Review or edit this AI-drafted answer";
            if (statusEl) {
              const evTxt = Array.isArray(res.evidence_used) && res.evidence_used.length
                ? ` · Grounded: ${res.evidence_used.slice(0, 3).join(", ")}`
                : "";
              statusEl.textContent = `Drafted via ${res.source || "local Ollama"}${evTxt}`;
              statusEl.dataset.tone = "ok";
            }
          } else {
            inputEl.placeholder = "Enter your answer manually";
            if (statusEl) {
              statusEl.textContent = res?.reason || "Please type your answer (insufficient verified data).";
              statusEl.dataset.tone = "warn";
            }
          }
        } catch (err) {
          inputEl.placeholder = "Enter your answer manually";
          if (statusEl) {
            statusEl.textContent = err?.message || "Could not draft answer via local Ollama.";
            statusEl.dataset.tone = "warn";
          }
        } finally {
          if (btn) btn.disabled = false;
        }
      }

      form.querySelectorAll("button[data-draft-idx]").forEach((btn) => {
        btn.addEventListener("click", () => {
          generateDraftForField(Number(btn.dataset.draftIdx), btn.dataset.draftQ || "");
        });
      });

      // Auto-draft answers immediately for all open typed questions in this modal!
      fields.forEach((f, idx) => {
        const opts = Array.isArray(f.options) ? f.options.filter(Boolean) : [];
        const isDate = (f.field_type || "").toLowerCase() === "date" || /date_of_birth|dob/i.test(f.field_key || "");
        if (!opts.length && !isDate && !f.sensitive && f.label) {
          generateDraftForField(idx, f.label);
        }
      });
      form.onsubmit = async (e) => {
        e.preventDefault();
        const answers = {};
        form.querySelectorAll("[data-key]").forEach((inp) => {
          answers[inp.dataset.key] = String(inp.value || "").trim();
        });
        try {
          await api().post(`/automation/queue/${item.id}/provide-info`, {
            answers,
            resume_processing: true,
          });
          closeModal("auto-info-modal");
          dismissedLiveIds.delete(item.id);
          clearLiveAdvance();
          revokeLiveShot();
          liveItemId = item.id;
          setMsg("Saved reusable information and re-queued application.", "success");
          await loadQueue();
        } catch (err) {
          setMsg(err?.message || "Failed saving information.", "error");
        }
      };
    }
    modal.hidden = false;
  }

  async function loadProtectedScreenshot(imgEl, shotUrl) {
    try {
      const base = api().getApiBase ? api().getApiBase() : "";
      const tok = api().getToken ? api().getToken() : (localStorage.getItem("applyflow_token") || sessionStorage.getItem("applyflow_token") || "");
      const res = await fetch(`${base}${shotUrl}`, { headers: tok ? { Authorization: `Bearer ${tok}` } : {} });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const objUrl = URL.createObjectURL(blob);
      activeObjectUrls.push(objUrl);
      imgEl.src = objUrl;
      imgEl.hidden = false;
    } catch {
      const msg = imgEl.parentElement?.querySelector(".auto-shot-missing");
      if (msg) msg.hidden = false;
      imgEl.hidden = true;
    }
  }

  async function openDetailModal(itemId) {
    revokeShots();
    const modal = $("auto-detail-modal");
    const body = $("auto-detail-body");
    if (!modal || !body) return;
    body.innerHTML = `<p class="text text--small">Loading verified execution evidence&hellip;</p>`;
    modal.hidden = false;
    try {
      const evData = await api().get(`/automation/queue/${itemId}/evidence`);
      const app = evData.application || {};
      const ev = evData.evidence_summary || {};
      const mr = ev.manual_review || {};
      const doc = ev.document_upload || {};
      const aiAnswers = ev.ai_answers || [];
      const shots = evData.screenshots || [];
      const fieldLogs = (evData.field_execution_log || []).filter((l) => l.record_type === "field" || ["fill", "upload", "unsupported", "missing"].includes(l.action));

      const statusMeta = STATUS_META[app.processing_status] || { label: app.processing_status, tone: "" };
      const reviewCompleted = app.review_status === "review_completed";
      const showReviewPanel = isManualReview(app.processing_status);

      const reviewPanelHtml = showReviewPanel
        ? `<div class="auto-review-panel">
            <h3>Manual review required${reviewCompleted ? " (Review marked complete — NOT verified submitted)" : ""}</h3>
            <p class="text text--small"><strong>Why paused:</strong> ${esc(mr.why_paused || "Manual review required before submission.")}</p>
            ${(mr.what_completed || []).length ? `<div><strong>Completed automatically:</strong><ul>${mr.what_completed.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
            ${(mr.what_could_not_complete || []).length ? `<div><strong>Could not complete:</strong><ul>${mr.what_could_not_complete.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
            ${(mr.fields_requiring_attention || []).length ? `<div><strong>Fields requiring student attention:</strong><ul>${mr.fields_requiring_attention.map((f) => `<li><strong>${esc(f.label)}</strong>: ${esc(f.reason || "")}</li>`).join("")}</ul></div>` : ""}
            ${(mr.next_steps || []).length ? `<div><strong>Next steps:</strong><ul>${mr.next_steps.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></div>` : ""}
            <div class="auto-review-notice">Note: The automated browser session has closed. Opening the original application loads a fresh page, so previously filled values may not be retained.</div>
            <div class="auto-review-actions">
              <a class="button button--secondary" href="${esc(app.original_url)}" target="_blank" rel="noopener noreferrer">Open original application</a>
              ${(evData.missing_fields || []).some((f) => !f.unsupported && f.field_key !== "credential_blocked") ? `<button type="button" class="button button--secondary" id="ev-review-missing-btn">Review missing fields</button>` : ""}
              ${!reviewCompleted ? `<button type="button" class="button button--primary" id="ev-complete-review-btn">Mark review complete</button>` : ""}
            </div>
          </div>`
        : "";

      const refHtml = app.confirmation_reference
        ? `<p><strong>Confirmation reference:</strong> <span class="auto-ref">${esc(app.confirmation_reference)}</span></p>`
        : "";

      const fieldsHtml = fieldLogs.length
        ? `<div class="auto-table-wrap"><table class="auto-log-table">
            <thead><tr><th>Step</th><th>Field</th><th>Type</th><th>Source</th><th>Evidence State</th><th>DOM Verified</th><th>Value / Reason</th></tr></thead>
            <tbody>${fieldLogs
              .map((l) => {
                const stKey = l.evidence_state || (l.status === "filled" ? (l.dom_verified ? "filled_verified" : "filled_unverified") : l.status === "error" ? "fill_failed" : "not_attempted");
                const stLbl = EVIDENCE_STATE_LABELS[stKey] || stKey;
                const srcLbl = SOURCE_CAT_LABELS[l.source_category] || l.source || "—";
                return `<tr>
                  <td>${esc(l.step)}</td>
                  <td>${esc(l.field)}</td>
                  <td>${esc(l.field_type || "—")}</td>
                  <td>${esc(srcLbl)}<br><small><code>${esc(l.source || "")}</code></small></td>
                  <td><span class="auto-state-badge auto-state-badge--${esc(stKey)}">${esc(stLbl)}</span></td>
                  <td>${l.dom_verified ? "✓ Yes" : "— No"}</td>
                  <td>${esc(l.verified_value || l.value || l.reason || "—")}</td>
                </tr>`;
              })
              .join("")}</tbody>
          </table></div>`
        : `<p class="text text--small">No field-level execution records exist for this run.</p>`;

      const docHtml = `<p class="text text--small">
        <strong>Selected resume:</strong> ${esc(doc.selected_filename || "None")} &middot;
        <strong>Upload attempted:</strong> ${doc.attempted ? "Yes" : "No"} &middot;
        <strong>Verified in DOM:</strong> ${doc.verified ? "Yes ✓" : "No"}
        ${doc.reason ? `<br><small>${esc(doc.reason)}</small>` : ""}
      </p>`;

      const aiHtml = aiAnswers.length
        ? aiAnswers
            .map(
              (a) => `<div style="margin-bottom:8px;padding:8px 10px;border:1px solid #e2e8f0;border-radius:8px;background:#f8fafc;">
                <strong>${esc(a.question)}</strong><br>
                <span class="text text--small">${esc(a.answer)}</span><br>
                <small>Inserted: ${a.inserted ? "Yes" : "No"} · DOM verified: ${a.dom_verified ? "Yes ✓" : "No"} · Student review required: ${a.review_required ? "Yes" : "No"}</small>
              </div>`
            )
            .join("")
        : `<p class="text text--small">No Ollama-generated answers were used in this run.</p>`;

      const shotsHtml = shots.length
        ? `<div class="auto-shot-grid">${shots
            .map(
              (s, idx) => `<div class="auto-shot-card">
                <strong>${esc(s.label || s.kind)}</strong><br>
                <small>${esc(fmtTime(s.captured_at))}${s.size_bytes ? ` · ${Math.round(s.size_bytes / 1024)} KB` : ""}</small>
                ${
                  s.available && s.url
                    ? `<img data-shot-idx="${idx}" data-shot-url="${esc(s.url)}" alt="${esc(s.label || "Application screenshot")}" hidden />
                       <div class="auto-shot-missing" hidden>Screenshot could not be loaded.</div>`
                    : `<div class="auto-shot-missing">Screenshot unavailable${s.error ? `: ${esc(s.error)}` : "."}</div>`
                }
              </div>`
            )
            .join("")}</div>`
        : `<p class="text text--small">No screenshots exist for this run. Click <strong>Retry</strong> to capture before-fill and after-fill screenshots.</p>`;

      body.innerHTML = `
        <p>
          <strong>${esc(app.company && app.job_title ? `${app.company} · ${app.job_title}` : app.job_title || "Application")}</strong><br>
          <strong>URL:</strong> <a href="${esc(app.original_url)}" target="_blank" rel="noopener noreferrer">${esc(app.original_url)}</a><br>
          <strong>Platform:</strong> ${esc(app.platform || "—")} &middot;
          <strong>Status:</strong> <span class="auto-badge auto-badge--${esc(statusMeta.tone)}">${esc(statusMeta.label)}</span> &middot;
          <strong>Executed:</strong> ${esc(fmtTime(app.last_executed_at))}
        </p>
        ${refHtml}
        ${app.confirmation_evidence ? `<p class="text text--small"><strong>Confirmation evidence:</strong> ${esc(app.confirmation_evidence)}</p>` : ""}
        ${reviewPanelHtml}
        <div class="auto-ev-section"><h3>Field Filling Report (${ev.verified_count || 0} verified / ${ev.filled_count || 0} filled / ${ev.total_fields || 0} detected)</h3>${fieldsHtml}</div>
        <div class="auto-ev-section"><h3>Document Upload Verification</h3>${docHtml}</div>
        <div class="auto-ev-section"><h3>AI-Generated Answers (Local Ollama)</h3>${aiHtml}</div>
        <div class="auto-ev-section"><h3>Application Form Screenshots</h3>${shotsHtml}</div>
      `;

      body.querySelectorAll("img[data-shot-url]").forEach((imgEl) => {
        loadProtectedScreenshot(imgEl, imgEl.dataset.shotUrl);
      });

      body.querySelector("#ev-review-missing-btn")?.addEventListener("click", () => {
        closeModal("auto-detail-modal");
        openInfoModal({ id: itemId, missing_fields: evData.missing_fields || [], original_url: app.original_url, resolved_url: app.resolved_url });
      });
      body.querySelector("#ev-complete-review-btn")?.addEventListener("click", async () => {
        try {
          await api().post(`/automation/queue/${itemId}/complete-review`, {});
          setMsg("Manual review marked complete (not marked as submitted).", "success");
          await loadQueue();
          await openDetailModal(itemId);
        } catch (err) {
          setMsg(err?.message || "Could not complete review.", "error");
        }
      });
    } catch (err) {
      body.innerHTML = `<p class="text text--small">${esc(err?.message || "Failed loading execution evidence.")}</p>`;
    }
  }

  async function loadBrowserSessionStatus() {
    const badge = $("auto-session-badge");
    const sel = $("auto-browser-select");
    const openBtn = $("auto-session-open-btn");
    const clearBtn = $("auto-session-clear-btn");
    const note = $("auto-session-note");
    if (!badge || !sel || !openBtn) return;
    try {
      const s = await api().get("/automation/browser-session/status");
      const browsers = s.installed_browsers || [];
      if (browsers.length) {
        const prev = sel.value || s.selected_browser || browsers[0].id;
        sel.innerHTML = browsers
          .map((b) => `<option value="${esc(b.id)}">${esc(b.name)}${b.connected ? " (Connected)" : ""}${b.browser_open ? " (Open)" : ""}</option>`)
          .join("");
        if (s.selected_browser && browsers.some((b) => b.id === s.selected_browser && b.connected)) {
          sel.value = s.selected_browser;
        } else if (browsers.some((b) => b.id === prev)) {
          sel.value = prev;
        }
        sel.disabled = false;
        openBtn.disabled = false;
      } else {
        sel.innerHTML = `<option value="">No browser found</option>`;
        sel.disabled = true;
        openBtn.disabled = true;
      }

      if (s.browser_open) {
        badge.className = "auto-badge auto-badge--warn";
        badge.textContent = "Sign-in open";
        openBtn.textContent = "Check status";
        if (clearBtn) clearBtn.hidden = true;
        if (note) note.textContent = `Finish signing in to Google inside the ${s.selected_browser_name || "browser"} window, then close that window to save your session.`;
      } else if (s.connected) {
        badge.className = "auto-badge auto-badge--success";
        badge.textContent = `Connected${s.selected_browser_name ? ` (${s.selected_browser_name})` : ""}`;
        openBtn.textContent = "Re-open browser";
        if (clearBtn) clearBtn.hidden = false;
        if (note) note.textContent = "Saved browser session will be reused automatically on future runs without signing in again.";
      } else {
        badge.className = "auto-badge";
        badge.textContent = "Not connected";
        openBtn.textContent = "Sign in once";
        if (clearBtn) clearBtn.hidden = true;
        if (note) note.textContent = "Sign in to Google once in a separate Chrome, Edge, or Brave window so sign-in-protected forms reuse your session automatically. Your personal browser profile and passwords are never touched.";
      }
    } catch {
      badge.className = "auto-badge";
      badge.textContent = "Unavailable";
    }
  }

  function bindEvents() {
    $("auto-urls-input")?.addEventListener("input", renderPreview);

    $("auto-clear-btn")?.addEventListener("click", () => {
      $("auto-urls-input").value = "";
      renderPreview();
      setMsg("");
    });

    $("auto-file-import")?.addEventListener("change", async (e) => {
      const f = e.target.files?.[0];
      if (!f) return;
      const text = await f.text();
      const ta = $("auto-urls-input");
      const matches = text.match(/https?:\/\/[^\s,"'<>]+/gi) || [];
      if (!matches.length) {
        setMsg("No HTTP/HTTPS URLs found in the imported file.", "error");
        return;
      }
      ta.value = (ta.value.trim() ? ta.value.trim() + "\n" : "") + matches.join("\n");
      renderPreview();
      setMsg(`Imported ${matches.length} link(s) from ${f.name}.`, "success");
      e.target.value = "";
    });

    $("auto-start-btn")?.addEventListener("click", async () => {
      const { valid } = parseInputUrls();
      if (!valid.length) {
        setMsg("Enter at least one valid HTTP/HTTPS job application URL.", "error");
        return;
      }
      const btn = $("auto-start-btn");
      btn.disabled = true;
      setMsg("Enqueuing and starting automated execution…");
      try {
        const res = await api().post("/automation/batch", {
          urls: valid.slice(0, 25),
          start_immediately: true,
        });
        dismissedLiveIds.clear();
        liveItemId = null;
        clearLiveAdvance();
        revokeLiveShot();
        setMsg(
          `Queued ${res.accepted_count} link(s). Skipped ${res.skipped_duplicates.length} duplicate(s), rejected ${res.rejected.length}.`,
          "success"
        );
        $("auto-urls-input").value = "";
        renderPreview();
        await loadQueue();
      } catch (err) {
        setMsg(err?.message || "Failed to enqueue batch.", "error");
      } finally {
        btn.disabled = false;
      }
    });

    $("auto-submit-toggle")?.addEventListener("change", async (e) => {
      try {
        await api().patch("/automation/settings", { auto_submit_enabled: e.target.checked });
        setMsg(
          e.target.checked
            ? "Auto-submit authorized for fully filled, verified forms."
            : "Auto-submit disabled. Runs will pause at Ready to submit.",
          "success"
        );
      } catch (err) {
        e.target.checked = !e.target.checked;
        setMsg(err?.message || "Could not update auto-submit setting.", "error");
      }
    });

    $("auto-concurrency-select")?.addEventListener("change", async (e) => {
      try {
        await api().patch("/automation/settings", { max_concurrency: Number(e.target.value) });
        setMsg(`Concurrency set to ${e.target.value} parallel browser(s).`, "success");
      } catch (err) {
        setMsg(err?.message || "Could not update concurrency.", "error");
      }
    });

    $("auto-pause-btn")?.addEventListener("click", async () => {
      try {
        const isPaused = Boolean(lastQueue.settings?.is_paused);
        await api().post(isPaused ? "/automation/resume" : "/automation/pause", {});
        setMsg(isPaused ? "Automation queue resumed." : "Automation queue paused.", "success");
        await loadQueue();
      } catch (err) {
        setMsg(err?.message || "Could not toggle pause state.", "error");
      }
    });

    $("auto-process-now-btn")?.addEventListener("click", async () => {
      try {
        await api().post("/automation/process-now", {});
        setMsg("Processing queued items…", "success");
        await loadQueue();
      } catch (err) {
        setMsg(err?.message || "Could not start queue processing.", "error");
      }
    });

    $("auto-refresh-btn")?.addEventListener("click", () => {
      loadQueue();
      loadBrowserSessionStatus();
    });

    $("auto-session-open-btn")?.addEventListener("click", async () => {
      const btn = $("auto-session-open-btn");
      const sel = $("auto-browser-select");
      btn.disabled = true;
      try {
        const res = await api().post("/automation/browser-session/open", { browser: sel?.value || null });
        setMsg(res?.message || "Opened browser sign-in window.", "success");
        await loadBrowserSessionStatus();
      } catch (err) {
        setMsg(err?.message || "Could not launch sign-in browser.", "error");
      } finally {
        btn.disabled = false;
      }
    });

    $("auto-session-clear-btn")?.addEventListener("click", async () => {
      try {
        await api().del("/automation/browser-session");
        setMsg("Saved browser session cleared.", "success");
        await loadBrowserSessionStatus();
      } catch (err) {
        setMsg(err?.message || "Could not clear browser session.", "error");
      }
    });

    $("auto-kpi-strip")?.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-filter]");
      if (!btn) return;
      currentFilter = btn.dataset.filter;
      document.querySelectorAll("#auto-kpi-strip .auto-kpi").forEach((b) => b.classList.remove("is-active"));
      btn.classList.add("is-active");
      loadQueue();
    });

    $("auto-queue-tbody")?.addEventListener("click", async (e) => {
      const btn = e.target.closest("[data-act]");
      if (!btn) return;
      const id = Number(btn.dataset.id);
      const act = btn.dataset.act;
      const item = (lastQueue.items || []).find((x) => x.id === id);
      if (act === "details") return openDetailModal(id);
      if (act === "info" && item) return openInfoModal(item);
      if (act === "complete-review") {
        await api().post(`/automation/queue/${id}/complete-review`, {});
        setMsg("Manual review marked complete (not marked as submitted).", "success");
        return loadQueue();
      }
      if (act === "retry") {
        dismissedLiveIds.delete(id);
        clearLiveAdvance();
        revokeLiveShot();
        liveItemId = id;
        await api().post(`/automation/queue/${id}/retry`, {});
        setMsg("Item re-queued for execution.", "success");
        return loadQueue();
      }
      if (act === "cancel") {
        await api().post(`/automation/queue/${id}/cancel`, {});
        setMsg("Item cancelled.", "success");
        return loadQueue();
      }
      if (act === "delete" && item) {
        return openDeleteModal(item);
      }
    });

    $("auto-delete-confirm-btn")?.addEventListener("click", async () => {
      const btn = $("auto-delete-confirm-btn");
      const errEl = $("auto-delete-error");
      const id = Number(btn?.dataset.deleteId || 0);
      if (!id) return;
      btn.disabled = true;
      btn.textContent = "Deleting…";
      if (errEl) {
        errEl.hidden = true;
        errEl.textContent = "";
      }
      try {
        const res = await api().del(`/automation/queue/${id}`);
        if (liveItemId === id) {
          clearLiveAdvance();
          revokeLiveShot();
          liveItemId = null;
        }
        dismissedLiveIds.delete(id);
        closeModal("auto-delete-modal");
        setMsg(`Deleted "${res?.title || "job link"}" from the automation queue.`, "success");
        await loadQueue();
      } catch (err) {
        if (errEl) {
          errEl.textContent = err?.message || "Could not delete job link.";
          errEl.hidden = false;
        }
      } finally {
        btn.disabled = false;
        btn.textContent = "Delete job link";
      }
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape") {
        const delModal = $("auto-delete-modal");
        if (delModal && !delModal.hidden) closeModal("auto-delete-modal");
      }
    });

    $("auto-live-minimize")?.addEventListener("click", () => closeModal("auto-live-modal"));
    $("auto-live-close-btn")?.addEventListener("click", () => closeModal("auto-live-modal"));

    document.addEventListener("click", (e) => {
      const closeBtn = e.target.closest("[data-close-modal]");
      if (closeBtn) closeModal(closeBtn.dataset.closeModal);
      if (e.target.classList?.contains("auto-modal-backdrop")) {
        closeModal(e.target.id);
      }
    });
  }

  document.addEventListener("DOMContentLoaded", async () => {
    bindEvents();
    if (window.ApplyFlow?.auth?.ready) await window.ApplyFlow.auth.ready;
    await Promise.all([loadQueue(), loadBrowserSessionStatus()]);
  });
})();
