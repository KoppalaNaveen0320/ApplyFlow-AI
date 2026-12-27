/**
 * ApplyFlow AI — Application Review, Draft Persistence & Explicit Approval
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const subtitleEl = document.getElementById("review-subtitle");
    const jobSelect = document.getElementById("review-job-select");
    const saveDraftBtn = document.getElementById("review-save-draft");
    const alertEl = document.getElementById("review-alert");
    const missingEl = document.getElementById("review-missing-alert");
    const candidateFieldsEl = document.getElementById("review-candidate-fields");
    const expFieldsEl = document.getElementById("review-exp-fields");
    const resumeNameEl = document.getElementById("review-resume-name");
    const resumeMetaEl = document.getElementById("review-resume-meta");
    const resumeSelect = document.getElementById("review-resume-select");
    const questionLabel = document.getElementById("review-question-label");
    const answerBox = document.getElementById("review-answer");
    const charCounter = document.getElementById("answer-char-count");
    const prefillBtn = document.getElementById("review-prefill-btn");
    const generateAiBtn = document.getElementById("review-generate-ai-btn");
    const aiBadgeEl = document.getElementById("review-ai-badge");
    const aiStatusTextEl = document.getElementById("review-ai-status-text");
    const aiWarningsEl = document.getElementById("review-ai-warnings");
    const logoEl = document.getElementById("review-company-logo");
    const jobTitleEl = document.getElementById("review-job-title");
    const jobSubEl = document.getElementById("review-job-sub");
    const sumProfileEl = document.getElementById("review-sum-profile");
    const sumResumeEl = document.getElementById("review-sum-resume");
    const sumStatusEl = document.getElementById("review-sum-status");
    const consentEl = document.getElementById("consent");
    const approveBtn = document.getElementById("approve-queue-btn");

    let profile = null;
    let resumes = [];
    let jobs = [];
    let applications = [];
    let selectedJob = null;
    let currentApp = null;
    let busy = false;

    function updateCounter() {
      if (answerBox && charCounter) {
        charCounter.textContent = `${answerBox.value.length} / 500 characters`;
      }
    }
    answerBox?.addEventListener("input", updateCounter);

    function renderProfileBlocks() {
      if (candidateFieldsEl) {
        candidateFieldsEl.innerHTML = `
          <div><span>Full name</span><strong>${utils.escapeHtml(user.full_name || "Missing")}</strong><small>${user.full_name ? "Account verified" : "Add in Settings"}</small></div>
          <div><span>Email</span><strong>${utils.escapeHtml(user.email)}</strong><small>Account verified</small></div>
          <div><span>Location</span><strong>${utils.escapeHtml(profile?.address || "Not specified")}</strong><small>${profile?.address ? "From Career Profile" : "Missing in profile"}</small></div>
          <div><span>Work authorization</span><strong>${utils.escapeHtml(profile?.work_authorization || "Not specified")}</strong><small>${profile?.work_authorization ? "From Career Profile" : "Missing in profile"}</small></div>
        `;
      }
      if (expFieldsEl) {
        const latestExp = (profile?.experiences || [])[0];
        const latestEdu = (profile?.educations || [])[0];
        expFieldsEl.innerHTML = `
          <div><span>Current / recent role</span><strong>${utils.escapeHtml(latestExp ? `${latestExp.title || "Role"} · ${latestExp.company || ""}` : profile?.headline || "Not specified")}</strong><small>${latestExp ? "From Career Profile" : "Add experience"}</small></div>
          <div><span>Experience entries</span><strong>${(profile?.experiences || []).length} role(s)</strong><small>${(profile?.skills || []).length} verified skills</small></div>
          <div><span>Highest education</span><strong>${utils.escapeHtml(latestEdu ? `${latestEdu.degree || "Degree"}${latestEdu.institution ? ` · ${latestEdu.institution}` : ""}` : "Not specified")}</strong><small>${latestEdu ? "From Career Profile" : "Add education"}</small></div>
          <div><span>Notice period</span><strong>${utils.escapeHtml(profile?.notice_period || "Not specified")}</strong><small>${profile?.notice_period ? "From Career Profile" : "Optional"}</small></div>
        `;
      }
      if (sumProfileEl) sumProfileEl.textContent = `${profile?.completeness || 0}%`;

      const warnings = [];
      if (!profile?.address) warnings.push("Location is missing in Career Profile");
      if (!profile?.work_authorization) warnings.push("Work authorization is not specified");
      if (!resumes.length) warnings.push("No resume uploaded in Document Studio");
      if (warnings.length) {
        utils.showBannerMessage(missingEl, `Missing information: ${warnings.join(" · ")}.`, "warning");
      } else {
        utils.showBannerMessage(missingEl, "");
      }
    }

    function renderResumePicker() {
      if (!resumeSelect) return;
      if (!resumes.length) {
        resumeSelect.innerHTML = `<option value="">No resumes uploaded</option>`;
        if (resumeNameEl) resumeNameEl.textContent = "No resume available";
        if (resumeMetaEl) resumeMetaEl.textContent = "Upload a resume in Document Studio before approving.";
        if (sumResumeEl) sumResumeEl.textContent = "Missing";
        return;
      }

      const recId = selectedJob?.analysis?.recommended_resume?.id;
      const preferredId = currentApp?.selected_resume_id || recId || resumes.find((r) => r.is_default)?.id || resumes[0].id;

      resumeSelect.innerHTML = resumes
        .map((r) => {
          const tags = [];
          if (r.id === recId) tags.push("Recommended");
          if (r.is_default) tags.push("Default");
          const suffix = tags.length ? ` (${tags.join(", ")})` : "";
          return `<option value="${r.id}" ${r.id === preferredId ? "selected" : ""}>${utils.escapeHtml(r.original_name || r.filename)}${suffix}</option>`;
        })
        .join("");

      const syncResumeLabels = () => {
        const chosen = resumes.find((r) => r.id === Number(resumeSelect.value));
        if (chosen) {
          if (resumeNameEl) resumeNameEl.textContent = chosen.original_name || chosen.filename;
          if (resumeMetaEl) {
            const isRec = chosen.id === recId;
            resumeMetaEl.textContent = `${isRec ? "Recommended for this role · " : ""}${utils.formatBytes(chosen.size_bytes)}`;
          }
          if (sumResumeEl) {
            const fname = chosen.original_name || chosen.filename;
            sumResumeEl.textContent = fname;
            sumResumeEl.setAttribute("title", fname);
          }
        }
      };
      resumeSelect.onchange = syncResumeLabels;
      syncResumeLabels();
    }

    function selectJobAndDraft(job, requestedId = null) {
      selectedJob = job;
      currentApp = applications.find(a => a.job_id === job?.id && a.id === requestedId)
        || applications.find(a => a.job_id === job?.id) || null;
      hasGeneratedAiOnce = false;
      if (generateAiBtn) generateAiBtn.textContent = "Generate AI answer";

      if (!job) {
        if (subtitleEl) subtitleEl.textContent = "Add a job in Job Workspace before creating an application.";
        if (jobTitleEl) jobTitleEl.textContent = "No job selected";
        return;
      }

      const comp = job.company || "Company";
      if (subtitleEl) {
        subtitleEl.textContent = `${job.title || "Untitled role"} · ${comp} · No information will be submitted without your explicit approval.`;
      }
      if (logoEl) logoEl.textContent = utils.initials(comp, "JB");
      if (jobTitleEl) jobTitleEl.textContent = job.title || "Untitled role";
      if (jobSubEl) jobSubEl.textContent = [comp, job.location].filter(Boolean).join(" · ");
      if (questionLabel) questionLabel.textContent = `Why are you interested in ${comp}?`;

      const savedAnswer = currentApp?.answers?.why_company || "";
      if (answerBox) {
        answerBox.value = savedAnswer;
        updateCounter();
      }

      if (sumStatusEl) {
        sumStatusEl.textContent = currentApp ? currentApp.status.replace(/_/g, " ") : "New draft";
      }
      if (consentEl) {
        consentEl.checked = false;
      }
      if (aiWarningsEl) aiWarningsEl.innerHTML = "";
      if (aiBadgeEl) {
        aiBadgeEl.className = "badge badge--info";
        aiBadgeEl.innerHTML = `<span class="badge__dot"></span>Draft answer`;
      }
      if (aiStatusTextEl) {
        aiStatusTextEl.textContent = "Grounded in your verified Career Profile";
      }

      renderResumePicker();
    }

    async function ensureDraftSaved() {
      if (!selectedJob) throw new Error("Please select a job first.");
      const selectedResumeId = resumeSelect?.value ? Number(resumeSelect.value) : null;
      const answers = { why_company: (answerBox?.value || "").trim() };

      if (currentApp) {
        currentApp = await api.patch(`/applications/${currentApp.id}`, {
          selected_resume_id: selectedResumeId,
          answers,
        });
      } else {
        currentApp = await api.post("/applications/", {
          job_id: selectedJob.id,
          company: selectedJob.company,
          title: selectedJob.title,
          job_url: selectedJob.url,
          selected_resume_id: selectedResumeId,
          answers,
        });
        applications.unshift(currentApp);
      }
      const index = applications.findIndex(a => a.id === currentApp.id);
      if (index >= 0) applications[index] = currentApp;
      if (sumStatusEl) sumStatusEl.textContent = currentApp.status.replace(/_/g, " ");
      return currentApp;
    }

    prefillBtn?.addEventListener("click", () => {
      if (!selectedJob || !answerBox) return;
      const skillsList = (profile?.skills || []).slice(0, 4).map((s) => s.name).join(", ");
      const role = selectedJob.title || "this role";
      const comp = selectedJob.company || "your team";
      const parts = [
        `I am excited to apply for the ${role} position at ${comp}.`,
        profile?.headline ? `My background as a ${profile.headline}` : "My background",
        skillsList ? `with experience in ${skillsList} aligns closely with the role's requirements.` : "aligns well with the role's needs.",
      ];
      answerBox.value = parts.join(" ").slice(0, 500);
      updateCounter();
    });

    let hasGeneratedAiOnce = false;
    generateAiBtn?.addEventListener("click", async () => {
      if (busy || !selectedJob || !answerBox) return;
      utils.showBannerMessage(alertEl, "");
      if (aiWarningsEl) aiWarningsEl.innerHTML = "";
      busy = true;
      if (jobSelect) jobSelect.disabled = true;
      utils.setButtonLoading(generateAiBtn, true, "Generating...");
      try {
        const originalAnswer = answerBox.value;
        const res = await api.post("/applications/generate-answer", {
          job_id: selectedJob.id,
          application_id: currentApp?.id || null,
          question: questionLabel?.textContent || "",
          regenerate: hasGeneratedAiOnce,
        });

        if (res.ai_provider_status === "generated" && res.draft_answer) {
          if (answerBox.value !== originalAnswer) {
            utils.showBannerMessage(aiWarningsEl || alertEl, "Kept your edits. Request the draft again when ready.", "info");
            return;
          }
          hasGeneratedAiOnce = true;
          answerBox.value = res.draft_answer.slice(0, 500);
          updateCounter();
          generateAiBtn.textContent = "Regenerate AI answer";
          if (aiBadgeEl) {
            aiBadgeEl.className = "badge badge--success";
            aiBadgeEl.innerHTML = `<span class="badge__dot"></span>AI-assisted draft`;
          }
          if (aiStatusTextEl) {
            aiStatusTextEl.textContent = `Local draft for review (${res.ai_model || "configured model"}) · Edit freely before saving`;
          }
          if (res.missing_information?.length && aiWarningsEl) {
            utils.showBannerMessage(
              aiWarningsEl,
              `Missing profile details noted: ${res.missing_information.join(" · ")}`,
              "warning"
            );
          }
        } else {
          if (aiBadgeEl) {
            aiBadgeEl.className = "badge badge--warning";
            aiBadgeEl.innerHTML = `<span class="badge__dot"></span>AI unavailable`;
          }
          if (aiStatusTextEl) {
            aiStatusTextEl.textContent = res.detail || "AI answer generation is currently unavailable.";
          }
          utils.showBannerMessage(
            aiWarningsEl || alertEl,
            res.detail || "Local AI is unavailable. Use 'Draft from profile' or write your answer manually.",
            "info"
          );
        }
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Failed to generate AI draft.", "error");
      } finally {
        busy = false;
        if (jobSelect) jobSelect.disabled = false;
        utils.setButtonLoading(generateAiBtn, false);
        if (hasGeneratedAiOnce && generateAiBtn) {
          generateAiBtn.textContent = "Regenerate AI answer";
        }
      }
    });

    saveDraftBtn?.addEventListener("click", async () => {
      if (busy) return;
      utils.showBannerMessage(alertEl, "");
      busy = true;
      if (jobSelect) jobSelect.disabled = true;
      utils.setButtonLoading(saveDraftBtn, true, "Saving...");
      try {
        await ensureDraftSaved();
        utils.showBannerMessage(alertEl, "Draft saved to your application records.", "success");
        window.ApplyFlow.notify("Draft saved", "Your application draft is persisted.");
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Failed to save draft.", "error");
      } finally {
        busy = false;
        if (jobSelect) jobSelect.disabled = false;
        utils.setButtonLoading(saveDraftBtn, false);
      }
    });

    approveBtn?.addEventListener("click", async () => {
      if (busy) return;
      utils.showBannerMessage(alertEl, "");
      if (!consentEl?.checked) {
        utils.showBannerMessage(alertEl, "Please check the confirmation box to explicitly approve this application.", "warning");
        consentEl?.focus();
        return;
      }
      const selectedResumeId = resumeSelect?.value ? Number(resumeSelect.value) : null;
      if (!selectedResumeId) {
        utils.showBannerMessage(alertEl, "Please upload and select a resume before approving.", "error");
        return;
      }

      busy = true;
      if (jobSelect) jobSelect.disabled = true;
      utils.setButtonLoading(approveBtn, true, "Approving...");
      try {
        const draft = await ensureDraftSaved();
        if (draft.status !== "draft" && draft.status !== "requires_action") {
          utils.showBannerMessage(alertEl, `This application is already in '${draft.status}' status.`, "info");
          return;
        }
        await api.post(`/applications/${draft.id}/approve`, {
          consent_confirmed: true,
          selected_resume_id: selectedResumeId,
          answers: { why_company: (answerBox?.value || "").trim() },
          idempotency_key: `approve-${draft.id}`,
        });
        window.location.href = utils.pageUrl("/applications?tab=active-queue");
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Could not approve application.", "error");
      } finally {
        busy = false;
        if (jobSelect) jobSelect.disabled = false;
        utils.setButtonLoading(approveBtn, false);
      }
    });

    try {
      [profile, resumes, jobs, applications] = await Promise.all([
        api.get("/profile/"),
        api.get("/documents/?category=resume"),
        api.get("/jobs/"),
        api.get("/applications/"),
      ]);
    } catch (err) {
      utils.showBannerMessage(alertEl, err.message || "Failed to load review data.", "error");
      return;
    }

    renderProfileBlocks();

    if (!jobs.length) {
      if (jobSelect) jobSelect.hidden = true;
      if (saveDraftBtn) saveDraftBtn.disabled = true;
      if (approveBtn) approveBtn.disabled = true;
      utils.showBannerMessage(alertEl, "You have no saved jobs yet. Add a job in Job Workspace first.", "warning");
      selectJobAndDraft(null);
      return;
    }

    const params = new URLSearchParams(window.location.search);
    const paramJobId = Number(params.get("job_id"));
    const paramAppId = Number(params.get("app_id"));
    let initialJob = jobs.find((j) => j.id === paramJobId);
    if (!initialJob && paramAppId) {
      const appMatch = applications.find((a) => a.id === paramAppId);
      if (appMatch) initialJob = jobs.find((j) => j.id === appMatch.job_id);
    }
    initialJob = initialJob || jobs[0];

    if (jobSelect) {
      jobSelect.innerHTML = jobs
        .map((j) => `<option value="${j.id}" ${j.id === initialJob.id ? "selected" : ""}>${utils.escapeHtml(j.title || j.url || `Job #${j.id}`)}${j.company ? ` — ${utils.escapeHtml(j.company)}` : ""}</option>`)
        .join("");
      jobSelect.addEventListener("change", () => {
        const j = jobs.find((x) => x.id === Number(jobSelect.value));
        selectJobAndDraft(j || null);
      });
    }

    selectJobAndDraft(initialJob, paramAppId);
  });
})();
