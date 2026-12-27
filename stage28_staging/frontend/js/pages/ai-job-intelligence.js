/**
 * ApplyFlow AI — AI Job Intelligence (Real Profile-vs-Job Compatibility)
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const titleEl = document.getElementById("intel-job-title");
    const metaEl = document.getElementById("intel-job-meta");
    const selectEl = document.getElementById("intel-job-select");
    const reanalyzeBtn = document.getElementById("intel-reanalyze-btn");
    const reviewLink = document.getElementById("intel-review-link");
    const prepLink = document.getElementById("intel-prep-link");
    const alertEl = document.getElementById("intel-alert");
    const pollControlsEl = document.getElementById("intel-poll-controls");
    const contentEl = document.getElementById("intel-content");

    const ringEl = document.getElementById("intel-ring");
    const scoreEl = document.getElementById("intel-score");
    const fitLabelEl = document.getElementById("intel-fit-label");
    const fitSubEl = document.getElementById("intel-fit-sub");
    const timestampEl = document.getElementById("intel-timestamp");
    const breakdownEl = document.getElementById("intel-breakdown");
    const explanationEl = document.getElementById("intel-explanation");
    const explanationDetailsEl = document.getElementById("intel-explanation-details");
    const aiHeadingEl = document.getElementById("intel-ai-heading");
    const aiProviderSubEl = document.getElementById("intel-ai-provider-sub");
    const aiBadgeEl = document.getElementById("intel-ai-badge");
    const sourceNoteEl = document.getElementById("intel-source-note");
    const matchingEl = document.getElementById("intel-matching-skills");
    const missingEl = document.getElementById("intel-missing-skills");
    const extractedReqsEl = document.getElementById("intel-extracted-reqs");
    const resumeRecEl = document.getElementById("intel-resume-rec");
    const expEduEl = document.getElementById("intel-exp-edu");

    let jobs = [];
    let profileSkillKeys = new Set();
    let selectedJob = null;

    function normSkillKey(name) {
      return String(name || "").trim().toLowerCase().replace(/\s+/g, " ");
    }

    async function loadProfileSkills() {
      try {
        const prof = await api.get("/profile/");
        const skills = Array.isArray(prof?.skills) ? prof.skills : [];
        profileSkillKeys = new Set(skills.map((s) => normSkillKey(s?.name)).filter(Boolean));
      } catch {
        // Non-blocking: UI still works cleanly without skill import badges
      }
    }

    async function addVerifiedSkillToProfile(skillName, btnEl) {
      const cleanName = String(skillName || "").trim();
      if (!cleanName || !btnEl) return;
      const key = normSkillKey(cleanName);
      if (profileSkillKeys.has(key)) return;
      utils.setButtonLoading(btnEl, true, "Adding…");
      try {
        await api.post("/profile/skills/", { name: cleanName, level: 3 });
        profileSkillKeys.add(key);
        const badge = document.createElement("span");
        badge.className = "badge badge--success";
        badge.textContent = "In profile";
        btnEl.replaceWith(badge);
        if (window.ApplyFlow?.notify) {
          window.ApplyFlow.notify("Added to Career Profile", `${cleanName} saved to your verified profile skills. Reanalyze when ready to update scores.`);
        }
      } catch (err) {
        const msg = err?.message || "Could not add skill to profile.";
        if (/already|duplicate|exists/i.test(msg)) {
          profileSkillKeys.add(key);
          const badge = document.createElement("span");
          badge.className = "badge badge--success";
          badge.textContent = "In profile";
          btnEl.replaceWith(badge);
        } else {
          utils.setButtonLoading(btnEl, false);
          utils.showBannerMessage(alertEl, msg, "error");
        }
      }
    }
    let analyzing = false;
    let activeAnalyzeToken = 0;
    let pollTimer = null;
    let pollAttempts = 0;
    let pollToken = 0;
    let pollPausedJobId = null;
    let checkingStatus = false;
    const MAX_POLL_ATTEMPTS = 5;
    const POLL_INTERVAL_MS = 1500;

    function clearPollControls() {
      if (!pollControlsEl) return;
      pollControlsEl.hidden = true;
      pollControlsEl.innerHTML = "";
    }

    function renderPollControls(jobId, mode) {
      if (!pollControlsEl) return;
      if (!jobId || !mode) {
        clearPollControls();
        return;
      }
      pollControlsEl.hidden = false;
      const isPaused = mode === "paused";
      const label = isPaused
        ? `Auto-refresh paused after ${MAX_POLL_ATTEMPTS} checks (${(MAX_POLL_ATTEMPTS * POLL_INTERVAL_MS) / 1000}s). Analysis may still be running.`
        : mode === "error"
          ? "Could not check analysis status automatically."
          : `Checking analysis status automatically (${pollAttempts}/${MAX_POLL_ATTEMPTS})…`;
      pollControlsEl.innerHTML = `
        <div class="af-item-row" style="align-items:center;">
          <span class="text text--small">${utils.escapeHtml(label)}</span>
          <div class="af-item-row__actions">
            <button type="button" class="button button--secondary" id="intel-check-status-btn">${checkingStatus ? "Checking…" : "Check status"}</button>
          </div>
        </div>
      `;
      const btn = pollControlsEl.querySelector("#intel-check-status-btn");
      if (btn) {
        btn.disabled = checkingStatus;
        btn.addEventListener("click", () => checkAnalysisStatus(jobId));
      }
    }

    function stopPolling() {
      pollToken += 1;
      if (pollTimer) {
        clearTimeout(pollTimer);
        pollTimer = null;
      }
      pollAttempts = 0;
      pollPausedJobId = null;
      checkingStatus = false;
      clearPollControls();
    }

    async function checkAnalysisStatus(jobId) {
      if (!jobId || checkingStatus || !selectedJob || selectedJob.id !== jobId) return;
      const token = pollToken;
      checkingStatus = true;
      renderPollControls(jobId, pollPausedJobId === jobId ? "paused" : "active");
      try {
        const fresh = await api.get(`/jobs/${jobId}`);
        if (token !== pollToken || !selectedJob || selectedJob.id !== jobId) return;
        const idx = jobs.findIndex((j) => j.id === fresh.id);
        if (idx >= 0) jobs[idx] = fresh;
        selectedJob = fresh;
        checkingStatus = false;
        const nextStatus = fresh.analysis?.ai_provider_status;
        if (nextStatus === "in_progress") {
          pollPausedJobId = jobId;
          renderAnalysis(fresh, true);
          utils.showBannerMessage(
            alertEl,
            "AI analysis is still processing on the worker. Showing deterministic compatibility scores — click Check status again shortly (no duplicate analysis is triggered).",
            "info"
          );
          renderPollControls(jobId, "paused");
        } else {
          stopPolling();
          renderAnalysis(fresh, true);
        }
      } catch (err) {
        if (token !== pollToken || !selectedJob || selectedJob.id !== jobId) return;
        checkingStatus = false;
        utils.showBannerMessage(
          alertEl,
          err?.message || "Failed to refresh analysis status. Click Check status to retry.",
          "warning"
        );
        renderPollControls(jobId, "error");
      }
    }

    function scheduleBoundedPoll(jobId) {
      if (!jobId || pollTimer || pollPausedJobId === jobId) return;
      if (!selectedJob || selectedJob.id !== jobId) return;
      if (pollAttempts >= MAX_POLL_ATTEMPTS) {
        pollPausedJobId = jobId;
        utils.showBannerMessage(
          alertEl,
          `AI analysis is still processing after ${MAX_POLL_ATTEMPTS} automatic checks. Auto-refresh paused to avoid unnecessary load — click Check status to refresh without re-running analysis.`,
          "info"
        );
        renderPollControls(jobId, "paused");
        return;
      }
      const token = pollToken;
      pollAttempts += 1;
      renderPollControls(jobId, "active");
      pollTimer = setTimeout(async () => {
        pollTimer = null;
        if (token !== pollToken || !selectedJob || selectedJob.id !== jobId) return;
        try {
          const fresh = await api.get(`/jobs/${jobId}`);
          if (token !== pollToken || !selectedJob || selectedJob.id !== jobId) return;
          const idx = jobs.findIndex((j) => j.id === fresh.id);
          if (idx >= 0) jobs[idx] = fresh;
          selectedJob = fresh;
          const nextStatus = fresh.analysis?.ai_provider_status;
          renderAnalysis(fresh, true);
          if (nextStatus === "in_progress") {
            if (pollAttempts < MAX_POLL_ATTEMPTS) {
              scheduleBoundedPoll(jobId);
            } else {
              pollPausedJobId = jobId;
              utils.showBannerMessage(
                alertEl,
                `AI analysis is still processing after ${MAX_POLL_ATTEMPTS} automatic checks. Auto-refresh paused to avoid unnecessary load — click Check status to refresh without re-running analysis.`,
                "info"
              );
              renderPollControls(jobId, "paused");
            }
          } else {
            stopPolling();
          }
        } catch {
          if (token !== pollToken || !selectedJob || selectedJob.id !== jobId) return;
          pollPausedJobId = jobId;
          utils.showBannerMessage(
            alertEl,
            "Automatic status check failed. Deterministic compatibility scores remain intact — click Check status to retry.",
            "warning"
          );
          renderPollControls(jobId, "error");
        }
      }, POLL_INTERVAL_MS);
    }

    window.addEventListener("pagehide", stopPolling);
    window.addEventListener("beforeunload", stopPolling);

    function renderAnalysis(job, fromPoll = false) {
      if (!job) return;
      if (!fromPoll) stopPolling();
      if (titleEl) {
        titleEl.textContent = `${job.title || "Saved Job"}${job.company ? ` at ${job.company}` : ""}`;
      }
      const srcBadge = (() => {
        const s = job.description_source || job.extraction_metadata?.source_classification;
        if (s === "employer_verified") return "Employer-verified posting";
        if (s === "ai_inferred") return "AI-inferred description (not employer-verified)";
        if (s === "user_provided") return "User-provided description";
        if (job.extraction_status === "partial") return "Partially extracted";
        return null;
      })();
      if (metaEl) {
        metaEl.textContent = [job.location, job.source, srcBadge].filter(Boolean).join(" · ") || job.url || "Saved workspace job";
      }
      if (reviewLink) {
        reviewLink.href = utils.pageUrl(`/application-review?job_id=${job.id}`);
      }
      if (prepLink) {
        prepLink.href = utils.pageUrl(`/interview-prep?job_id=${job.id}`);
      }

      const a = job.analysis;
      if (!a) {
        if (ringEl) ringEl.style.setProperty("--ring", "0%");
        if (scoreEl) scoreEl.innerHTML = `—<small>%</small>`;
        if (fitLabelEl) fitLabelEl.textContent = job.description ? "Ready to analyze" : "Description required";
        if (fitSubEl) {
          fitSubEl.textContent = job.description
            ? "Click Reanalyze job to compute profile compatibility."
            : "Add or paste the job description in Job Workspace before analyzing.";
        }
        if (timestampEl) timestampEl.innerHTML = `<span class="badge__dot"></span>Not analyzed yet`;
        if (breakdownEl) breakdownEl.innerHTML = "";
        if (explanationDetailsEl) {
          explanationDetailsEl.innerHTML = `<p class="text" id="intel-explanation">${utils.escapeHtml(
            job.description
              ? "Analysis has not been run for this job yet."
              : "No job description available. Paste the job description in Job Workspace to run compatibility analysis."
          )}</p>`;
        } else if (explanationEl) {
          explanationEl.textContent = job.description
            ? "Analysis has not been run for this job yet."
            : "No job description available. Paste the job description in Job Workspace to run compatibility analysis.";
        }
        if (aiHeadingEl) aiHeadingEl.textContent = "AI Explanation & Evidence";
        if (matchingEl) matchingEl.innerHTML = `<span class="compare-title success">Matching skills</span><p class="text text--small">Run analysis to inspect matching skills.</p>`;
        if (missingEl) missingEl.innerHTML = `<span class="compare-title warning">Missing skills</span><p class="text text--small">Run analysis to inspect skill gaps.</p>`;
        if (expEduEl) expEduEl.innerHTML = "";
        return;
      }

      const providerStatus = a.ai_provider_status || (a.ai_service_configured ? "generated" : "unavailable");
      const providerName = a.ai_provider === "ollama" ? "Local Ollama" : "Local AI";
      if (aiHeadingEl) {
        aiHeadingEl.textContent =
          a.ai_provider === "ollama"
            ? "Local Ollama Evidence"
            : "AI Explanation & Evidence";
      }
      const localEv = providerStatus === "generated" && a.local_ai_evidence && typeof a.local_ai_evidence === "object"
        ? a.local_ai_evidence
        : null;
      const isAiInferred = Boolean(a.is_ai_inferred || job.description_source === "ai_inferred");
      const scoreStatus = a.score_status || (a.match_score === null || a.match_score === undefined ? "insufficient_data" : "calculated");
      const sufficiency = a.data_sufficiency || "sufficient";
      const matchedReq = a.matching_required_skills || a.matching_skills || [];
      const missingReq = a.missing_required_skills !== undefined ? (a.missing_required_skills || []) : (a.missing_skills || []);
      const matchedPref = a.matching_preferred_skills || [];
      const missingPref = a.missing_preferred_skills || [];

      if (scoreStatus === "insufficient_data") {
        utils.showBannerMessage(
          alertEl,
          a.data_sufficiency_message || "Insufficient structured job requirements to calculate a reliable compatibility score.",
          "warning"
        );
      } else if (providerStatus === "in_progress") {
        utils.showBannerMessage(
          alertEl,
          "AI analysis is currently processing on another worker. Showing deterministic compatibility scores while checking for completion (bounded auto-refresh active).",
          "info"
        );
        if (!fromPoll) scheduleBoundedPoll(job.id);
      } else if (providerStatus === "busy") {
        utils.showBannerMessage(
          alertEl,
          `${providerName} queue is busy (${a.ai_error || "concurrency limit reached"}). Deterministic compatibility scores remain intact — retry shortly.`,
          "warning"
        );
      } else if (providerStatus === "timeout") {
        utils.showBannerMessage(
          alertEl,
          `${providerName} timed out during extraction (${a.ai_error || "request timeout"}). Incomplete AI output was discarded; deterministic scores remain intact.`,
          "warning"
        );
      } else if (providerStatus === "model_missing") {
        utils.showBannerMessage(
          alertEl,
          `Required ${providerName} model is unavailable (${a.ai_error || "model not installed"}). Showing deterministic compatibility scores only.`,
          "warning"
        );
      } else if (providerStatus === "invalid_output") {
        utils.showBannerMessage(
          alertEl,
          `${providerName} returned malformed or rejected output (${a.ai_error || "schema validation failed"}). Output was discarded; deterministic scores remain intact.`,
          "warning"
        );
      } else if (providerStatus === "invalid_evidence") {
        utils.showBannerMessage(
          alertEl,
          "Some extracted claims lacked valid resume evidence and were rejected. Only verified provenance-backed skills are accepted.",
          "warning"
        );
      } else if (localEv && (localEv.security_flag === "PROMPT_INJECTION_BLOCKED" || (localEv.blocked_resume_sentence_count || 0) > 0 || (localEv.blocked_jd_line_count || 0) > 0)) {
        utils.showBannerMessage(
          alertEl,
          `Security notice: Prompt-injection directives were detected and blocked (${localEv.blocked_resume_sentence_count || 0} resume line(s), ${localEv.blocked_jd_line_count || 0} JD line(s)). Blocked claims were excluded from verified skills and scoring.`,
          "warning"
        );
      } else if (sufficiency === "incomplete_profile") {
        utils.showBannerMessage(
          alertEl,
          a.data_sufficiency_message || "Your Career Profile has missing skills, experience, or education entries. Gaps below may reflect unentered profile data rather than confirmed lack of ability.",
          "warning"
        );
      } else if (providerStatus === "unavailable") {
        utils.showBannerMessage(
          alertEl,
          a.ai_error || "AI provider is currently unavailable. Showing deterministic compatibility analysis computed from your actual Career Profile, Documents, and this job description.",
          "info"
        );
      } else if (providerStatus === "fallback") {
        utils.showBannerMessage(
          alertEl,
          `${providerName} explanation is temporarily unavailable (${a.ai_error || "provider error"}). Deterministic compatibility scores remain fully available below.`,
          "warning"
        );
      } else if (isAiInferred) {
        utils.showBannerMessage(
          alertEl,
          "Disclosure: This compatibility estimate is based on an AI-inferred role description (because the original employer posting was unavailable) and may not reflect actual employer criteria.",
          "warning"
        );
      } else {
        utils.showBannerMessage(alertEl, "");
      }

      if (scoreStatus === "insufficient_data" || a.match_score === null || a.match_score === undefined) {
        if (ringEl) ringEl.style.setProperty("--ring", "0%");
        if (scoreEl) scoreEl.innerHTML = `N/A`;
        if (fitLabelEl) fitLabelEl.textContent = "Insufficient requirements data";
        if (fitSubEl) {
          fitSubEl.textContent = a.data_sufficiency_message || "Add concrete skill, experience, or education criteria before scoring.";
        }
      } else {
        const score = Number(a.match_score);
        if (ringEl) ringEl.style.setProperty("--ring", `${score}%`);
        if (scoreEl) scoreEl.innerHTML = `${score}<small>%</small>`;
        if (fitLabelEl) {
          fitLabelEl.textContent = score >= 75 ? "Strong compatibility" : score >= 50 ? "Moderate compatibility" : "Partial compatibility";
        }
        if (fitSubEl) {
          fitSubEl.textContent = `Deterministic score: ${(a.matching_skills || []).length} matched, ${missingReq.length} required gap(s), ${missingPref.length} preferred gap(s).`;
        }
      }
      if (timestampEl) {
        const ts = a.analyzed_at || job.analyzed_at;
        timestampEl.innerHTML = `<span class="badge__dot"></span>Analyzed ${ts ? utils.formatDateTime(ts) : "just now"}`;
      }

      if (breakdownEl) {
        const bars = [
          { label: "Skills match", val: a.skills_match },
          { label: "Relevant experience", val: a.experience_match },
          { label: "Education alignment", val: a.education_match },
          { label: "Role preferences", val: a.role_alignment },
        ];
        breakdownEl.innerHTML = bars
          .map(
            (b) => {
              const hasNum = b.val !== null && b.val !== undefined;
              const numVal = hasNum ? Number(b.val) : 0;
              return `
            <div>
              <div class="progress-wrap">
                <div class="progress-label"><span>${utils.escapeHtml(b.label)}</span><strong>${hasNum ? `${numVal}%` : "Not evaluated"}</strong></div>
                <div class="progress"><span style="width: ${numVal}%"></span></div>
              </div>
            </div>
          `;
            }
          )
          .join("");
      }

      const aiExp = a.ai_explanation;
      if (aiBadgeEl) {
        if (providerStatus === "generated" && (aiExp || localEv)) {
          aiBadgeEl.className = "badge badge--success";
          aiBadgeEl.innerHTML = `<span class="badge__dot"></span>${utils.escapeHtml(providerName)}${a.ai_cache_hit ? " (cached)" : ""}`;
        } else if (providerStatus === "in_progress") {
          aiBadgeEl.className = "badge badge--info";
          aiBadgeEl.innerHTML = `<span class="badge__dot"></span>Processing…`;
        } else if (["busy", "timeout", "model_missing", "invalid_output", "invalid_evidence", "fallback"].includes(providerStatus)) {
          aiBadgeEl.className = "badge badge--warning";
          const labelMap = {
            busy: "AI busy",
            timeout: "AI timeout",
            model_missing: "Model missing",
            invalid_output: "Output rejected",
            invalid_evidence: "Evidence rejected",
            fallback: "Deterministic fallback",
          };
          aiBadgeEl.innerHTML = `<span class="badge__dot"></span>${utils.escapeHtml(labelMap[providerStatus] || "Deterministic fallback")}`;
        } else {
          aiBadgeEl.className = "badge badge--info";
          aiBadgeEl.innerHTML = `<span class="badge__dot"></span>Deterministic only`;
        }
      }

      if (aiProviderSubEl) {
        if (providerStatus === "generated" && localEv) {
          aiProviderSubEl.textContent = `Evidence verified via ${providerName} (${a.ai_model || "qwen2.5:3b"}) · Deterministic score authoritative`;
        } else if (providerStatus === "generated" && aiExp && a.ai_model) {
          aiProviderSubEl.textContent = `Generated by ${providerName} (${a.ai_model}) from deterministic compatibility results`;
        } else if (providerStatus === "in_progress") {
          aiProviderSubEl.textContent = `Extraction in progress on another worker · Showing deterministic score`;
        } else if (["busy", "timeout", "model_missing", "invalid_output", "invalid_evidence"].includes(providerStatus)) {
          aiProviderSubEl.textContent = `Incomplete AI status (${providerStatus}) · Deterministic compatibility score authoritative`;
        } else {
          aiProviderSubEl.textContent = "Deterministic compatibility summary (optional AI unavailable)";
        }
      }

      if (explanationDetailsEl) {
        if (providerStatus === "generated" && aiExp) {
          explanationDetailsEl.innerHTML = `
            <p class="text">${utils.escapeHtml(aiExp.summary)}</p>
            <div class="af-item-list">
              <div class="af-item-row"><div><strong>Matching skills analysis</strong><p class="text text--small">${utils.escapeHtml(aiExp.matching_skills_explanation)}</p></div></div>
              <div class="af-item-row"><div><strong>Missing skills guidance</strong><p class="text text--small">${utils.escapeHtml(aiExp.missing_skills_explanation)}</p></div></div>
              <div class="af-item-row"><div><strong>Experience observations</strong><p class="text text--small">${utils.escapeHtml(aiExp.experience_observations)}</p></div></div>
              <div class="af-item-row"><div><strong>Resume recommendation reasoning</strong><p class="text text--small">${utils.escapeHtml(aiExp.resume_recommendation_reasoning)}</p></div></div>
            </div>
          `;
        } else if (localEv) {
          const vSkills = localEv.verified_skills || [];
          const rSkills = localEv.review_required_skills || [];
          const bSkills = localEv.injection_blocked_skills || [];
          const prov = localEv.provenance_by_skill || {};
          const refs = localEv.evidence_sentence_refs || {};
          explanationDetailsEl.innerHTML = `
            <p class="text" id="intel-explanation">${utils.escapeHtml(a.explanation || "Compatibility computed deterministically from your saved profile.")}</p>
            <div class="af-item-list" style="margin-top:10px;">
              <div class="af-item-row">
                <div style="width:100%;">
                  <strong>Verified resume skills (${vSkills.length})</strong>
                  ${
                    vSkills.length
                      ? `<div class="af-item-list" style="margin-top:8px;">
                          ${vSkills
                            .map((s) => {
                              const already = profileSkillKeys.has(normSkillKey(s));
                              const metaLabel = `${(prov[s] || []).join(", ") || "verified"}${refs[s]?.length ? ` · ${refs[s].join(",")}` : ""}`;
                              return `
                                <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;">
                                  <span class="text text--small"><strong>${utils.escapeHtml(s)}</strong> <span style="opacity:0.75;">[${utils.escapeHtml(metaLabel)}]</span></span>
                                  ${
                                    already
                                      ? `<span class="badge badge--success">In profile</span>`
                                      : `<button type="button" class="button button--secondary" style="padding:6px 10px;font-size:11px;min-height:32px;" data-add-verified-skill="${utils.escapeHtml(s)}">+ Add to profile</button>`
                                  }
                                </div>`;
                            })
                            .join("")}
                        </div>`
                      : `<p class="text text--small">None verified from trusted resume sections.</p>`
                  }
                  <p class="text text--small" style="opacity:0.75;margin-top:6px;">Text-mention verification only (proficiency is not inferred). Skills are never added to your profile without clicking + Add to profile.</p>
                </div>
              </div>
              <div class="af-item-row">
                <div>
                  <strong>Review-required skills (${rSkills.length})</strong>
                  <p class="text text--small">${rSkills.length ? rSkills.map((s) => `<span class="skill skill--gap">${utils.escapeHtml(s)}</span>`).join(" ") : "None flagged for manual review."}</p>
                  ${rSkills.length ? `<p class="text text--small" style="opacity:0.75;">Never auto-promoted to verified skills or compatibility score.</p>` : ""}
                </div>
              </div>
              ${(bSkills.length || localEv.security_flag) ? `
              <div class="af-item-row">
                <div>
                  <strong>Security blocks</strong>
                  <p class="text text--small">Blocked ${Number(localEv.blocked_resume_sentence_count || 0)} resume line(s) and ${Number(localEv.blocked_jd_line_count || 0)} JD line(s)${bSkills.length ? `: ${bSkills.map((s) => utils.escapeHtml(s)).join(", ")}` : ""}.</p>
                </div>
              </div>` : ""}
            </div>
          `;
          explanationDetailsEl.querySelectorAll("button[data-add-verified-skill]").forEach((btn) => {
            btn.addEventListener("click", () => addVerifiedSkillToProfile(btn.dataset.addVerifiedSkill, btn));
          });
        } else {
          explanationDetailsEl.innerHTML = `<p class="text" id="intel-explanation">${utils.escapeHtml(a.explanation || "Compatibility computed deterministically from your saved profile.")}</p>`;
        }
      } else if (explanationEl) {
        explanationEl.textContent = a.explanation || "Compatibility computed from your saved profile.";
      }

      if (sourceNoteEl) {
        if (isAiInferred) {
          sourceNoteEl.textContent = "Compatibility score is calculated deterministically against an AI-inferred role description (not an employer posting) and may not match final employer criteria.";
        } else {
          sourceNoteEl.textContent =
            providerStatus === "generated" && aiExp?.disclaimer
              ? aiExp.disclaimer
              : "Scores are calculated deterministically from your saved profile skills, experience, education, and job description. This estimate is not a hiring guarantee.";
        }
      }

      const matched = a.matching_skills || [];
      const missingAll = a.missing_skills || [];
      if (matchingEl) {
        matchingEl.innerHTML = `
          <span class="compare-title success">${matched.length} matching skill(s)</span>
          ${matchedReq.map((s) => `<span class="skill">${utils.escapeHtml(s)}</span>`).join("")}
          ${matchedPref.map((s) => `<span class="skill" title="Preferred skill matched">${utils.escapeHtml(s)} (preferred)</span>`).join("")}
          ${!matched.length ? `<p class="text text--small">No verified profile or resume skill matches found for this role.</p>` : ""}
        `;
      }
      if (missingEl) {
        missingEl.innerHTML = `
          <span class="compare-title warning">${missingAll.length} gap(s) (${missingReq.length} required, ${missingPref.length} preferred)</span>
          ${missingReq.length ? `<div style="width:100%;font-size:11px;font-weight:600;color:var(--warning,#b45309);margin-bottom:4px;">Required skill gaps</div>${missingReq.map((s) => `<span class="skill skill--gap">${utils.escapeHtml(s)}</span>`).join("")}` : ""}
          ${missingPref.length ? `<div style="width:100%;font-size:11px;font-weight:600;color:var(--text-muted,#64748b);margin:6px 0 4px;">Preferred (optional) gaps</div>${missingPref.map((s) => `<span class="skill skill--gap" style="opacity:0.8;">${utils.escapeHtml(s)}</span>`).join("")}` : ""}
          ${!missingAll.length ? `<p class="text text--small">${scoreStatus === "insufficient_data" ? "No evaluable skill requirements found." : "No missing required or preferred skills detected."}</p>` : ""}
          <p class="text text--small" style="width:100%;">Missing skills reflect gaps against available profile/resume records and are never auto-added.</p>
        `;
      }

      if (extractedReqsEl) {
        const reqs = a.extracted_requirements || job.extracted_requirements;
        if (reqs && (reqs.required_skills?.length || reqs.preferred_skills?.length || reqs.technical_tools?.length)) {
          extractedReqsEl.innerHTML = `
            <hr />
            <div class="compare-columns" style="margin-top:10px;">
              <div>
                <span class="compare-title success">Extracted required skills</span>
                ${(reqs.required_skills || []).length ? reqs.required_skills.map((s) => `<span class="skill">${utils.escapeHtml(s)}</span>`).join("") : `<p class="text text--small">None specified</p>`}
              </div>
              <div>
                <span class="compare-title warning">Extracted preferred skills &amp; tools</span>
                ${(reqs.preferred_skills || []).concat(reqs.technical_tools || []).slice(0, 12).map((s) => `<span class="skill skill--gap">${utils.escapeHtml(s)}</span>`).join("") || `<p class="text text--small">None specified</p>`}
              </div>
            </div>
          `;
        } else {
          extractedReqsEl.innerHTML = "";
        }
      }

      if (resumeRecEl) {
        const rec = a.recommended_resume;
        if (rec) {
          resumeRecEl.innerHTML = `
            <span class="file-icon"><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 2h8l4 4v16H6z" /></svg></span>
            <div>
              <strong>${utils.escapeHtml(rec.name)}</strong>
              <p class="text text--small">${utils.escapeHtml(rec.reason || "Selected from your uploaded resumes")}</p>
            </div>
            <span class="badge badge--success"><span class="badge__dot"></span>Recommended</span>
          `;
        } else {
          resumeRecEl.innerHTML = `
            <span class="file-icon"><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 2h8l4 4v16H6z" /></svg></span>
            <div>
              <strong>No resume uploaded yet</strong>
              <p class="text text--small">Upload a resume in Document Studio to get a recommendation.</p>
            </div>
          `;
        }
      }

      if (expEduEl) {
        const expMeta = a.experience_alignment || {};
        const exps = a.relevant_experience || [];
        const projCount = Number(expMeta.relevant_project_count || 0);
        const eduSummary = a.education_alignment?.summary || a.education_requirements?.summary || "No education entries recorded.";
        expEduEl.innerHTML = `
          <div class="af-item-row">
            <div>
              <strong>Experience alignment (${exps.length} matching role(s)${projCount ? ` · ${projCount} project(s)` : ""})</strong>
              <p class="text text--small">${utils.escapeHtml(expMeta.summary || (exps.length ? exps.map((e) => `${e.title} at ${e.company}`).join(" · ") : "No matching experience entries on your profile."))}</p>
              ${exps.length ? `<p class="text text--small" style="margin-top:4px;">${exps.map((e) => `${utils.escapeHtml(e.title)} (${utils.escapeHtml(e.type || "role")})`).join(" · ")}</p>` : ""}
            </div>
          </div>
          <div class="af-item-row">
            <div>
              <strong>Education alignment</strong>
              <p class="text text--small">${utils.escapeHtml(eduSummary)}</p>
            </div>
          </div>
        `;
      }
    }

    async function runAnalyze(job) {
      if (!job || analyzing) return;
      stopPolling();
      if (!job.description || !job.description.trim()) {
        utils.showBannerMessage(
          alertEl,
          "This job does not have a description yet. Go to Job Workspace and click Generate description or Edit before analyzing.",
          "warning"
        );
        renderAnalysis(job);
        return;
      }
      const targetJobId = job.id;
      const reqToken = ++activeAnalyzeToken;
      analyzing = true;
      utils.setButtonLoading(reanalyzeBtn, true, "Analyzing...");
      try {
        const updated = await api.post(`/jobs/${targetJobId}/analyze`, {});
        const idx = jobs.findIndex((j) => j.id === updated.id);
        if (idx >= 0) jobs[idx] = updated;
        if (reqToken !== activeAnalyzeToken || !selectedJob || selectedJob.id !== targetJobId) return;
        selectedJob = updated;
        renderAnalysis(updated);
      } catch (err) {
        if (reqToken !== activeAnalyzeToken || !selectedJob || selectedJob.id !== targetJobId) return;
        utils.showBannerMessage(alertEl, err.message || "Compatibility analysis failed.", "error");
      } finally {
        if (reqToken === activeAnalyzeToken) {
          analyzing = false;
          utils.setButtonLoading(reanalyzeBtn, false);
        }
      }
    }

    try {
      const [loadedJobs] = await Promise.all([api.get("/jobs/"), loadProfileSkills()]);
      jobs = loadedJobs;
    } catch (err) {
      utils.showBannerMessage(alertEl, err.message || "Could not load saved jobs.", "error");
      return;
    }

    if (!jobs.length) {
      if (titleEl) titleEl.textContent = "No saved jobs yet";
      if (metaEl) metaEl.textContent = "Add a job in Job Workspace to run compatibility analysis.";
      if (selectEl) selectEl.hidden = true;
      if (reanalyzeBtn) reanalyzeBtn.disabled = true;
      if (contentEl) {
        contentEl.innerHTML = `
          <div class="af-empty-state" style="grid-column:1 / -1;">
            <strong>No jobs in your workspace</strong>
            <p>Add a job link or manual job description in Job Workspace first.</p>
            <a class="button button--primary" href="${utils.pageUrl("/job-workspace")}">Go to Job Workspace</a>
          </div>
        `;
      }
      return;
    }

    const params = new URLSearchParams(window.location.search);
    const paramJobId = Number(params.get("job_id"));
    selectedJob = jobs.find((j) => j.id === paramJobId) || jobs[0];

    if (selectEl) {
      selectEl.innerHTML = jobs
        .map((j) => `<option value="${j.id}" ${j.id === selectedJob.id ? "selected" : ""}>${utils.escapeHtml(j.title || j.url || `Job #${j.id}`)}${j.company ? ` — ${utils.escapeHtml(j.company)}` : ""}</option>`)
        .join("");
      selectEl.addEventListener("change", async () => {
        stopPolling();
        activeAnalyzeToken += 1;
        if (analyzing) {
          analyzing = false;
          utils.setButtonLoading(reanalyzeBtn, false);
        }
        const id = Number(selectEl.value);
        selectedJob = jobs.find((j) => j.id === id) || null;
        if (selectedJob && !selectedJob.analysis && selectedJob.description) {
          await runAnalyze(selectedJob);
        } else {
          renderAnalysis(selectedJob);
        }
      });
    }

    reanalyzeBtn?.addEventListener("click", () => runAnalyze(selectedJob));

    if (selectedJob && !selectedJob.analysis && selectedJob.description) {
      await runAnalyze(selectedJob);
    } else {
      renderAnalysis(selectedJob);
    }
  });
})();
