/**
 * ApplyFlow AI — Stage 2.13 Interview Readiness Dashboard
 * Displays factual progress, category breakdowns, recurring qualitative feedback concepts,
 * traceable next steps, and verified session history links from persisted user-owned records.
 * Preserves Fresh Horizon light theme; never fabricates metrics or exposes raw answers.
 */
(function () {
  const CAT_LABEL = {
    technical: "Technical",
    behavioral: "Behavioral",
    situational: "Situational",
    skill_gap: "Skill gap",
    resume_evidence: "Resume evidence",
  };

  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const alertEl = document.getElementById("ir-alert");
    const refreshBtn = document.getElementById("ir-refresh-btn");
    const contentEl = document.getElementById("ir-content");

    const setTxt = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.textContent = String(val);
    };

    function renderOverview(ov) {
      const totalQ = Number(ov.total_questions || 0);
      const ansQ = Number(ov.questions_answered || 0);
      const pct = totalQ ? Math.round((ansQ / totalQ) * 100) : 0;
      const withFb = Number(ov.attempts_with_feedback || 0);
      const noFb = Number(ov.attempts_without_feedback || 0);

      setTxt("ir-total-sessions", Number(ov.total_sessions || 0));
      setTxt("ir-total-questions", totalQ);
      setTxt("ir-answered", ansQ);
      setTxt("ir-answered-sub", `${pct}% answered`);
      setTxt("ir-remaining", Number(ov.questions_remaining || 0));
      setTxt("ir-total-attempts", Number(ov.total_attempts || 0));
      setTxt("ir-attempts-sub", `${withFb} with feedback · ${noFb} pending/unavailable`);
      setTxt(
        "ir-latest-activity",
        ov.latest_activity_at ? utils.formatRelativeTime(ov.latest_activity_at) : "No activity yet"
      );
    }

    function renderProgressCard(days) {
      if (!days || !days.length) {
        return `
          <section class="card">
            <div class="card-heading">
              <div>
                <h2 class="title title--2">Preparation progress over time</h2>
                <p class="text text--small">Daily persisted sessions, attempts, and feedback</p>
              </div>
            </div>
            <div class="af-empty-state">
              <strong>No practice timeline yet</strong>
              <p>Create a preparation session and save practice answers to see your daily history.</p>
            </div>
          </section>
        `;
      }
      const maxVal = Math.max(
        1,
        ...days.map((d) => Math.max(d.sessions_created || 0, d.attempts_saved || 0, d.feedback_generated || 0))
      );
      const rows = days
        .slice(-10)
        .map((d) => {
          const attPct = Math.round(((d.attempts_saved || 0) / maxVal) * 100);
          const fbPct = Math.round(((d.feedback_generated || 0) / maxVal) * 100);
          return `
            <div class="ir-timeline__row">
              <span class="ir-timeline__date">${utils.escapeHtml(d.date)}</span>
              <div class="ir-timeline__bars" aria-label="Activity on ${utils.escapeHtml(d.date)}">
                <div class="ir-bar" title="${Number(d.attempts_saved || 0)} attempts saved"><span style="width:${attPct}%"></span></div>
                <div class="ir-bar ir-bar--fb" title="${Number(d.feedback_generated || 0)} feedback generated"><span style="width:${fbPct}%"></span></div>
              </div>
              <span class="ir-timeline__meta">${Number(d.sessions_created || 0)}s · ${Number(d.attempts_saved || 0)}a · ${Number(d.feedback_generated || 0)}fb</span>
            </div>
          `;
        })
        .join("");

      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Preparation progress over time</h2>
              <p class="text text--small">Blue: saved attempts · Green: generated feedback (s=sessions, a=attempts, fb=feedback)</p>
            </div>
          </div>
          <div class="ir-timeline">${rows}</div>
        </section>
      `;
    }

    function renderRecommendationsCard(recs) {
      if (!recs || !recs.length) {
        return `
          <section class="card">
            <h2 class="title title--2">Recommended next steps</h2>
            <p class="text text--small" style="margin-top:6px;">All current questions are answered with feedback available.</p>
          </section>
        `;
      }
      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Recommended next steps</h2>
              <p class="text text--small">Traceable directly to your saved interview records</p>
            </div>
          </div>
          <div class="af-item-list">
            ${recs
              .map((r) => {
                const badgeCls =
                  r.priority === "high"
                    ? "badge--warning"
                    : r.priority === "medium"
                    ? "badge--info"
                    : "badge--neutral";
                return `
                  <div class="af-item-row" style="align-items:flex-start;gap:12px;flex-wrap:wrap;">
                    <div style="flex:1 1 200px;min-width:0;">
                      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:3px;">
                        <strong>${utils.escapeHtml(r.title)}</strong>
                        <span class="badge ${badgeCls}">${utils.escapeHtml(r.priority)}</span>
                      </div>
                      <p class="text text--small">${utils.escapeHtml(r.detail)}</p>
                      <p class="text text--small" style="opacity:0.75;margin-top:2px;">Basis: ${utils.escapeHtml(r.evidence)}</p>
                    </div>
                    <a class="button button--secondary" href="${utils.escapeHtml(utils.pageUrl(r.target_url || "/interview-prep"))}">Open</a>
                  </div>
                `;
              })
              .join("")}
          </div>
        </section>
      `;
    }

    function renderCategoriesCard(categories) {
      const cards = (categories || [])
        .map((c) => {
          const total = Number(c.total_questions || 0);
          const ans = Number(c.answered_questions || 0);
          const pct = total ? Math.round((ans / total) * 100) : 0;
          const fbAvail = Number(c.feedback_available_questions || 0);
          const fbMiss = Number(c.feedback_missing_questions || 0);
          const concepts = c.recurring_missing_concepts || [];
          return `
            <article class="ir-cat-card" data-category-card="${utils.escapeHtml(c.category)}">
              <div class="ir-cat-card__head">
                <strong>${utils.escapeHtml(c.label || CAT_LABEL[c.category] || c.category)}</strong>
                <span class="badge ${fbAvail > 0 ? "badge--success" : "badge--neutral"}">${fbAvail} fb</span>
              </div>
              <div class="progress"><span style="width:${pct}%"></span></div>
              <div class="ir-cat-card__stats">
                <div><b>${total}</b>Total</div>
                <div><b>${ans} / ${Number(c.unanswered_questions || 0)}</b>Ans / Left</div>
                <div><b>${fbAvail}</b>With feedback</div>
                <div><b>${fbMiss}</b>No feedback</div>
              </div>
              <p class="text text--small">Source: ${Number(c.ollama_questions || 0)} AI · ${Number(c.deterministic_questions || 0)} fallback</p>
              ${
                concepts.length
                  ? `<div>
                      <span class="text text--small" style="font-weight:600;">Repeated missing concepts</span>
                      <div class="ir-chip-list">
                        ${concepts.map((mc) => `<span class="ir-pill ir-pill--gap">${utils.escapeHtml(mc.concept)} (${Number(mc.count)})</span>`).join("")}
                      </div>
                    </div>`
                  : `<p class="text text--small" style="opacity:0.75;">${fbAvail > 0 ? "No missing concepts recorded." : "No feedback yet (neutral)."}</p>`
              }
            </article>
          `;
        })
        .join("");

      return `
        <section class="card" style="margin-bottom:16px;">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Category breakdown</h2>
              <p class="text text--small">Separate summary across all five interview categories — missing feedback is neutral and never treated as poor performance</p>
            </div>
          </div>
          <div class="ir-cat-grid">${cards}</div>
        </section>
      `;
    }

    function renderWeakAreasCard(weak) {
      const w = weak || {};
      const concepts = w.recurring_missing_concepts || [];
      const suggs = w.recurring_suggestions || [];
      const ctx = w.skill_gap_context || {};
      const missReq = ctx.missing_required_skills || [];
      const revReq = ctx.review_required_skills || [];

      const feedbackSection = w.has_feedback
        ? `
          <div class="ir-two-col" style="margin-top:12px;">
            <div>
              <span class="ir-subhead ir-subhead--warning">Recurring missing concepts (${concepts.length})</span>
              ${
                concepts.length
                  ? `<div class="ir-chip-list">
                      ${concepts
                        .map(
                          (c) =>
                            `<span class="ir-pill ir-pill--gap" title="Categories: ${utils.escapeHtml((c.categories || []).join(", "))}">${utils.escapeHtml(c.concept)} (${Number(c.count)})</span>`
                        )
                        .join("")}
                    </div>`
                  : `<p class="text text--small">No repeated missing concepts identified in saved feedback.</p>`
              }
            </div>
            <div>
              <span class="ir-subhead">Recurring improvement suggestions (${suggs.length})</span>
              ${
                suggs.length
                  ? `<ul class="text text--small" style="margin:6px 0 0;padding-left:18px;display:flex;flex-direction:column;gap:4px;">
                      ${suggs.map((sg) => `<li>${utils.escapeHtml(sg.suggestion)} <span style="opacity:0.7;">(${Number(sg.count)}×)</span></li>`).join("")}
                    </ul>`
                  : `<p class="text text--small">No recurring suggestions recorded yet.</p>`
              }
            </div>
          </div>
        `
        : `
          <div class="af-empty-state" style="margin-top:12px;">
            <strong>No generated feedback yet</strong>
            <p>Save practice answers and request local AI feedback in Interview Prep to identify recurring missing concepts. Missing feedback is never treated as weak performance.</p>
          </div>
        `;

      return `
        <section class="card" style="margin-bottom:16px;">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Qualitative focus areas &amp; skill-gap separation</h2>
              <p class="text text--small">${utils.escapeHtml(w.disclaimer || "Qualitative AI practice guidance only — not an objective hiring score.")}</p>
            </div>
          </div>
          ${feedbackSection}
          <div style="margin-top:14px;border-top:1px solid var(--border);padding-top:12px;">
            <div class="ir-two-col">
              <div>
                <span class="ir-subhead">Missing required job skills (${missReq.length})</span>
                <p class="text text--small" style="margin-bottom:6px;">From saved job descriptions (distinct from feedback concepts)</p>
                ${
                  missReq.length
                    ? `<div class="ir-chip-list">${missReq.map((s) => `<span class="ir-pill">${utils.escapeHtml(s.skill)} (${Number(s.session_count)}s)</span>`).join("")}</div>`
                    : `<span class="text text--small">None recorded.</span>`
                }
              </div>
              <div>
                <span class="ir-subhead ir-subhead--warning">Review-required resume skills (${revReq.length})</span>
                <p class="text text--small" style="margin-bottom:6px;">Not verified and never auto-promoted into readiness evidence</p>
                ${
                  revReq.length
                    ? `<div class="ir-chip-list">${revReq.map((s) => `<span class="ir-pill ir-pill--gap">${utils.escapeHtml(s.skill)} (${Number(s.session_count)}s)</span>`).join("")}</div>`
                    : `<span class="text text--small">None flagged.</span>`
                }
              </div>
            </div>
          </div>
        </section>
      `;
    }

    function renderSessionsCard(sessions) {
      if (!sessions || !sessions.length) {
        return "";
      }
      const rows = sessions
        .map((s) => {
          const total = Number(s.question_count || 0);
          const ans = Number(s.answered_count || 0);
          const pct = total ? Math.round((ans / total) * 100) : 0;
          const badgeCls = s.generation_status === "generated" ? "badge--success" : "badge--warning";
          const statusLbl =
            s.generation_status === "generated"
              ? "AI"
              : s.generation_status === "partial"
              ? "Mixed"
              : "Fallback";
          return `
            <div class="ir-session-row">
              <div class="ir-session-row__main">
                <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
                  <strong>${utils.escapeHtml(s.title)}</strong>
                  <span class="badge ${badgeCls}">${utils.escapeHtml(statusLbl)}</span>
                </div>
                <p class="text text--small" style="margin-top:2px;">
                  ${utils.escapeHtml(s.company || "Workspace")} · ${ans}/${total} answered · ${Number(s.attempts_count || 0)} attempts · ${Number(s.feedback_count || 0)} w/ feedback · Last active ${utils.escapeHtml(utils.formatRelativeTime(s.latest_activity_at || s.created_at))}
                </p>
                <div class="progress" style="margin-top:8px;max-width:340px;"><span style="width:${pct}%"></span></div>
              </div>
              <div class="ir-session-row__actions">
                <a class="button button--primary" href="${utils.escapeHtml(utils.pageUrl(s.prep_url || "/interview-prep"))}">Continue prep</a>
                ${s.job_url ? `<a class="button button--secondary" href="${utils.escapeHtml(utils.pageUrl(s.job_url))}">View job</a>` : ""}
                ${s.application_url ? `<a class="button button--ghost" href="${utils.escapeHtml(utils.pageUrl(s.application_url))}">Applications</a>` : ""}
              </div>
            </div>
          `;
        })
        .join("");

      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Session history (${sessions.length})</h2>
              <p class="text text--small">Direct links to Interview Prep, linked jobs, and applications</p>
            </div>
          </div>
          <div class="af-item-list">${rows}</div>
        </section>
      `;
    }

    async function loadReadiness() {
      utils.showBannerMessage(alertEl, "");
      if (refreshBtn) utils.setButtonLoading(refreshBtn, true, "Refreshing…");
      try {
        const data = await api.get("/interview/readiness");
        renderOverview(data.overview || {});

        if (!data.overview || Number(data.overview.total_sessions || 0) === 0) {
          contentEl.innerHTML = `
            <section class="card af-empty-state" style="margin-bottom:16px;">
              <strong>No interview preparation sessions yet</strong>
              <p>Start a session in Interview Prep for any saved job to track progress, category coverage, and qualitative practice guidance.</p>
              <a class="button button--primary" href="/interview-prep">Start Interview Prep</a>
            </section>
            ${renderCategoriesCard(data.categories)}
          `;
          return;
        }

        contentEl.innerHTML = `
          <div class="ir-grid-2">
            ${renderProgressCard(data.progress_over_time)}
            ${renderRecommendationsCard(data.recommendations)}
          </div>
          ${renderCategoriesCard(data.categories)}
          ${renderWeakAreasCard(data.weak_areas)}
          ${renderSessionsCard(data.sessions)}
        `;
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Could not load interview readiness data.", "error");
        contentEl.innerHTML = `
          <section class="card af-empty-state">
            <strong>Unable to load readiness dashboard</strong>
            <p>Check your session and try refreshing again.</p>
          </section>
        `;
      } finally {
        if (refreshBtn) utils.setButtonLoading(refreshBtn, false);
      }
    }

    refreshBtn?.addEventListener("click", loadReadiness);
    await loadReadiness();
  });
})();
