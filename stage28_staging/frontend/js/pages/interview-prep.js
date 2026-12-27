/**
 * ApplyFlow AI — Stage 2.12 Contextual AI Interview Preparation
 * Preserves Fresh Horizon light theme, verified resume provenance, and explicit non-hiring-score disclaimer.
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

    const jobSelect = document.getElementById("ip-job-select");
    const startBtn = document.getElementById("ip-start-btn");
    const alertEl = document.getElementById("ip-alert");
    const sessionListEl = document.getElementById("ip-session-list");
    const sessionCountEl = document.getElementById("ip-session-count");
    const mainPanel = document.getElementById("ip-main-panel");

    const params = new URLSearchParams(window.location.search);
    const paramJobId = Number(params.get("job_id")) || null;
    const paramAppId = Number(params.get("app_id")) || null;
    let paramSessionId = Number(params.get("session_id")) || null;

    const PAGE_SIZE = 25;
    let jobs = [];
    let sessions = [];
    let sessionsTotal = 0;
    let sessionsOffset = 0;
    let activeSession = null;
    let draftAnswers = {};
    let sessPagEl = document.getElementById("ip-sessions-pagination");
    if (!sessPagEl && sessionListEl?.parentElement) {
      sessPagEl = document.createElement("div");
      sessPagEl.id = "ip-sessions-pagination";
      sessionListEl.insertAdjacentElement("afterend", sessPagEl);
    }

    async function loadJobs() {
      if (startBtn) startBtn.disabled = true;
      try {
        jobs = await api.get("/jobs/");
      } catch {
        jobSelect.innerHTML = '<option value="">Jobs unavailable</option>';
        const retry = document.createElement("button");
        retry.className = "button button--secondary";
        retry.type = "button";
        retry.textContent = "Retry loading jobs";
        retry.onclick = () => {
          retry.remove();
          loadJobs();
        };
        jobSelect.after(retry);
        return;
      }
      if (!jobSelect) return;
      if (!jobs.length) {
        jobSelect.innerHTML = `<option value="">No saved jobs</option>`;
        if (startBtn) startBtn.disabled = true;
        return;
      }
      if (startBtn) startBtn.disabled = false;
      const preselect = paramJobId && jobs.some((j) => j.id === paramJobId) ? paramJobId : jobs[0].id;
      jobSelect.innerHTML = jobs
        .map(
          (j) =>
            `<option value="${j.id}" ${j.id === preselect ? "selected" : ""}>${utils.escapeHtml(j.title || j.url || `Job #${j.id}`)}${j.company ? ` — ${utils.escapeHtml(j.company)}` : ""}</option>`
        )
        .join("");
    }

    let listRequest = 0;
    let detailRequest = 0;
    async function loadSessions(selectId = null) {
      const request = ++listRequest;
      let res;
      try {
        res = await api.getWithMeta(`/interview/sessions?limit=${PAGE_SIZE}&offset=${sessionsOffset}`);
      } catch (err) {
        if (request !== listRequest) return;
        utils.showBannerMessage(alertEl, err.message || "Could not load preparation sessions.", "error");
        sessionListEl.innerHTML = '<button type="button" class="button button--secondary">Retry loading sessions</button>';
        sessionListEl.firstChild.onclick = () => loadSessions(selectId);
        if (sessPagEl) sessPagEl.hidden = true;
        return;
      }
      if (request !== listRequest) return;
      utils.showBannerMessage(alertEl, "");
      sessions = res.data;
      sessionsTotal = res.total;
      if (sessionsTotal > 0 && sessions.length === 0 && sessionsOffset > 0) {
        sessionsOffset = Math.max(0, Math.floor((sessionsTotal - 1) / PAGE_SIZE) * PAGE_SIZE);
        return loadSessions(selectId);
      }
      if (sessionCountEl) sessionCountEl.textContent = String(sessionsTotal);
      renderSessionList();
      const linked = paramSessionId;
      paramSessionId = null;
      const targetId = selectId || linked || sessions.find(s => s.id === activeSession?.id)?.id || sessions[0]?.id;
      if (targetId) {
        await openSession(targetId);
      } else {
        ++detailRequest;
        activeSession = null;
        renderEmptyPanel();
      }
    }

    function renderSessionList() {
      if (!sessionListEl) return;
      if (!sessions.length) {
        if (sessPagEl) sessPagEl.hidden = true;
        sessionListEl.innerHTML = `<p class="text text--small">No preparation sessions yet.</p>`;
        return;
      }
      sessionListEl.innerHTML = sessions
        .map((s) => {
          const isAct = activeSession && activeSession.id === s.id;
          const bg = isAct ? "background:var(--selected);border:1px solid color-mix(in srgb, var(--brand) 30%, var(--border));" : "";
          return `
            <button type="button" class="af-item-row" style="width:100%;text-align:left;cursor:pointer;border:1px solid transparent;${bg}" data-session-id="${s.id}">
              <div style="min-width:0;">
                <strong style="display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;">${utils.escapeHtml(s.title)}</strong>
                <p class="text text--small">${utils.escapeHtml(s.company || "Workspace")} · ${Number(s.answered_count)}/${Number(s.question_count)} answered</p>
              </div>
              <span class="badge ${s.generation_status === "generated" ? "badge--success" : "badge--warning"}">${utils.escapeHtml(s.generation_status === "generated" ? "AI" : s.generation_status === "partial" ? "Mix" : "Base")}</span>
            </button>
          `;
        })
        .join("");

      sessionListEl.querySelectorAll("button[data-session-id]").forEach((btn) => {
        btn.addEventListener("click", () => openSession(Number(btn.dataset.sessionId)));
      });
      utils.renderPaginationBar(sessPagEl, {
        total: sessionsTotal,
        limit: PAGE_SIZE,
        offset: sessionsOffset,
        label: "sessions",
        onPageChange: (nextOffset) => {
          sessionsOffset = nextOffset;
          loadSessions();
        },
      });
    }

    function renderEmptyPanel() {
      if (!mainPanel) return;
      mainPanel.innerHTML = `
        <div class="card af-empty-state">
          <strong>Start your first interview prep session</strong>
          <p>Select a saved job above and click <b>Start preparation session</b> to generate technical, behavioral, situational, skill-gap, and resume-evidence questions.</p>
        </div>
      `;
    }

    async function openSession(sessionId) {
      const request = ++detailRequest;
      try {
        const detail = await api.get(`/interview/sessions/${sessionId}`);
        if (request !== detailRequest) return;
        activeSession = detail;
        renderSessionList();
        renderActiveSession();
      } catch (err) {
        if (request !== detailRequest) return;
        utils.showBannerMessage(alertEl, err.message || "Could not load interview session.", "error");
      }
    }

    function renderSkillGapCard(snapshot) {
      const s = snapshot || {};
      const req = s.required_skills || [];
      const pref = s.preferred_skills || [];
      const ver = s.verified_resume_skills || [];
      const rev = s.review_required_skills || [];
      const missReq = s.missing_required_skills || [];
      const recs = s.learning_recommendations || [];
      const prov = s.provenance_by_skill || {};
      const refs = s.evidence_sentence_refs || {};

      const chips = (arr, cls = "skill") =>
        arr.length ? arr.map((x) => `<span class="${cls}">${utils.escapeHtml(x)}</span>`).join(" ") : `<span class="text text--small">None</span>`;

      return `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">Skill gap &amp; evidence snapshot</h2>
              <p class="text text--small">Provenance preserved — unverified or review-required skills are never auto-promoted</p>
            </div>
          </div>
          <div class="compare-columns">
            <div>
              <span class="compare-title success">Verified resume skills (${ver.length})</span>
              ${
                ver.length
                  ? ver
                      .map((sk) => {
                        const meta = `${(prov[sk] || []).join(", ") || "verified"}${refs[sk]?.length ? ` · ${refs[sk].join(",")}` : ""}`;
                        return `<span class="skill" title="${utils.escapeHtml(meta)}">${utils.escapeHtml(sk)} <small style="opacity:0.75;">[${utils.escapeHtml(meta)}]</small></span>`;
                      })
                      .join("")
                  : `<span class="text text--small">None verified from trusted resume sections.</span>`
              }
              <span class="compare-title warning" style="width:100%;margin-top:10px;">Review-required skills (${rev.length})</span>
              ${chips(rev, "skill skill--gap")}
            </div>
            <div>
              <span class="compare-title">Required job skills (${req.length})</span>
              ${chips(req, "skill")}
              <span class="compare-title warning" style="width:100%;margin-top:10px;">Missing required (${missReq.length})</span>
              ${chips(missReq, "skill skill--gap")}
              ${pref.length ? `<span class="compare-title" style="width:100%;margin-top:10px;">Preferred (${pref.length})</span>${chips(pref, "skill")}` : ""}
            </div>
          </div>
          ${
            recs.length
              ? `<div style="margin-top:14px;border-top:1px solid var(--border);padding-top:12px;">
                  <strong>Recommended focus before interview</strong>
                  <div class="af-item-list">
                    ${recs
                      .map(
                        (r) => `
                          <div class="af-item-row">
                            <div>
                              <strong>${utils.escapeHtml(r.skill)}</strong>
                              <p class="text text--small">${utils.escapeHtml(r.guidance)}</p>
                            </div>
                            <span class="badge ${r.priority === "high" ? "badge--warning" : "badge--neutral"}">${utils.escapeHtml(r.priority)}</span>
                          </div>`
                      )
                      .join("")}
                  </div>
                </div>`
              : ""
          }
        </section>
      `;
    }

    function renderFeedbackBlock(att) {
      if (att.feedback_status === "pending") return "";
      if (att.feedback_status !== "generated" || !att.feedback) {
        return `<div class="af-inline-alert" data-type="warning" style="margin-top:10px;">Feedback status (${utils.escapeHtml(att.feedback_status)}): ${utils.escapeHtml(att.feedback_error || "Unavailable right now. Your answer remains saved.")}</div>`;
      }
      const fb = att.feedback;
      const missing = fb.missing_concepts || [];
      const sugg = fb.suggestions || [];
      const secFlags = fb.security_flags || [];
      return `
        <div class="af-item-list" style="margin-top:10px;">
          <div class="af-item-row">
            <div style="width:100%;">
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-bottom:6px;">
                <strong>Practice feedback (Attempt #${Number(att.attempt_number)})</strong>
                <span class="badge badge--success">Qualitative feedback</span>
              </div>
              ${secFlags.length ? `<div class="af-inline-alert" data-type="warning" style="margin-bottom:8px;">Embedded instruction-like text was ignored during evaluation (${secFlags.map((f) => utils.escapeHtml(f)).join(", ")}).</div>` : ""}
              <p class="text text--small"><strong>Technical correctness:</strong> ${utils.escapeHtml(fb.technical_correctness)}</p>
              <p class="text text--small"><strong>Relevance:</strong> ${utils.escapeHtml(fb.relevance)}</p>
              <p class="text text--small"><strong>Completeness:</strong> ${utils.escapeHtml(fb.completeness)}</p>
              <p class="text text--small"><strong>Clarity:</strong> ${utils.escapeHtml(fb.clarity)}</p>
              <p class="text text--small"><strong>Resume evidence alignment:</strong> ${utils.escapeHtml(fb.resume_evidence_alignment)}</p>
              ${missing.length ? `<p class="text text--small" style="margin-top:4px;"><strong>Missing concepts:</strong> ${missing.map((m) => utils.escapeHtml(m)).join(" · ")}</p>` : ""}
              ${sugg.length ? `<p class="text text--small" style="margin-top:4px;"><strong>Suggestions:</strong> ${sugg.map((s) => utils.escapeHtml(s)).join(" · ")}</p>` : ""}
              <p class="text text--small" style="opacity:0.72;margin-top:6px;">${utils.escapeHtml(fb.disclaimer || "Qualitative AI practice guidance only — not an objective hiring score.")}</p>
            </div>
          </div>
        </div>
      `;
    }

    function renderActiveSession() {
      if (!activeSession || !mainPanel) return;
      const s = activeSession;
      const qs = s.questions || [];
      const answeredCount = qs.filter((q) => (q.attempts || []).length > 0).length;
      const pct = qs.length ? Math.round((answeredCount / qs.length) * 100) : 0;
      const ollamaCount = qs.filter((q) => (q.source || (s.provider === "ollama" ? "ollama" : "deterministic")) === "ollama").length;
      const fallbackCount = qs.length - ollamaCount;
      const statusBadgeCls = s.generation_status === "generated" ? "badge--success" : "badge--warning";
      const statusTxt =
        s.generation_status === "generated"
          ? `Local Ollama (${ollamaCount}/${qs.length} AI)`
          : s.generation_status === "partial"
          ? `Mixed (${ollamaCount}/${qs.length} AI · ${fallbackCount} fallback)`
          : s.generation_status
          ? `Deterministic (${s.generation_status})`
          : "Baseline fallback";

      const noticeHtml = s.error_message
        ? `<div class="af-inline-alert" data-type="warning">${utils.escapeHtml(s.error_message)}</div>`
        : "";

      const questionsHtml = qs
        .map((q) => {
          const attempts = q.attempts || [];
          const latest = attempts[0] || null;
          const ev = q.verified_evidence || [];
          const draft = draftAnswers[q.id] !== undefined ? draftAnswers[q.id] : "";
          const catTxt = CAT_LABEL[q.category] || q.category;
          const qSrc = q.source || (s.provider === "ollama" ? "ollama" : "deterministic");
          const diffCls = q.difficulty === "hard" ? "badge--danger" : q.difficulty === "easy" ? "badge--success" : "badge--info";
          return `
            <article class="card" data-question-id="${q.id}">
              <div class="card-heading">
                <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
                  <span class="badge badge--info">${utils.escapeHtml(catTxt)}</span>
                  <span class="badge ${qSrc === "ollama" ? "badge--success" : "badge--neutral"}" data-question-source="${utils.escapeHtml(qSrc)}">${qSrc === "ollama" ? "AI" : "Fallback"}</span>
                  <span class="badge ${diffCls}">${utils.escapeHtml(q.difficulty)}</span>
                  ${latest ? `<span class="badge badge--success">Answered (${attempts.length})</span>` : `<span class="badge badge--neutral">Not answered</span>`}
                </div>
                <span class="text text--small">Q${Number(q.question_index) + 1}</span>
              </div>
              <h3 class="title title--3" style="margin-bottom:8px;">${utils.escapeHtml(q.question)}</h3>
              ${q.relevant_requirement ? `<p class="text text--small"><strong>Requirement:</strong> ${utils.escapeHtml(q.relevant_requirement)}</p>` : ""}
              ${q.why_it_matters ? `<p class="text text--small"><strong>Why it matters:</strong> ${utils.escapeHtml(q.why_it_matters)}</p>` : ""}
              ${
                ev.length
                  ? `<div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px;">
                      ${ev.map((e) => `<span class="skill">${utils.escapeHtml(e.skill)} [${utils.escapeHtml((e.provenance || []).join(", "))}${e.refs?.length ? ` · ${utils.escapeHtml(e.refs.join(","))}` : ""}]</span>`).join("")}
                     </div>`
                  : ""
              }
              ${
                q.answer_guidance
                  ? `<details style="margin-top:10px;">
                      <summary class="text text--small" style="cursor:pointer;font-weight:600;color:var(--brand);">Show answer guidance</summary>
                      <p class="text text--small" style="margin-top:6px;">${utils.escapeHtml(q.answer_guidance)}</p>
                    </details>`
                  : ""
              }
              <div class="af-form-stack" style="margin-top:12px;">
                <label>Your practice answer
                  <textarea id="ip-ans-${q.id}" rows="4" maxlength="4000" placeholder="Write your answer grounded in your real experience..." data-answer-input="${q.id}">${utils.escapeHtml(draft)}</textarea>
                </label>
                <div style="display:flex;gap:8px;flex-wrap:wrap;justify-content:flex-end;">
                  ${latest ? `<button type="button" class="button button--ghost" data-ip-action="retry" data-qid="${q.id}">Retry question</button>` : ""}
                  <button type="button" class="button button--secondary" data-ip-action="save" data-qid="${q.id}">Save answer</button>
                  ${latest && latest.feedback_status !== "generated" ? `<button type="button" class="button button--primary" data-ip-action="feedback" data-aid="${latest.id}">${latest.feedback_status === "pending" ? "Get feedback" : "Retry feedback"}</button>` : ""}
                </div>
              </div>
              ${
                attempts.length
                  ? `<div style="margin-top:12px;border-top:1px solid var(--border);padding-top:10px;">
                      <strong class="text text--small">Saved attempts (${attempts.length})</strong>
                      ${attempts
                        .map(
                          (a) => `
                            <div style="margin-top:8px;padding:10px;border-radius:8px;background:var(--bg);">
                              <div style="display:flex;justify-content:space-between;align-items:center;">
                                <span class="text text--small"><strong>Attempt #${Number(a.attempt_number)}</strong></span>
                                <span class="text text--small">${utils.escapeHtml(utils.formatDateTime(a.created_at))}</span>
                              </div>
                              <p class="text text--small" style="margin-top:4px;white-space:pre-wrap;">${utils.escapeHtml(a.answer_text)}</p>
                              ${renderFeedbackBlock(a)}
                              ${a.id !== latest.id && a.feedback_status !== "generated" ? `<button type="button" class="button button--secondary" data-ip-action="feedback" data-aid="${a.id}">Review attempt #${Number(a.attempt_number)}</button>` : ""}
                            </div>`
                        )
                        .join("")}
                    </div>`
                  : ""
              }
            </article>
          `;
        })
        .join("");

      const sessionHeading = s.title || s.job_title || "Interview session";
      mainPanel.innerHTML = `
        <section class="card">
          <div class="card-heading">
            <div>
              <h2 class="title title--2">${utils.escapeHtml(sessionHeading)}${s.company ? ` — ${utils.escapeHtml(s.company)}` : ""}</h2>
              <p class="text text--small">Created ${utils.escapeHtml(utils.formatDateTime(s.created_at))} · ${answeredCount}/${qs.length} questions answered</p>
            </div>
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
              <span class="badge ${statusBadgeCls}"><span class="badge__dot"></span>${utils.escapeHtml(statusTxt)}</span>
              <button type="button" class="button button--ghost" style="color:var(--danger);" id="ip-delete-session-btn">Delete session</button>
            </div>
          </div>
          <div class="progress-wrap"><div class="progress"><span style="width:${pct}%"></span></div></div>
          ${noticeHtml ? `<div style="margin-top:12px;">${noticeHtml}</div>` : ""}
        </section>
        ${renderSkillGapCard(s.skill_gap_snapshot)}
        ${questionsHtml}
      `;

      mainPanel.querySelectorAll("textarea[data-answer-input]").forEach((ta) => {
        ta.addEventListener("input", () => {
          draftAnswers[Number(ta.dataset.answerInput)] = ta.value;
        });
      });

      mainPanel.querySelector("#ip-delete-session-btn")?.addEventListener("click", () => {
        utils.openModal({
          title: "Delete interview session",
          subtitle: s.title,
          confirmText: "Delete",
          danger: true,
          bodyHtml: `<p class="text">Permanently delete this preparation session along with all saved answers and feedback?</p>`,
          onConfirm: async () => {
            await api.del(`/interview/sessions/${s.id}`);
            for (const question of s.questions || []) delete draftAnswers[question.id];
            activeSession = null;
            await loadSessions();
            window.ApplyFlow.notify("Deleted", "Interview preparation session removed.");
          },
        });
      });

      mainPanel.querySelectorAll("button[data-ip-action]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const act = btn.dataset.ipAction;
          if (act === "retry") {
            const qid = Number(btn.dataset.qid);
            const ta = document.getElementById(`ip-ans-${qid}`);
            if (ta) {
              ta.focus();
              ta.select();
            }
            return;
          }
          if (act === "save") {
            const qid = Number(btn.dataset.qid);
            const ta = document.getElementById(`ip-ans-${qid}`);
            const initial = ta?.value || "";
            const text = initial.trim();
            if (!text) {
              utils.showBannerMessage(alertEl, "Write an answer before saving.", "warning");
              ta?.focus();
              return;
            }
            utils.setButtonLoading(btn, true, "Saving…");
            try {
              await api.post(`/interview/questions/${qid}/attempts`, { answer_text: text });
              if (draftAnswers[qid] === initial) draftAnswers[qid] = "";
              if (activeSession?.id === s.id && btn.isConnected) await openSession(s.id);
              await refreshSessionCounts();
              window.ApplyFlow.notify("Answer saved", "Your practice answer is saved. Click Get feedback for qualitative AI review.");
            } catch (err) {
              utils.showBannerMessage(alertEl, err.message || "Failed to save answer.", "error");
            } finally {
              utils.setButtonLoading(btn, false);
            }
          }
          if (act === "feedback") {
            const aid = Number(btn.dataset.aid);
            utils.setButtonLoading(btn, true, "Evaluating…");
            try {
              const res = await api.post(`/interview/attempts/${aid}/feedback`, {});
              if (activeSession?.id === s.id && btn.isConnected) await openSession(s.id);
              if (res.feedback_status === "generated") {
                window.ApplyFlow.notify("Feedback ready", "Review structured qualitative feedback below.");
              } else {
                window.ApplyFlow.notify("Feedback unavailable", res.feedback_error || "Your answer remains saved.");
              }
            } catch (err) {
              utils.showBannerMessage(alertEl, err.message || "Feedback request failed.", "error");
            } finally {
              utils.setButtonLoading(btn, false);
            }
          }
        });
      });
    }

    async function refreshSessionCounts() {
      const version = listRequest;
      const res = await api.getWithMeta(`/interview/sessions?limit=${PAGE_SIZE}&offset=${sessionsOffset}`).catch(() => ({ data: sessions, total: sessionsTotal }));
      if (version !== listRequest) return;
      sessions = res.data;
      sessionsTotal = res.total;
      if (sessionCountEl) sessionCountEl.textContent = String(sessionsTotal);
      renderSessionList();
    }

    startBtn?.addEventListener("click", async () => {
      const jobId = Number(jobSelect?.value);
      if (!jobId) {
        utils.showBannerMessage(alertEl, "Select a saved job first.", "warning");
        return;
      }
      utils.showBannerMessage(alertEl, "");
      utils.setButtonLoading(startBtn, true, "Generating…");
      try {
        const created = await api.post("/interview/sessions", {
          job_id: jobId,
          application_id: paramJobId === jobId ? paramAppId : null,
        });
        await loadSessions(created.id);
        window.ApplyFlow.notify(
          "Session created",
          created.generation_status === "generated"
            ? "Generated contextual interview questions via local Ollama."
            : "Created deterministic gap-grounded practice questions."
        );
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Could not create interview session.", "error");
      } finally {
        utils.setButtonLoading(startBtn, false);
      }
    });

    await loadJobs();
    await loadSessions();
  });
})();
