/**
 * ApplyFlow AI — Applications Unified Tracking, Queue, Transitions & Event History
 */
(function () {
  const TAB_STATUS_FILTER = {
    "All applications": null,
    "Active queue": ["queued", "processing", "requires_action"],
    "Requires action": ["requires_action"],
    Submitted: ["submitted"],
    Failed: ["failed"],
    Interview: ["interview"],
    Rejected: ["rejected"],
  };

  const VALID_TRANSITIONS = {
    draft: ["queued", "failed"],
    queued: ["processing", "requires_action", "submitted", "draft", "failed"],
    processing: ["requires_action", "submitted", "failed", "queued"],
    requires_action: ["queued", "processing", "submitted", "failed", "draft"],
    submitted: ["interview", "rejected"],
    failed: ["queued", "draft"],
    interview: ["rejected", "submitted"],
    rejected: [],
  };

  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const tabContainer = document.querySelector(".app-tabs");
    const statButtons = Array.from(document.querySelectorAll(".application-stats button[data-tab-target]"));
    const panelQueue = document.getElementById("panel-active-queue");
    const panelAction = document.getElementById("panel-requires-action");
    const panelAll = document.getElementById("panel-all-applications");
    const searchInput = document.getElementById("applications-search");
    const companyFilter = document.getElementById("app-filter-company");
    const sortSelect = document.getElementById("app-sort");
    const viewToggle = document.getElementById("app-view-toggle");
    const exportBtn = document.getElementById("app-export-btn");

    const kpiAll = document.getElementById("kpi-all");
    const kpiQueue = document.getElementById("kpi-queue");
    const kpiAction = document.getElementById("kpi-action");
    const kpiSubmitted = document.getElementById("kpi-submitted");
    const tabActionBadge = document.getElementById("tab-action-badge");

    const queueSummaryText = document.getElementById("queue-summary-text");
    const queueItemsContainer = document.getElementById("queue-items-container");
    const pauseAllBtn = document.getElementById("queue-pause-all-btn");
    const execRole = document.getElementById("exec-role");
    const execCompany = document.getElementById("exec-company");
    const execActions = document.getElementById("exec-actions");
    const execStages = document.getElementById("exec-stages");

    const PAGE_SIZE = 25;
    let appSummary = { total: 0, queue: 0, requires_action: 0, submitted: 0, counts_by_status: {}, companies: [] };
    let pagedApps = [];
    let appsTotal = 0;
    let appsOffset = 0;
    let currentTab = "Active queue";
    let listViewMode = "list";
    let selectedQueueAppId = null;

    let queuePagEl = document.getElementById("app-queue-pagination");
    if (!queuePagEl && queueItemsContainer?.parentElement) {
      queuePagEl = document.createElement("div");
      queuePagEl.id = "app-queue-pagination";
      queueItemsContainer.insertAdjacentElement("afterend", queuePagEl);
    }
    let listPagEl = document.getElementById("app-list-pagination");
    if (!listPagEl && panelAll?.parentElement) {
      listPagEl = document.createElement("div");
      listPagEl.id = "app-list-pagination";
      panelAll.insertAdjacentElement("afterend", listPagEl);
    }

    function _buildListQuery(offsetVal) {
      const params = new URLSearchParams();
      const sort = sortSelect?.value || "newest";
      params.set("sort", sort);
      params.set("limit", String(PAGE_SIZE));
      params.set("offset", String(offsetVal));
      const statuses = TAB_STATUS_FILTER[currentTab];
      if (statuses && statuses.length === 1) {
        params.set("status", statuses[0]);
      } else if (currentTab === "Active queue") {
        params.set("status", "active_queue");
      }
      const term = (searchInput?.value || "").trim();
      const comp = (companyFilter?.value || "").trim();
      if (term) params.set("search", term);
      if (comp) params.set("company", comp);
      return params.toString();
    }

    let listRequest = 0;
    async function loadApplications(resetPage = false) {
      const request = ++listRequest;
      panelAll?.setAttribute("aria-busy", "true");
      if (resetPage) {
        appsOffset = 0;
      }
      try {
        const [summaryRes, listRes] = await Promise.all([
          api.get("/applications/summary"),
          api.getWithMeta(`/applications/?${_buildListQuery(appsOffset)}`),
        ]);
        if (request !== listRequest) return;
        if (summaryRes && typeof summaryRes === "object") {
          appSummary = summaryRes;
        }
        pagedApps = listRes.data;
        appsTotal = listRes.total;
        if (appsTotal > 0 && pagedApps.length === 0 && appsOffset > 0) {
          appsOffset = Math.max(0, Math.floor((appsTotal - 1) / PAGE_SIZE) * PAGE_SIZE);
          return loadApplications(false);
        }
        window.ApplyFlow.state.setState({ applications: pagedApps });
        populateCompanyFilter();
        updateKpis();
        renderActivePanel();
      } catch (err) {
        if (request !== listRequest) return;
        window.ApplyFlow.notify("Load failed", err.message || "Could not load applications."); 
      } finally {
        if (request === listRequest) panelAll?.removeAttribute("aria-busy");
      }
    }

    function populateCompanyFilter() {
      if (!companyFilter) return;
      const currentVal = companyFilter.value;
      const companies = Array.isArray(appSummary.companies) ? appSummary.companies : [];
      companyFilter.innerHTML = `<option value="">All companies</option>${companies
        .map((c) => `<option value="${utils.escapeHtml(c)}" ${c === currentVal ? "selected" : ""}>${utils.escapeHtml(c)}</option>`)
        .join("")}`;
    }

    function updateKpis() {
      const totalCount = Number(appSummary.total || 0);
      const queueCount = Number(appSummary.queue || 0);
      const actionCount = Number(appSummary.requires_action || 0);
      const submittedCount = Number(appSummary.submitted || 0);
      if (kpiAll) kpiAll.textContent = String(totalCount);
      if (kpiQueue) kpiQueue.textContent = String(queueCount);
      if (kpiAction) kpiAction.textContent = String(actionCount);
      if (kpiSubmitted) kpiSubmitted.textContent = String(submittedCount);
      if (tabActionBadge) tabActionBadge.textContent = String(actionCount);
    }

    async function collectApplications(query, project) {
      const params = new URLSearchParams(query);
      const rows = new Map();
      params.set("limit", "100");
      let expected;
      for (let offset = 0; ; offset += 100) {
        params.set("offset", String(offset));
        const { data, total } = await api.getWithMeta(`/applications/?${params}`);
        expected ??= total;
        for (const app of data) rows.set(app.id, project(app));
        if (expected !== total || rows.size !== Math.min(offset + 100, total)) {
          throw new Error("Applications changed during loading. Refresh and try again.");
        }
        if (rows.size === total) return [...rows.values()];
      }
    }

    async function performTransition(app, targetStatus, extra = {}) {
      if (targetStatus === "submitted" && !extra.submission_verified) {
        utils.openModal({
          title: "Verify portal submission",
          subtitle: `${app.title || "Role"} · ${app.company || ""}`,
          confirmText: "Confirm verified submission",
          bodyHtml: `
            <p class="text">Only mark an application as <strong>Submitted</strong> after you have confirmed receipt on the employer portal.</p>
            <label class="check-label" style="margin-top:12px;">
              <input type="checkbox" id="verify-sub-check" />
              I confirm this application was actually submitted and verified on the employer portal.
            </label>
          `,
          onConfirm: async (backdrop) => {
            if (!backdrop.querySelector("#verify-sub-check").checked) {
              throw new Error("Check the verification box to confirm submission.");
            }
            await api.post(`/applications/${app.id}/transition`, {
              status: "submitted",
              submission_verified: true,
              execution_log: "Submission verified by user",
            });
            await loadApplications();
            window.ApplyFlow.notify("Submitted", "Application marked as verified submission.");
          },
        });
        return;
      }

      await api.post(`/applications/${app.id}/transition`, {
        status: targetStatus,
        current_stage: extra.current_stage || targetStatus.replace(/_/g, " "),
        execution_log: extra.execution_log || `Status changed to ${targetStatus}`,
        requires_action_reason: extra.requires_action_reason || null,
        submission_verified: Boolean(extra.submission_verified),
      });
      await loadApplications();
      window.ApplyFlow.notify("Status updated", `Application moved to ${targetStatus.replace(/_/g, " ")}.`);
    }

    function openApplicationModal(app) {
      const transitions = VALID_TRANSITIONS[app.status] || [];
      const events = app.events || [];
      const answersText = app.answers?.why_company || "";

      utils.openModal({
        title: `${app.title || "Application"} · ${app.company || "Unknown"}`,
        subtitle: `Record #${app.id} (Attempt #${app.attempt_number || 1}) · Created ${utils.formatDateTime(app.created_at)}`,
        cancelText: "Close",
        hideConfirm: true,
        bodyHtml: `
          <div class="af-form-stack">
            <div style="display:flex;justify-content:space-between;align-items:center;">
              <span>Current status: ${utils.statusBadge(app.status)}</span>
              ${(() => { const safeUrl = utils.safeHttpHref(app.job_url); return safeUrl ? `<a class="inline-link" href="${safeUrl}" target="_blank" rel="noopener noreferrer">Open job URL</a>` : ""; })()}
            </div>
            ${app.requires_action_reason ? `<div class="af-inline-alert" data-type="warning">${utils.escapeHtml(app.requires_action_reason)}</div>` : ""}
            ${answersText ? `<div><strong>Saved answer</strong><p class="text text--small">${utils.escapeHtml(answersText)}</p></div>` : ""}
            <div style="border-top:1px solid var(--border);padding-top:12px;margin-top:4px;">
              <strong>Planning &amp; follow-up</strong>
              <div class="af-form-stack" style="margin-top:8px;">
                <label>Interview date &amp; time
                  <div style="display:flex;gap:8px;align-items:center;">
                    <input id="app-interview-input" type="datetime-local" value="${utils.escapeHtml(utils.toDatetimeLocalValue(app.interview_at))}" style="flex:1;" />
                    <button type="button" class="button button--secondary" id="app-interview-clear">Clear</button>
                  </div>
                </label>
                <label>Follow-up date &amp; time
                  <div style="display:flex;gap:8px;align-items:center;">
                    <input id="app-followup-input" type="datetime-local" value="${utils.escapeHtml(utils.toDatetimeLocalValue(app.follow_up_at))}" style="flex:1;" />
                    <button type="button" class="button button--secondary" id="app-followup-clear">Clear</button>
                  </div>
                </label>
                <label>Personal notes
                  <textarea id="app-notes-input" rows="3" maxlength="5000" placeholder="Interview prep, recruiter contacts, follow-up talking points...">${utils.escapeHtml(app.notes || "")}</textarea>
                </label>
                <div style="display:flex;justify-content:flex-end;">
                  <button type="button" class="button button--primary" id="app-save-planning-btn">Save planning</button>
                </div>
              </div>
            </div>
            <div>
              <strong>Execution event history (${events.length})</strong>
              <div class="af-item-list">
                ${
                  events.length
                    ? events
                        .map(
                          (ev) => `
                        <div class="af-item-row">
                          <div>
                            <strong>${utils.escapeHtml(ev.event_type)}</strong>
                            <p class="text text--small">${utils.escapeHtml(ev.message || ev.stage || "")}</p>
                          </div>
                          <span class="text text--small">${utils.escapeHtml(utils.formatDateTime(ev.created_at))}</span>
                        </div>
                      `
                        )
                        .join("")
                    : `<p class="text text--small">No recorded events yet.</p>`
                }
              </div>
            </div>
            ${
              transitions.length
                ? `<div><strong>Update status</strong><div style="display:flex;gap:8px;flex-wrap:wrap;margin-top:8px;" id="modal-transition-btns">
                    ${transitions
                      .map(
                        (st) =>
                          `<button type="button" class="button button--secondary" data-target-status="${st}">Move to ${utils.escapeHtml(st.replace(/_/g, " "))}</button>`
                      )
                      .join("")}
                   </div></div>`
                : ""
            }
            ${
              app.job_id
                ? `<a class="button button--secondary" href="${utils.pageUrl(`/interview-prep?job_id=${app.job_id}&app_id=${app.id}`)}">Prepare interview</a>`
                : ""
            }
            ${
              app.status === "draft"
                ? `<a class="button button--primary" href="${utils.pageUrl(`/application-review?app_id=${app.id}`)}">Continue in Application Review</a>`
                : ""
            }
            <div style="border-top:1px solid var(--border);padding-top:12px;margin-top:4px;display:flex;justify-content:flex-end;">
              <button type="button" class="button button--ghost" style="color:var(--danger);" id="modal-delete-app-btn">Delete application</button>
            </div>
          </div>
        `,
        onRender: (backdrop, close) => {
          backdrop.querySelectorAll("button[data-target-status]").forEach((btn) => {
            btn.addEventListener("click", async () => {
              const target = btn.dataset.targetStatus;
              close();
              try {
                await performTransition(app, target);
              } catch (err) {
                window.ApplyFlow.notify("Transition blocked", err.message);
              }
            });
          });
          backdrop.querySelector("#app-interview-clear")?.addEventListener("click", () => {
            const el = backdrop.querySelector("#app-interview-input");
            if (el) el.value = "";
          });
          backdrop.querySelector("#app-followup-clear")?.addEventListener("click", () => {
            const el = backdrop.querySelector("#app-followup-input");
            if (el) el.value = "";
          });
          backdrop.querySelector("#app-save-planning-btn")?.addEventListener("click", async () => {
            const saveBtn = backdrop.querySelector("#app-save-planning-btn");
            const interview_at = utils.fromDatetimeLocalValue(backdrop.querySelector("#app-interview-input")?.value || "");
            const follow_up_at = utils.fromDatetimeLocalValue(backdrop.querySelector("#app-followup-input")?.value || "");
            const notes = backdrop.querySelector("#app-notes-input")?.value.trim() || null;
            utils.setButtonLoading(saveBtn, true, "Saving…");
            try {
              const updated = await api.patch(`/applications/${app.id}`, {
                interview_at,
                follow_up_at,
                notes,
              });
              app.interview_at = updated.interview_at;
              app.follow_up_at = updated.follow_up_at;
              app.notes = updated.notes;
              await loadApplications();
              if (window.ApplyFlow?.syncNotificationDot) window.ApplyFlow.syncNotificationDot();
              window.ApplyFlow.notify("Planning saved", "Updated interview, follow-up, and notes.");
            } catch (err) {
              window.ApplyFlow.notify("Save failed", err.message || "Could not save planning details.");
            } finally {
              utils.setButtonLoading(saveBtn, false);
            }
          });
          backdrop.querySelector("#modal-delete-app-btn")?.addEventListener("click", () => {
            close();
            utils.openModal({
              title: "Delete application record",
              subtitle: `${app.title || "Application"} · ${app.company || "Unknown"}`,
              confirmText: "Delete",
              danger: true,
              bodyHtml: `<p class="text">Permanently delete application record <strong>#${app.id}</strong> and its event history? Your saved job and resume will remain untouched.</p>`,
              onConfirm: async () => {
                await api.request(`/applications/${app.id}`, { method: "DELETE" });
                await loadApplications();
                if (window.ApplyFlow?.syncNotificationDot) window.ApplyFlow.syncNotificationDot();
                window.ApplyFlow.notify("Deleted", `Application #${app.id} removed.`);
              },
            });
          });
        },
      });
    }

    function renderQueuePanel() {
      const queuedApps = pagedApps;
      if (queueSummaryText) {
        const cbs = appSummary.counts_by_status || {};
        const proc = Number(cbs.processing || 0);
        const paused = Number(cbs.requires_action || 0);
        const wait = Number(cbs.queued || 0);
        queueSummaryText.textContent = `${proc} processing · ${paused} requires action · ${wait} queued`;
      }

      if (!queueItemsContainer) return;
      if (!queuedApps.length) {
        if (queuePagEl) queuePagEl.hidden = true;
        queueItemsContainer.innerHTML = `
          <div class="af-empty-state">
            <strong>Active queue is empty</strong>
            <p>Approve an application in Application Review to queue it here.</p>
            <a class="button button--secondary" href="${utils.pageUrl("/application-review")}">Open Application Review</a>
          </div>
        `;
        if (execRole) execRole.textContent = "No active queue items";
        if (execCompany) execCompany.textContent = "—";
        if (execActions) execActions.innerHTML = "";
        if (execStages) execStages.innerHTML = "";
        return;
      }

      if (!queuedApps.some((a) => a.id === selectedQueueAppId)) {
        selectedQueueAppId = queuedApps[0].id;
      }

      queueItemsContainer.innerHTML = queuedApps
        .map((a) => {
          const isSel = a.id === selectedQueueAppId;
          const pct = a.status === "processing" ? 65 : a.status === "requires_action" ? 50 : 20;
          return `
            <button type="button" class="queue-item ${isSel ? "is-selected" : ""}" data-app-id="${a.id}">
              <span class="company-logo">${utils.escapeHtml(utils.initials(a.company, "JB"))}</span>
              <div class="queue-item__main">
                <div><strong>${utils.escapeHtml(a.title || "Untitled role")}</strong><small>${utils.escapeHtml(a.company || "Company")}</small></div>
                ${utils.statusBadge(a.status)}
                <div class="progress-wrap">
                  <div class="progress-label"><span>${utils.escapeHtml(a.current_stage || a.status)}</span><strong>${pct}%</strong></div>
                  <div class="progress"><span style="width: ${pct}%"></span></div>
                </div>
              </div>
            </button>
          `;
        })
        .join("");

      queueItemsContainer.querySelectorAll(".queue-item[data-app-id]").forEach((btn) => {
        btn.addEventListener("click", () => {
          selectedQueueAppId = Number(btn.dataset.appId);
          renderQueuePanel();
        });
      });
      utils.renderPaginationBar(queuePagEl, {
        total: appsTotal,
        limit: PAGE_SIZE,
        offset: appsOffset,
        label: "queue items",
        onPageChange: (nextOffset) => {
          appsOffset = nextOffset;
          loadApplications(false);
        },
      });

      const selected = queuedApps.find((a) => a.id === selectedQueueAppId) || queuedApps[0];
      if (execRole) execRole.textContent = selected.title || "Untitled role";
      if (execCompany) execCompany.textContent = `${selected.company || "Company"} · Application #${selected.id}`;
      if (execActions) {
        const buttons = [];
        if (selected.status === "queued") {
          buttons.push(`<button type="button" class="button button--secondary" id="exec-process-btn">Mark processing</button>`);
        }
        if (selected.status !== "requires_action") {
          buttons.push(`<button type="button" class="button button--secondary" id="exec-pause-btn">Pause (Require action)</button>`);
        } else {
          buttons.push(`<button type="button" class="button button--primary" id="exec-resume-btn">Resume queue</button>`);
        }
        buttons.push(`<button type="button" class="button button--secondary" id="exec-external-assist-btn">External assist</button>`);
        buttons.push(`<button type="button" class="button button--secondary" id="exec-verify-submit-btn">Verify submitted</button>`);
        buttons.push(`<button type="button" class="button button--ghost" id="exec-details-btn">Full history</button>`);
        execActions.innerHTML = buttons.join("");

        document.getElementById("exec-process-btn")?.addEventListener("click", () =>
          performTransition(selected, "processing", { current_stage: "Processing application" })
        );
        document.getElementById("exec-pause-btn")?.addEventListener("click", () =>
          performTransition(selected, "requires_action", { requires_action_reason: "Paused by user for manual review" })
        );
        document.getElementById("exec-resume-btn")?.addEventListener("click", () =>
          performTransition(selected, "queued", { current_stage: "Resumed to queue" })
        );
        document.getElementById("exec-external-assist-btn")?.addEventListener("click", () =>
          openExternalAssistModal(selected)
        );
        document.getElementById("exec-verify-submit-btn")?.addEventListener("click", () =>
          performTransition(selected, "submitted")
        );
        document.getElementById("exec-details-btn")?.addEventListener("click", () => openApplicationModal(selected));
      }

      async function openExternalAssistModal(app) {
        const { backdrop } = utils.openModal({
          title: `External application assistance — ${app.title || `Application #${app.id}`}`,
          subtitle: app.company || "Career site handoff",
          cancelText: "Close",
          hideConfirm: true,
          bodyHtml: `<div id="ext-assist-body" class="af-form-stack"><p class="text text--small">Inspecting external career site safety &amp; preparing safe profile values…</p></div>`,
        });
        const bodyEl = backdrop.querySelector("#ext-assist-body");
        try {
          const data = await api.get(`/applications/${app.id}/external-assist`);
          const preview = data.autofill_preview || {};
          const safeUrl = data.final_url && utils.isValidHttpUrl(data.final_url) ? utils.escapeHtml(data.final_url) : null;
          const statusCls = data.url_status === "valid" ? "badge--success" : data.url_status === "invalid" ? "badge--danger" : "badge--warning";
          const fieldRows = [
            ["Full name", preview.full_name],
            ["Email", preview.email],
            ["Location", preview.location],
            ["Work authorization", preview.work_authorization],
            ["Selected resume", preview.selected_resume?.name],
            ["LinkedIn", preview.linkedin_url],
            ["GitHub", preview.github_url],
          ].filter(([, v]) => v);
          bodyEl.innerHTML = `
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              <span class="badge badge--info"><span class="badge__dot"></span>${utils.escapeHtml(data.platform || "External site")}</span>
              <span class="badge ${statusCls}"><span class="badge__dot"></span>${utils.escapeHtml(data.url_status || "unknown")}</span>
              ${data.login_required ? `<span class="badge badge--warning">Login required on external site</span>` : ""}
              ${data.captcha_required ? `<span class="badge badge--warning">Verification / CAPTCHA required</span>` : ""}
            </div>
            <div class="af-inline-alert" data-type="${data.url_status === "invalid" ? "error" : data.url_status === "valid" ? "info" : "warning"}">${utils.escapeHtml(data.guidance || "")}</div>
            <p class="text text--small" style="margin:0;"><strong>Privacy guarantee:</strong> ApplyFlow AI never asks for, stores, or submits your external website password, and never submits applications automatically.</p>
            <div style="border:1px solid var(--border);border-radius:10px;padding:12px;background:var(--bg);">
              <strong style="font-size:12.5px;">Prepared profile &amp; resume values</strong>
              <div style="margin-top:8px;display:grid;gap:6px;font-size:12.5px;">
                ${fieldRows.length ? fieldRows.map(([k, v]) => `<div style="display:flex;justify-content:space-between;gap:12px;"><span class="text--muted">${utils.escapeHtml(k)}</span><strong style="text-align:right;overflow-wrap:anywhere;">${utils.escapeHtml(String(v))}</strong></div>`).join("") : `<span class="text text--small">Complete your Career Profile and select a resume to prepare autofill details.</span>`}
              </div>
            </div>
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              ${safeUrl ? `<a class="button button--primary" id="ext-open-site-btn" href="${safeUrl}" target="_blank" rel="noopener noreferrer">Open original career site</a>` : ""}
              <button type="button" class="button button--secondary" id="ext-mark-login-btn">Mark login required</button>
              <button type="button" class="button button--secondary" id="ext-mark-prepared-btn">Mark form prepared</button>
            </div>
            <div style="border-top:1px solid var(--border);padding-top:12px;display:grid;gap:8px;">
              <label style="display:flex;gap:10px;align-items:flex-start;font-size:12.5px;text-align:left;cursor:pointer;">
                <input type="checkbox" id="ext-manual-confirm-chk" style="width:auto;min-height:0;margin-top:3px;flex-shrink:0;accent-color:var(--brand);" />
                <span>I confirm I manually submitted this application on the employer website (recorded as <strong>Submitted — user reported</strong>, distinct from verified confirmation).</span>
              </label>
              <div>
                <button type="button" class="button button--primary" id="ext-mark-manual-submitted-btn" disabled>Record manual submission</button>
              </div>
            </div>
          `;
          const chk = bodyEl.querySelector("#ext-manual-confirm-chk");
          const manBtn = bodyEl.querySelector("#ext-mark-manual-submitted-btn");
          chk?.addEventListener("change", () => { if (manBtn) manBtn.disabled = !chk.checked; });
          bodyEl.querySelector("#ext-open-site-btn")?.addEventListener("click", async () => {
            try { await api.post(`/applications/${app.id}/external-event`, { stage: "external_opened" }); await loadApplications(); } catch {}
          });
          bodyEl.querySelector("#ext-mark-login-btn")?.addEventListener("click", async () => {
            try { await api.post(`/applications/${app.id}/external-event`, { stage: "login_required" }); window.ApplyFlow.notify("Updated", "Marked as login required on employer site."); await loadApplications(); } catch (err) { window.ApplyFlow.notify("Error", err.message); }
          });
          bodyEl.querySelector("#ext-mark-prepared-btn")?.addEventListener("click", async () => {
            try { await api.post(`/applications/${app.id}/external-event`, { stage: "form_prepared" }); window.ApplyFlow.notify("Updated", "Marked as form prepared."); await loadApplications(); } catch (err) { window.ApplyFlow.notify("Error", err.message); }
          });
          manBtn?.addEventListener("click", async () => {
            if (!chk?.checked) return;
            try {
              await api.post(`/applications/${app.id}/external-event`, { stage: "submitted_user_reported", user_confirmed: true });
              window.ApplyFlow.notify("Recorded", "Marked as Submitted — user reported.");
              backdrop.querySelector(".af-modal__close")?.click();
              await loadApplications();
            } catch (err) {
              window.ApplyFlow.notify("Error", err.message);
            }
          });
        } catch (err) {
          bodyEl.innerHTML = `<div class="af-inline-alert" data-type="error">${utils.escapeHtml(err.message || "Could not load external assistance.")}</div>`;
        }
      }

      if (execStages) {
        const events = selected.events || [];
        if (!events.length) {
          execStages.innerHTML = `<div class="active"><span>1</span><div><strong>${utils.escapeHtml(selected.current_stage || "Queued")}</strong><small>${utils.escapeHtml(selected.status)}</small></div><span class="pulse"></span></div>`;
        } else {
          execStages.innerHTML = events
            .map((ev, idx) => {
              const isLast = idx === events.length - 1;
              return `
                <div class="${isLast ? "active" : "complete"}">
                  <span>${isLast ? idx + 1 : "✓"}</span>
                  <div><strong>${utils.escapeHtml(ev.stage || ev.event_type)}</strong><small>${utils.escapeHtml(ev.message || "")} · ${utils.escapeHtml(utils.formatRelativeTime(ev.created_at))}</small></div>
                  ${isLast ? '<span class="pulse"></span>' : ""}
                </div>
              `;
            })
            .join("");
        }
      }
    }

    function renderRequiresActionPanel() {
      if (!panelAction) return;
      const items = pagedApps;
      if (!items.length) {
        panelAction.innerHTML = `
          <div class="af-empty-state">
            <strong>No applications require action</strong>
            <p>Items paused for CAPTCHA, OTP, sign-in, or manual verification appear here.</p>
          </div>
        `;
        return;
      }

      panelAction.innerHTML = items
        .map(
          (a) => `
          <div class="action-card">
            <span class="company-logo">${utils.escapeHtml(utils.initials(a.company, "JB"))}</span>
            <div>
              <div class="action-card__title">
                <div><strong>${utils.escapeHtml(a.title || "Untitled role")}</strong><p class="text text--small">${utils.escapeHtml(a.company || "Company")} · ${utils.escapeHtml(a.current_stage || "Paused")}</p></div>
                ${utils.statusBadge(a.status)}
              </div>
              <div class="action-reason">
                <svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3 2 21h20z" /><path d="M12 9v5M12 18h.01" /></svg>
                <div><strong>Action required</strong><p class="text">${utils.escapeHtml(a.requires_action_reason || "Manual confirmation or portal sign-in required before proceeding.")}</p></div>
              </div>
              <div class="action-footer">
                <span>Updated ${utils.escapeHtml(utils.formatRelativeTime(a.updated_at || a.created_at))}</span>
                <div>
                  <button type="button" class="button button--secondary" data-act="details" data-id="${a.id}">View details</button>
                  <button type="button" class="button button--primary" data-act="resolve" data-id="${a.id}">Resume queue</button>
                </div>
              </div>
            </div>
          </div>
        `
        )
        .join("");

      panelAction.querySelectorAll("button[data-act]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const app = items.find((x) => x.id === Number(btn.dataset.id));
          if (!app) return;
          if (btn.dataset.act === "details") {
            openApplicationModal(app);
          } else {
            try {
              await performTransition(app, "queued", { current_stage: "Action resolved, queued" });
            } catch (err) {
              window.ApplyFlow.notify("Error", err.message);
            }
          }
        });
      });
    }

    function renderListPanel(tabKey) {
      if (!panelAll) return;
      const items = pagedApps;
      if (!items.length) {
        panelAll.innerHTML = `
          <div class="af-empty-state" style="margin:12px;">
            <strong>No applications in "${utils.escapeHtml(tabKey)}"</strong>
            <p>Records matching this status and your current filters will appear here.</p>
          </div>
        `;
        utils.renderPaginationBar(listPagEl, { total: 0, limit: PAGE_SIZE, offset: 0, label: "applications" });
        return;
      }

      panelAll.innerHTML = items
        .map((a) => {
          const when = utils.formatRelativeTime(a.submitted_at || a.updated_at || a.created_at);
          const planHint = a.interview_at
            ? ` · Interview ${utils.formatDateTime(a.interview_at)}`
            : a.follow_up_at
              ? ` · Follow-up ${utils.formatDateTime(a.follow_up_at)}`
              : "";
          return `
            <button type="button" class="app-row" data-app-row-id="${a.id}">
              <span class="company-logo">${utils.escapeHtml(utils.initials(a.company, "JB"))}</span>
              <span class="app-row__main"><strong>${utils.escapeHtml(a.title || "Untitled role")}</strong><small>${utils.escapeHtml((a.company || "Company") + planHint)}</small></span>
              ${utils.statusBadge(a.status)}
              <span class="fit-score"><b>#${a.attempt_number || 1}</b><small>Attempt</small></span>
              <span class="app-date">${utils.escapeHtml(when)}</span>
              <svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5" cy="12" r="1" /><circle cx="12" cy="12" r="1" /><circle cx="19" cy="12" r="1" /></svg>
            </button>
          `;
        })
        .join("");

      panelAll.querySelectorAll(".app-row[data-app-row-id]").forEach((row) => {
        row.addEventListener("click", () => {
          const app = items.find((x) => x.id === Number(row.dataset.appRowId));
          if (app) openApplicationModal(app);
        });
      });
    }

    function renderListPagination() {
      utils.renderPaginationBar(listPagEl, {
        total: appsTotal,
        limit: PAGE_SIZE,
        offset: appsOffset,
        label: "applications",
        onPageChange: (nextOffset) => {
          appsOffset = nextOffset;
          loadApplications(false);
        },
      });
    }

    function renderBoardPanel(items) {
      if (!panelAll) return;
      const cols = [
        { key: "prep", title: "Draft & Queued", statuses: ["draft", "queued", "processing"] },
        { key: "action", title: "Needs Action", statuses: ["requires_action"] },
        { key: "submitted", title: "Submitted", statuses: ["submitted"] },
        { key: "interview", title: "Interview / Closed", statuses: ["interview", "rejected", "failed"] },
      ];
      panelAll.classList.remove("app-list");
      panelAll.classList.add("app-board");
      panelAll.innerHTML = cols
        .map((col) => {
          const cards = items.filter((a) => col.statuses.includes(a.status));
          return `
            <div class="app-board__col">
              <div class="app-board__head"><span>${utils.escapeHtml(col.title)}</span><span>${cards.length}</span></div>
              ${cards.length
                ? cards
                    .map(
                      (a) => `
                      <button type="button" class="app-board__card" data-app-row-id="${a.id}">
                        <strong>${utils.escapeHtml(a.title || "Untitled role")}</strong>
                        <small>${utils.escapeHtml(a.company || "Company")}</small>
                        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:4px;">${utils.statusBadge(a.status)}</div>
                      </button>`
                    )
                    .join("")
                : `<div class="text text--small" style="padding:10px 4px;text-align:center;">None</div>`}
            </div>`;
        })
        .join("");

      panelAll.querySelectorAll("[data-app-row-id]").forEach((card) => {
        card.addEventListener("click", () => {
          const app = items.find((x) => x.id === Number(card.dataset.appRowId));
          if (app) openApplicationModal(app);
        });
      });
    }

    function renderActivePanel() {
      if (!panelQueue || !panelAction || !panelAll) return;
      panelQueue.hidden = currentTab !== "Active queue";
      panelAction.hidden = currentTab !== "Requires action";
      panelAll.hidden = currentTab === "Active queue" || currentTab === "Requires action";
      if (viewToggle) viewToggle.hidden = currentTab !== "All applications";
      if (listPagEl) listPagEl.hidden = currentTab === "Active queue";
      if (queuePagEl) queuePagEl.hidden = panelQueue.hidden;

      if (currentTab === "Active queue") {
        renderQueuePanel();
      } else if (currentTab === "Requires action") {
        renderRequiresActionPanel();
        renderListPagination();
      } else if (currentTab === "All applications" && listViewMode === "board") {
        renderBoardPanel(pagedApps);
        renderListPagination();
      } else {
        panelAll.classList.remove("app-board");
        panelAll.classList.add("app-list");
        renderListPanel(currentTab);
        renderListPagination();
      }
    }

    viewToggle?.querySelectorAll("button[data-view-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        listViewMode = btn.dataset.viewMode || "list";
        viewToggle.querySelectorAll("button[data-view-mode]").forEach((b) => {
          const active = b.dataset.viewMode === listViewMode;
          b.classList.toggle("is-active", active);
          b.setAttribute("aria-pressed", active ? "true" : "false");
        });
        renderActivePanel();
      });
    });

    function showPanel(tabKey) {
      currentTab = tabKey;
      statButtons.forEach((btn) => {
        btn.classList.toggle("is-active", btn.getAttribute("data-tab-target") === tabKey);
      });
      tabContainer?.querySelectorAll("button[data-tab-target]").forEach((btn) => {
        const isActive = btn.getAttribute("data-tab-target") === tabKey;
        btn.classList.toggle("is-active", isActive);
        btn.setAttribute("aria-selected", isActive ? "true" : "false");
      });
      return loadApplications(true);
    }

    tabContainer?.querySelectorAll("button[data-tab-target]").forEach((btn) => {
      btn.addEventListener("click", () => showPanel(btn.getAttribute("data-tab-target")));
    });
    statButtons.forEach((btn) => {
      btn.addEventListener("click", () => showPanel(btn.getAttribute("data-tab-target")));
    });

    let appSearchTimer = null;
    searchInput?.addEventListener("input", () => {
      clearTimeout(appSearchTimer);
      appSearchTimer = setTimeout(() => loadApplications(true), 220);
    });
    companyFilter?.addEventListener("change", () => loadApplications(true));
    sortSelect?.addEventListener("change", () => loadApplications(true));

    pauseAllBtn?.addEventListener("click", () => {
      utils.openModal({
        title: "Pause the entire queue?",
        bodyHtml: "<p>All queued and processing applications will move to Requires action, including those outside this page and search.</p>",
        confirmText: "Pause all",
        onConfirm: async () => {
          const targets = await collectApplications("status=active_queue", app =>
            ["queued", "processing"].includes(app.status) ? app.id : null);
          let paused = 0;
          try {
            for (const id of targets.filter(Boolean)) {
              await api.post(`/applications/${id}/transition`, {
                status: "requires_action", requires_action_reason: "Queue paused by user",
              });
              paused++;
            }
            window.ApplyFlow.notify("Queue updated", `Paused ${paused} application(s).`);
          } catch (err) {
            throw new Error(`Paused ${paused} before the update stopped. ${err.message}`);
          } finally {
            await loadApplications();
          }
        },
      });
    });

    exportBtn?.addEventListener("click", async () => {
      utils.setButtonLoading(exportBtn, true, "Exporting...");
      try {
        const rows = await collectApplications(_buildListQuery(0), a => [
          a.id, a.company, a.title, a.status, a.current_stage, a.created_at, a.submitted_at, a.job_url,
        ]);
        const csvRows = [
          ["ID", "Company", "Title", "Status", "Stage", "Created At", "Submitted At", "URL"],
          ...rows,
        ];
        const quote = value => {
          const text = String(value ?? "");
          const safe = /^\s*[=+@-]/.test(text) ? "'" + text : text;
          return '"' + safe.replace(/"/g, '""') + '"';
        };
        const csv = csvRows.map(row => row.map(quote).join(",")).join("\r\n");
        const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
        const url = URL.createObjectURL(blob);
        const link = document.createElement("a");
        link.href = url;
        link.download = "applyflow-applications.csv";
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (err) {
        window.ApplyFlow.notify("Export failed", err.message);
      } finally {
        utils.setButtonLoading(exportBtn, false);
      }
    });

    const params = new URLSearchParams(window.location.search);
    const qTab = (params.get("tab") || "").toLowerCase();
    const tabLookup = {
      "requires-action": "Requires action",
      all: "All applications",
      "all-applications": "All applications",
      submitted: "Submitted",
      failed: "Failed",
      interview: "Interview",
      rejected: "Rejected",
      "active-queue": "Active queue",
    };
    currentTab = tabLookup[qTab] || "Active queue";

    await showPanel(currentTab);

    const appIdParam = Number(params.get("app_id"));
    if (appIdParam) {
      try {
        const target = pagedApps.find((a) => a.id === appIdParam) || await api.get(`/applications/${appIdParam}`);
        openApplicationModal(target);
      } catch (err) {
        window.ApplyFlow.notify("Application unavailable", err.message || "Could not open the linked record.");
      }
    }
  });
})();
