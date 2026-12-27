/**
 * ApplyFlow AI — Stage 2.14 Application Intelligence & Career Action Center
 * Connects applications, follow-ups (editable via PATCH /applications/{id}),
 * interview calendar, deadlines, deterministic recommendations, and unified timeline.
 * Preserves Fresh Horizon light theme; strictly separates persisted events from inferred guidance.
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const alertEl = document.getElementById("ac-alert");
    const refreshBtn = document.getElementById("ac-refresh-btn");
    const contentEl = document.getElementById("ac-content");

    const setTxt = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = String(val);
    };

    function bucketBadge(bucket, daysUntil) {
      if (bucket === "overdue") return `<span class="badge badge--danger"><span class="badge__dot"></span>Overdue</span>`;
      if (bucket === "due_today") return `<span class="badge badge--warning"><span class="badge__dot"></span>Due today</span>`;
      if (bucket === "action_needed") return `<span class="badge badge--warning"><span class="badge__dot"></span>Needs action</span>`;
      const extra = Number.isFinite(Number(daysUntil)) ? ` (${Number(daysUntil)}d)` : "";
      return `<span class="badge badge--info"><span class="badge__dot"></span>Upcoming${utils.escapeHtml(extra)}</span>`;
    }

    function renderOverview(ov) {
      setTxt("ac-attention", Number(ov.applications_requiring_attention || 0));
      setTxt("ac-overdue-fu", Number(ov.overdue_follow_ups || 0));
      setTxt("ac-today-fu", `${Number(ov.follow_ups_due_today || 0)} due today`);
      setTxt("ac-interviews", Number(ov.upcoming_interviews || 0));
      setTxt("ac-deadlines", Number(ov.upcoming_deadlines || 0));
      setTxt("ac-overdue-dl", `${Number(ov.overdue_deadlines || 0)} overdue`);
      setTxt("ac-completed", Number(ov.completed_actions || 0));
      setTxt(
        "ac-completed-sub",
        `${Number(ov.completed_applications || 0)} apps · ${Number(ov.answered_interview_questions || 0)} Qs answered`
      );
    }

    function renderPriorities(items) {
      if (!items || !items.length) {
        return `
          <section class="card">
            <div class="card-heading">
              <div>
                <h2 class="title title--2">Today's priorities</h2>
                <p class="text text--small">Overdue items, due today, upcoming interviews, and deadlines</p>
              </div>
            </div>
            <div class="af-empty-state">
              <strong>You're clear for now</strong>
              <p>No overdue follow-ups, approaching deadlines, or urgent application actions are recorded.</p>
            </div>
          </section>
        `;
      }
      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Today's priorities (${items.length})</h2>
              <p class="text text--small">Ordered by urgency from your persisted records</p>
            </div>
          </div>
          <div class="ac-list">
            ${items
              .map(
                (p) => `
                  <div class="ac-row">
                    <div class="ac-row__main">
                      <div class="ac-row__head">
                        <strong>${utils.escapeHtml(p.title)}</strong>
                        ${bucketBadge(p.timing_bucket)}
                      </div>
                      <p class="text text--small">${utils.escapeHtml(p.company)} · ${utils.escapeHtml(p.evidence)}${p.due_at ? ` · ${utils.escapeHtml(utils.formatDateTime(p.due_at))}` : ""}</p>
                    </div>
                    <div class="ac-row__actions">
                      <a class="button button--secondary" href="${utils.escapeHtml(utils.pageUrl(p.target_url || "/applications"))}">Open</a>
                    </div>
                  </div>
                `
              )
              .join("")}
          </div>
        </section>
      `;
    }

    function renderRecommendations(recs) {
      if (!recs || !recs.length) {
        return `
          <section class="card">
            <div class="card-heading">
              <div>
                <h2 class="title title--2">Next action recommendations</h2>
                <p class="text text--small">Deterministic suggestions from saved data</p>
              </div>
              <span class="ac-source-tag ac-source-tag--inferred">Inferred</span>
            </div>
            <div class="af-empty-state">
              <strong>No pending recommendations</strong>
              <p>Add saved jobs, applications, or follow-up dates to generate deterministic next steps.</p>
            </div>
          </section>
        `;
      }
      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Next action recommendations</h2>
              <p class="text text--small">Deterministic suggestions — distinct from persisted events</p>
            </div>
            <span class="ac-source-tag ac-source-tag--inferred">Inferred</span>
          </div>
          <div class="ac-list">
            ${recs
              .map(
                (r) => `
                  <div class="ac-row">
                    <div class="ac-row__main">
                      <div class="ac-row__head">
                        <strong>${utils.escapeHtml(r.title)}</strong>
                        <span class="badge ${r.priority === "high" ? "badge--warning" : r.priority === "medium" ? "badge--info" : "badge--neutral"}">${utils.escapeHtml(r.priority)}</span>
                      </div>
                      <p class="text text--small">${utils.escapeHtml(r.detail)}</p>
                      <p class="text text--small" style="opacity:0.75;margin-top:2px;">Basis: ${utils.escapeHtml(r.evidence)}</p>
                    </div>
                    <a class="button button--secondary" href="${utils.escapeHtml(utils.pageUrl(r.target_url || "/applications"))}">Review</a>
                  </div>
                `
              )
              .join("")}
          </div>
        </section>
      `;
    }

    function renderFollowUps(items) {
      if (!items || !items.length) {
        return `
          <section class="card" style="margin-bottom:16px;">
            <div class="card-heading">
              <div>
                <h2 class="title title--2">Follow-up management</h2>
                <p class="text text--small">Scheduled application follow-ups editable through existing application APIs</p>
              </div>
              <a class="button button--secondary" href="/applications">Manage applications</a>
            </div>
            <div class="af-empty-state">
              <strong>No follow-ups scheduled yet</strong>
              <p>Set a follow-up date on any application in Applications to track and update it here.</p>
            </div>
          </section>
        `;
      }
      return `
        <section class="card" style="margin-bottom:16px;">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Follow-up management (${items.length})</h2>
              <p class="text text--small">Update follow-up dates and notes directly via saved application records</p>
            </div>
          </div>
          <div class="ac-list">
            ${items
              .map(
                (f) => `
                  <div class="ac-row ac-row--white" data-followup-id="${f.id}">
                    <div class="ac-row__main">
                      <div class="ac-row__head">
                        <strong>${utils.escapeHtml(f.title)}</strong>
                        ${utils.statusBadge(f.status)}
                        ${bucketBadge(f.timing_bucket, f.days_until)}
                      </div>
                      <p class="text text--small">${utils.escapeHtml(f.company)} · Follow-up: ${utils.escapeHtml(utils.formatDateTime(f.follow_up_at))} · Last activity: ${utils.escapeHtml(utils.formatRelativeTime(f.last_activity_at))}</p>
                      ${f.notes ? `<p class="text text--small" style="margin-top:4px;opacity:0.85;">Note: ${utils.escapeHtml(f.notes.slice(0, 140))}${f.notes.length > 140 ? "…" : ""}</p>` : ""}
                    </div>
                    <div class="ac-row__actions">
                      <button type="button" class="button button--secondary" data-edit-followup="${f.id}">Update follow-up</button>
                      <a class="button button--ghost" href="${utils.escapeHtml(utils.pageUrl(f.target_url))}">Open app</a>
                    </div>
                  </div>
                `
              )
              .join("")}
          </div>
        </section>
      `;
    }

    function renderInterviews(items) {
      if (!items || !items.length) {
        return `
          <section class="card">
            <div class="card-heading">
              <div>
                <h2 class="title title--2">Interview calendar</h2>
                <p class="text text--small">Chronological scheduled interviews</p>
              </div>
              <a class="button button--ghost" href="/interview-readiness">Readiness</a>
            </div>
            <div class="af-empty-state">
              <strong>No interviews scheduled</strong>
              <p>Add an interview date &amp; time on any application to view it chronologically here.</p>
            </div>
          </section>
        `;
      }
      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Interview calendar (${items.length})</h2>
              <p class="text text--small">Displayed in your local timezone with direct prep &amp; readiness links</p>
            </div>
            <a class="button button--ghost" href="/interview-readiness">Readiness dashboard</a>
          </div>
          <div class="ac-list">
            ${items
              .map(
                (iv) => `
                  <div class="ac-row">
                    <div class="ac-row__main">
                      <div class="ac-row__head">
                        <strong>${utils.escapeHtml(iv.title)}</strong>
                        ${utils.statusBadge(iv.status)}
                        ${bucketBadge(iv.timing_bucket, iv.days_until)}
                      </div>
                      <p class="text text--small">${utils.escapeHtml(iv.company)} · ${utils.escapeHtml(utils.formatDateTime(iv.interview_at))}</p>
                    </div>
                    <div class="ac-row__actions">
                      <a class="button button--primary" href="${utils.escapeHtml(utils.pageUrl(iv.prep_url))}">${iv.has_prep_session ? "Continue prep" : "Prepare"}</a>
                      <a class="button button--secondary" href="${utils.escapeHtml(utils.pageUrl(iv.application_url))}">App</a>
                    </div>
                  </div>
                `
              )
              .join("")}
          </div>
        </section>
      `;
    }

    function renderDeadlines(items) {
      if (!items || !items.length) {
        return `
          <section class="card">
            <div class="card-heading">
              <div>
                <h2 class="title title--2">Deadline intelligence</h2>
                <p class="text text--small">Upcoming and overdue saved job deadlines</p>
              </div>
              <a class="button button--ghost" href="/job-workspace">Job Workspace</a>
            </div>
            <div class="af-empty-state">
              <strong>No active job deadlines</strong>
              <p>Set application deadlines in Job Workspace to track them here without modifying them automatically.</p>
            </div>
          </section>
        `;
      }
      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Deadline intelligence (${items.length})</h2>
              <p class="text text--small">Active saved jobs sorted by deadline (never modified automatically)</p>
            </div>
          </div>
          <div class="ac-list">
            ${items
              .map(
                (d) => `
                  <div class="ac-row">
                    <div class="ac-row__main">
                      <div class="ac-row__head">
                        <strong>${utils.escapeHtml(d.title)}</strong>
                        ${bucketBadge(d.timing_bucket, d.days_until)}
                      </div>
                      <p class="text text--small">${utils.escapeHtml(d.company)} · Due ${utils.escapeHtml(utils.formatDateTime(d.application_deadline))}</p>
                    </div>
                    <div class="ac-row__actions">
                      <a class="button button--secondary" href="${utils.escapeHtml(utils.pageUrl(d.workspace_url))}">View job</a>
                    </div>
                  </div>
                `
              )
              .join("")}
          </div>
        </section>
      `;
    }

    function renderTimeline(items) {
      if (!items || !items.length) {
        return `
          <section class="card">
            <div class="card-heading">
              <div>
                <h2 class="title title--2">Unified activity timeline</h2>
                <p class="text text--small">Persisted events across applications, schedules, and interview practice</p>
              </div>
              <span class="ac-source-tag ac-source-tag--persisted">Persisted events</span>
            </div>
            <div class="af-empty-state">
              <strong>No persisted activity yet</strong>
              <p>Application changes, scheduled interviews, follow-up updates, and saved interview practice will appear here chronologically.</p>
            </div>
          </section>
        `;
      }
      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Unified activity timeline (${items.length})</h2>
              <p class="text text--small">Actual persisted timestamps only — raw answers and private notes are never shown here</p>
            </div>
            <span class="ac-source-tag ac-source-tag--persisted">Persisted events</span>
          </div>
          <div class="ac-timeline">
            ${items
              .map(
                (ev) => `
                  <div class="ac-event">
                    <span class="ac-event__time">${utils.escapeHtml(utils.formatDateTime(ev.timestamp))}</span>
                    <div class="ac-event__body">
                      <strong>${utils.escapeHtml(ev.title)}</strong>
                      <p>${utils.escapeHtml(ev.subtitle)}</p>
                    </div>
                    <a class="button button--ghost" href="${utils.escapeHtml(utils.pageUrl(ev.target_url || "/applications"))}">Open</a>
                  </div>
                `
              )
              .join("")}
          </div>
        </section>
      `;
    }

    function openFollowUpModal(item) {
      utils.openModal({
        title: "Update follow-up",
        subtitle: `${item.title} at ${item.company}`,
        confirmText: "Save changes",
        bodyHtml: `
          <div class="af-form-stack">
            <label>Follow-up date &amp; time
              <input id="ac-fu-dt" type="datetime-local" value="${utils.escapeHtml(utils.toDatetimeLocalValue(item.follow_up_at))}" />
            </label>
            <label>Personal notes
              <textarea id="ac-fu-notes" rows="4" maxlength="5000" placeholder="Keep notes on outreach or next steps...">${utils.escapeHtml(item.notes || "")}</textarea>
            </label>
            <div>
              <button type="button" class="button button--ghost" id="ac-fu-clear-btn">Clear follow-up date</button>
            </div>
          </div>
        `,
        onRender: (backdrop) => {
          backdrop.querySelector("#ac-fu-clear-btn")?.addEventListener("click", () => {
            const inp = backdrop.querySelector("#ac-fu-dt");
            if (inp) inp.value = "";
          });
        },
        onConfirm: async (backdrop) => {
          const dtVal = backdrop.querySelector("#ac-fu-dt")?.value || "";
          const notesVal = backdrop.querySelector("#ac-fu-notes")?.value ?? "";
          await api.patch(`/applications/${item.id}`, {
            follow_up_at: dtVal ? utils.fromDatetimeLocalValue(dtVal) : null,
            notes: notesVal.trim() || null,
          });
          await loadActionCenter();
          window.ApplyFlow?.notify("Updated", "Follow-up and notes saved.");
        },
      });
    }

    async function loadActionCenter() {
      utils.showBannerMessage(alertEl, "");
      if (refreshBtn) utils.setButtonLoading(refreshBtn, true, "Refreshing…");
      try {
        const tzOffsetMinutes = -new Date().getTimezoneOffset();
        const data = await api.get(`/applications/action-center?days=30&tz_offset_minutes=${tzOffsetMinutes}`);
        renderOverview(data.overview || {});

        const followUps = data.follow_ups || [];
        contentEl.innerHTML = `
          <div class="ac-grid-2">
            ${renderPriorities(data.priorities)}
            ${renderRecommendations(data.recommendations)}
          </div>
          ${renderFollowUps(followUps)}
          <div class="ac-grid-2">
            ${renderInterviews(data.interviews)}
            ${renderDeadlines(data.deadlines)}
          </div>
          ${renderTimeline(data.timeline)}
        `;

        const byId = new Map(followUps.map((f) => [Number(f.id), f]));
        contentEl.querySelectorAll("button[data-edit-followup]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const item = byId.get(Number(btn.dataset.editFollowup));
            if (item) openFollowUpModal(item);
          });
        });
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Could not load Career Action Center.", "error");
        contentEl.innerHTML = `
          <section class="card af-empty-state">
            <strong>Unable to load Career Action Center</strong>
            <p>Check your session and try refreshing again.</p>
          </section>
        `;
      } finally {
        if (refreshBtn) utils.setButtonLoading(refreshBtn, false);
      }
    }

    refreshBtn?.addEventListener("click", loadActionCenter);
    await loadActionCenter();
  });
})();
