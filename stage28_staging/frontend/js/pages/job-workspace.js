/**
 * ApplyFlow AI — Job Workspace (Batch URL Validation, Smart Extraction, AI-Inferred Description, Fit & CRUD)
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const textarea = document.getElementById("job-urls");
    const capacityEl = document.getElementById("workspace-capacity");
    const validEl = document.getElementById("count-valid");
    const duplicateEl = document.getElementById("count-duplicate");
    const invalidEl = document.getElementById("count-invalid");
    const clearBtn = document.getElementById("clear-urls-btn");
    const submitUrlsBtn = document.getElementById("start-analysis-btn");
    const manualBtn = document.getElementById("jw-manual-btn");
    const importBtn = document.getElementById("jw-import-csv-btn");
    const importInput = document.getElementById("jw-import-input");
    const alertEl = document.getElementById("jw-alert");
    const searchInput = document.getElementById("jw-search");
    const sortSelect = document.getElementById("jw-sort");
    const filterSelect = document.getElementById("jw-filter-status");
    const totalBadge = document.getElementById("jw-total-badge");
    const rowsEl = document.getElementById("jw-table-rows");
    const splitEl = document.getElementById("jw-split");
    const inspectorEl = document.getElementById("jw-inspector");

    const PAGE_SIZE = 25;
    let jobs = [];
    let jobsTotal = 0;
    let jobsOffset = 0;
    let selectedJobId = null;
    let submittingBatch = false;
    const activeJobIds = new Set();
    let pagEl = document.getElementById("jw-pagination");
    if (!pagEl && rowsEl?.parentElement) {
      pagEl = document.createElement("div");
      pagEl.id = "jw-pagination";
      rowsEl.insertAdjacentElement("afterend", pagEl);
    }

    function normalizeClientUrl(raw) {
      try {
        const u = new URL(raw.trim());
        if (u.protocol !== "http:" && u.protocol !== "https:") return null;
        return u.href.replace(/\/+$/, "").toLowerCase();
      } catch {
        return null;
      }
    }

    function sourceMeta(job) {
      const meta = job?.extraction_metadata || {};
      const src = job?.description_source || meta.source_classification || (job?.extraction_status === "ai_inferred" ? "ai_inferred" : null);
      if (src === "employer_verified") {
        return { label: "Employer verified", badgeClass: "badge--success", note: "Extracted from identifiable employer job posting or document." };
      }
      if (src === "ai_inferred") {
        return { label: "AI inferred", badgeClass: "badge--info", note: "AI-INFERRED – NOT VERIFIED BY EMPLOYER. Review before applying." };
      }
      if (src === "user_provided") {
        return { label: "User provided", badgeClass: "badge--neutral", note: "Entered or edited manually by you." };
      }
      if (job?.extraction_status === "partial") {
        return { label: "Partially verified", badgeClass: "badge--warning", note: meta.error_reason || "Public page extracted partial fields; generate an AI-inferred description or paste the official posting." };
      }
      if (job?.extraction_status === "redirect_failed" || job?.extraction_status === "network_timeout") {
        return { label: "Access restricted", badgeClass: "badge--warning", note: meta.error_reason || "Target link could not be fetched." };
      }
      return { label: "Unverified", badgeClass: "badge--warning", note: meta.error_reason || "Enter a job title for AI inference or paste an official posting." };
    }

    function urlStatusMeta(status, validation = null) {
      const s = String(status || "unknown").toLowerCase();
      if (s === "valid") {
        return { cls: "badge--success", label: "Link reachable", message: validation?.message || "Link is reachable." };
      }
      if (s === "invalid") {
        return { cls: "badge--danger", label: "Invalid link", message: validation?.message || "This URL does not appear to exist." };
      }
      if (s === "unreachable") {
        return { cls: "badge--warning", label: "Unreachable", message: validation?.message || "Could not verify this link. Check your connection or try again." };
      }
      if (s === "inaccessible") {
        return { cls: "badge--warning", label: "Unreachable", message: validation?.message || "Could not reach this website. Verify the link opens in your browser or enter job details manually." };
      }
      if (s === "pending") {
        return { cls: "badge--info", label: "Checking link…", message: "Validation is still running." };
      }
      return { cls: "badge--warning", label: "Unverified", message: validation?.message || "The website prevents automated verification. Open the link to verify manually." };
    }

    function urlStatusBadge(job) {
      if (!job?.url) {
        return `<span class="badge badge--neutral"><span class="badge__dot"></span>Manual entry</span>`;
      }
      const m = urlStatusMeta(job.url_status, job.extraction_metadata?.url_validation);
      return `<span class="badge ${m.cls}" title="${utils.escapeHtml(m.message)}"><span class="badge__dot"></span>${utils.escapeHtml(m.label)}</span>`;
    }

    function extractionBadge(job, isBusy) {
      if (isBusy) {
        return `<span class="badge badge--info"><span class="badge__dot"></span>Extracting job information</span>`;
      }
      const st = job?.extraction_status || "pending";
      const map = {
        completed: { cls: "badge--success", text: "Description found" },
        ai_inferred: { cls: "badge--info", text: "AI-inferred description" },
        partial: { cls: "badge--warning", text: "Partially extracted" },
        title_required: { cls: "badge--warning", text: "Manual title required" },
        auth_required: { cls: "badge--warning", text: "Authentication required" },
        captcha_restricted: { cls: "badge--warning", text: "CAPTCHA restricted" },
        redirect_failed: { cls: "badge--danger", text: "Redirect failed" },
        network_timeout: { cls: "badge--warning", text: "Network timeout" },
        unsupported_format: { cls: "badge--danger", text: "Unsupported format" },
        failed: { cls: "badge--warning", text: !job?.title ? "Manual title required" : "Extraction failed" },
        pending: { cls: "badge--neutral", text: "Queued" },
      };
      const cfg = map[st] || map.pending;
      return `<span class="badge ${cfg.cls}"><span class="badge__dot"></span>${cfg.text}</span>`;
    }

    function openExtractedDetailsModal(job) {
      const meta = job?.extraction_metadata || {};
      const src = sourceMeta(job);
      const reqs = job?.extracted_requirements || {};
      const fieldsOk = (meta.fields_extracted || []).join(", ") || "None";
      const fieldsMissing = (meta.fields_unavailable || []).join(", ") || "None";
      const safeHref = job?.url && utils.isValidHttpUrl(job.url) ? utils.escapeHtml(job.url) : null;

      utils.openModal({
        title: `Extracted details — ${job.title || `Job #${job.id}`}`,
        subtitle: `${meta.platform || job.source || "Web"} · ${meta.url_type || job.url_classification || "generic"}`,
        confirmText: job.description ? "Analyze compatibility" : "Edit / Generate",
        cancelText: "Close",
        bodyHtml: `
          <div class="af-form-stack">
            <div style="display:flex;gap:8px;flex-wrap:wrap;align-items:center;">
              <span class="badge ${src.badgeClass}"><span class="badge__dot"></span>${utils.escapeHtml(src.label)}</span>
              ${extractionBadge(job, false)}
              ${meta.confidence_level ? `<span class="badge badge--neutral">Confidence: ${utils.escapeHtml(meta.confidence_level)}</span>` : ""}
              ${meta.sections_extracted ? `<span class="badge badge--neutral">Sections scanned: ${Number(meta.sections_extracted)}</span>` : ""}
            </div>
            ${meta.error_reason ? `<div class="af-inline-alert" data-type="warning">${utils.escapeHtml(meta.error_reason)}</div>` : ""}
            <div class="af-form-grid-2" style="font-size:12px;">
              <div><strong>Platform / URL Type:</strong><br />${utils.escapeHtml(meta.platform || job.source || "—")} (${utils.escapeHtml(meta.url_type || job.url_classification || "—")})</div>
              <div><strong>Extraction Method:</strong><br />${utils.escapeHtml(meta.extraction_method || "manual")}</div>
              <div><strong>Content Classification:</strong><br />${utils.escapeHtml(meta.content_classification || "unclassified")}</div>
              <div><strong>Extracted At:</strong><br />${job.extracted_at ? utils.formatDateTime(job.extracted_at) : (meta.extracted_at ? utils.formatDateTime(meta.extracted_at) : "—")}</div>
              <div><strong>Fields Extracted:</strong><br />${utils.escapeHtml(fieldsOk)}</div>
              <div><strong>Unavailable Fields:</strong><br />${utils.escapeHtml(fieldsMissing)}</div>
              ${meta.canonical_url && meta.canonical_url !== job.url ? `<div style="grid-column:1 / -1;"><strong>Resolved Canonical URL${meta.redirect_count ? ` (${Number(meta.redirect_count)} redirect${Number(meta.redirect_count) === 1 ? "" : "s"})` : ""}:</strong><br /><span style="word-break:break-all;">${utils.escapeHtml(meta.canonical_url)}</span></div>` : ""}
              ${meta.form_title ? `<div><strong>Form Title:</strong><br />${utils.escapeHtml(meta.form_title)}</div>` : ""}
              ${(meta.screening_topics || []).length ? `<div><strong>Form Sections:</strong><br />${utils.escapeHtml(meta.screening_topics.join(", "))}</div>` : ""}
              ${meta.work_mode || meta.employment_type ? `<div><strong>Work Mode / Type:</strong><br />${utils.escapeHtml([meta.work_mode, meta.employment_type].filter(Boolean).join(" · "))}</div>` : ""}
              ${meta.salary_or_compensation || meta.application_deadline ? `<div><strong>Compensation / Deadline:</strong><br />${utils.escapeHtml([meta.salary_or_compensation, meta.application_deadline].filter(Boolean).join(" · "))}</div>` : ""}
            </div>
            ${(reqs.required_skills || []).length ? `<div><strong style="font-size:12px;">Extracted required skills</strong><div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:6px;">${reqs.required_skills.map((s) => `<span class="skill">${utils.escapeHtml(s)}</span>`).join("")}</div></div>` : ""}
            ${safeHref ? `<div><a class="inline-link" href="${safeHref}" target="_blank" rel="noopener noreferrer">View source URL &rarr;</a></div>` : ""}
          </div>
        `,
        onConfirm: async () => {
          if (job.description) {
            window.location.href = utils.pageUrl(`/ai-job-intelligence?job_id=${job.id}`);
          } else {
            openJobModal(job, { autoGenerate: true });
          }
        },
      });
    }

    function evaluateUrls() {
      if (!textarea) return { valid: [], dupCount: 0, invalidCount: 0, total: 0 };
      const lines = textarea.value
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean);

      if (capacityEl) capacityEl.textContent = `${lines.length} / 25`;

      const seen = new Set();
      const valid = [];
      let dupCount = 0;
      let invalidCount = 0;

      lines.forEach((line) => {
        const norm = normalizeClientUrl(line);
        if (!norm) {
          invalidCount += 1;
        } else if (seen.has(norm)) {
          dupCount += 1;
        } else {
          seen.add(norm);
          valid.push(line);
        }
      });

      if (validEl) validEl.textContent = `${valid.length} valid`;
      if (duplicateEl) duplicateEl.textContent = `${dupCount} duplicate`;
      if (invalidEl) invalidEl.textContent = `${invalidCount} invalid`;
      return { valid, dupCount, invalidCount, total: lines.length };
    }

    let listRequest = 0;
    async function loadJobs(resetPage = false) {
      const request = ++listRequest;
      rowsEl?.setAttribute("aria-busy", "true");
      if (resetPage) jobsOffset = 0;
      try {
        const params = new URLSearchParams();
        if (searchInput?.value.trim()) params.set("search", searchInput.value.trim());
        params.set("sort", sortSelect?.value || "newest");
        if (filterSelect?.value) params.set("extraction_status", filterSelect.value);
        params.set("limit", String(PAGE_SIZE));
        params.set("offset", String(jobsOffset));
        const res = await api.getWithMeta(`/jobs/?${params.toString()}`);
        if (request !== listRequest) return;
        jobs = res.data;
        jobsTotal = res.total;
        if (jobsTotal > 0 && jobs.length === 0 && jobsOffset > 0) {
          jobsOffset = Math.max(0, Math.floor((jobsTotal - 1) / PAGE_SIZE) * PAGE_SIZE);
          return loadJobs(false);
        }
        window.ApplyFlow.state.setState({ jobs });
        renderTable();
      } catch (err) {
        if (request !== listRequest) return;
        utils.showBannerMessage(alertEl, err.message || "Failed to load saved jobs.", "error"); 
      } finally {
        if (request === listRequest) rowsEl?.removeAttribute("aria-busy");
      }
    }

    function openCandidateFitModal(job) {
      const fit = job?.candidate_fit_summary;
      const reqs = job?.extracted_requirements;
      const det = job?.analysis || {};
      if (!fit) {
        window.location.href = utils.pageUrl(`/ai-job-intelligence?job_id=${job.id}`);
        return;
      }
      const matchedList = det.matching_skills !== undefined ? (det.matching_skills || []) : (fit.matching_skills || []);
      const missingReqList = det.missing_required_skills !== undefined ? (det.missing_required_skills || []) : (fit.missing_required_skills || fit.missing_skills || []);
      const missingPrefList = det.missing_preferred_skills !== undefined ? (det.missing_preferred_skills || []) : (fit.missing_preferred_skills || []);
      const meta = sourceMeta(job);
      const listHtml = (items, emptyText, tagClass = "skill") =>
        items && items.length
          ? `<div style="display:flex;flex-wrap:wrap;gap:6px;">${items.map((s) => `<span class="${tagClass}">${utils.escapeHtml(s)}</span>`).join("")}</div>`
          : `<p class="text text--small">${utils.escapeHtml(emptyText)}</p>`;

      const bulletHtml = (items, emptyText) =>
        items && items.length
          ? `<ul style="margin:6px 0 0 18px;font-size:13px;line-height:1.5;">${items.map((x) => `<li>${utils.escapeHtml(x)}</li>`).join("")}</ul>`
          : `<p class="text text--small">${utils.escapeHtml(emptyText)}</p>`;

      utils.openModal({
        title: `Candidate Fit — ${job.title || `Job #${job.id}`}`,
        subtitle: job.company ? `${job.company}${job.location ? ` · ${job.location}` : ""}` : "Separate Role Expectations & Verified Candidate Assessment",
        confirmText: "Open Full Intelligence",
        cancelText: "Close",
        bodyHtml: `
          <div class="af-form-stack">
            <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;">
              <span class="badge ${meta.badgeClass}"><span class="badge__dot"></span>${utils.escapeHtml(meta.label)} description</span>
              ${fit.resume_used ? `<span class="badge badge--neutral">Resume: ${utils.escapeHtml(fit.resume_used)}${fit.resume_text_extracted ? " (extracted)" : " (metadata only)"}</span>` : ""}
            </div>
            <div class="af-inline-alert" data-type="${job.description_source === "ai_inferred" ? "warning" : "info"}">
              ${utils.escapeHtml(fit.disclaimer || meta.note)}
            </div>

            <div>
              <strong>A. Role Summary &amp; Requirements (${utils.escapeHtml(meta.label)})</strong>
              <p class="text text--small" style="margin-top:4px;">Required skills:</p>
              ${listHtml(reqs?.required_skills, "No specific required skills extracted.")}
              ${reqs?.preferred_skills?.length ? `<p class="text text--small" style="margin-top:6px;">Preferred skills:</p>${listHtml(reqs.preferred_skills, "", "skill skill--gap")}` : ""}
            </div>

            <hr />

            <div>
              <strong>B. Personalized Candidate Fit Summary (Verified Profile &amp; Resume)</strong>
              <p class="text" style="margin-top:6px;">${utils.escapeHtml(fit.fit_summary || "")}</p>
            </div>

            <div>
              <strong style="font-size:12px;">Matching verified skills (${matchedList.length})</strong>
              ${listHtml(matchedList, "No direct skill overlaps verified yet.")}
            </div>

            <div>
              <strong style="font-size:12px;">Missing required skills (${missingReqList.length})</strong>
              ${listHtml(missingReqList, "No missing required skills detected.", "skill skill--gap")}
              ${missingPrefList.length ? `<p class="text text--small" style="margin-top:6px;">Missing preferred (optional) skills (${missingPrefList.length}):</p>${listHtml(missingPrefList, "", "skill skill--gap")}` : ""}
            </div>

            <div>
              <strong style="font-size:12px;">Experience &amp; project highlights</strong>
              ${bulletHtml(fit.experience_and_projects_highlights, "Add work experience or projects in Career Profile for deeper highlights.")}
            </div>

            <div>
              <strong style="font-size:12px;">Unverified qualifications &amp; improvement suggestions</strong>
              ${bulletHtml([...(fit.unverified_qualifications || []), ...(fit.improvement_suggestions || [])], "None noted.")}
            </div>
          </div>
        `,
        onConfirm: async () => {
          window.location.href = utils.pageUrl(`/ai-job-intelligence?job_id=${job.id}`);
        },
      });
    }

    function openJobModal(existing = null, options = {}) {
      const isEdit = Boolean(existing);
      let currentJob = existing ? { ...existing } : null;
      let generating = false;

      const initialMeta = sourceMeta(currentJob);
      const extMeta = currentJob?.extraction_metadata || {};
      const confBadgeHtml = extMeta.confidence_level
        ? `<span class="badge badge--neutral" id="jm-confidence-badge">Confidence: ${utils.escapeHtml(extMeta.confidence_level)}</span>`
        : "";
      const resolvedNote = extMeta.canonical_url && currentJob?.url && extMeta.canonical_url !== currentJob.url
        ? `Resolved: ${extMeta.canonical_url}`
        : "";
      const { backdrop } = utils.openModal({
        title: isEdit ? "Edit & generate job details" : "Add job manually",
        subtitle: !currentJob?.description && extMeta.error_reason
          ? extMeta.error_reason
          : (resolvedNote || initialMeta.note),
        confirmText: isEdit ? "Save changes" : "Save job",
        bodyHtml: `
          <div class="af-form-stack">
            <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
              <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
                <span class="badge ${initialMeta.badgeClass}" id="jm-source-badge"><span class="badge__dot"></span>${utils.escapeHtml(initialMeta.label)}</span>
                ${confBadgeHtml}
              </div>
              ${isEdit ? `<button type="button" class="button button--secondary" id="jm-generate-btn">${currentJob?.description_source === "ai_inferred" ? "Regenerate AI description" : "Generate AI description"}</button>` : ""}
            </div>
            <div id="jm-modal-alert"></div>
            <div class="af-form-grid-2">
              <label>Job title<input id="jm-title" value="${utils.escapeHtml(currentJob?.title || "")}" placeholder="e.g. Senior Backend Engineer" /></label>
              <label>Company<input id="jm-company" value="${utils.escapeHtml(currentJob?.company || "")}" placeholder="e.g. Acme Corp" /></label>
              <label>Location<input id="jm-location" value="${utils.escapeHtml(currentJob?.location || "")}" placeholder="Remote, US" /></label>
              <label>Source<input id="jm-source" value="${utils.escapeHtml(currentJob?.source || "")}" placeholder="Google Forms, LinkedIn, Company site" /></label>
            </div>
            <div>
              <label for="jm-url">Job URL (optional)</label>
              <div style="display:flex;gap:8px;align-items:center;margin-top:4px;">
                <input id="jm-url" type="url" value="${utils.escapeHtml(currentJob?.url || "")}" placeholder="https://..." style="flex:1;min-width:0;" />
                <button type="button" class="button button--secondary" id="jm-verify-url-btn" style="white-space:nowrap;">Verify link</button>
              </div>
              <div id="jm-url-status" style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px;font-size:12px;"></div>
            </div>
            <label>Application deadline (optional)
              <div style="display:flex;gap:8px;align-items:center;">
                <input id="jm-deadline" type="datetime-local" value="${utils.escapeHtml(utils.toDatetimeLocalValue(currentJob?.application_deadline))}" style="flex:1;" />
                <button type="button" class="button button--secondary" id="jm-deadline-clear">Clear</button>
              </div>
            </label>
            <label>Job description<textarea id="jm-desc" rows="7" placeholder="Enter a job title above and click Generate AI description, or paste an employer posting here...">${utils.escapeHtml(currentJob?.description || "")}</textarea></label>
            <p class="text text--small" id="jm-desc-hint">${utils.escapeHtml(initialMeta.note)}</p>
          </div>
        `,
        onConfirm: async (modalEl) => {
          if (generating) {
            throw new Error("Please wait for AI generation to finish before saving.");
          }
          const descVal = modalEl.querySelector("#jm-desc").value.trim() || null;
          const deadlineLocal = modalEl.querySelector("#jm-deadline")?.value || "";
          const payload = {
            title: modalEl.querySelector("#jm-title").value.trim() || null,
            company: modalEl.querySelector("#jm-company").value.trim() || null,
            location: modalEl.querySelector("#jm-location").value.trim() || null,
            source: modalEl.querySelector("#jm-source").value.trim() || null,
            url: modalEl.querySelector("#jm-url").value.trim() || null,
            description: descVal,
            application_deadline: utils.fromDatetimeLocalValue(deadlineLocal),
          };
          if (!payload.url && !payload.title && !payload.description) {
            throw new Error("Provide a job URL or a title and description.");
          }
          if (isEdit) {
            // Preserve employer_verified if untouched, preserve ai_inferred if user only refined AI text, else mark user_provided
            if (descVal && currentJob?.description_source === "ai_inferred") {
              payload.description_source = descVal.startsWith("[AI-INFERRED") ? "ai_inferred" : "user_provided";
            } else if (descVal && currentJob?.description_source === "employer_verified" && descVal === (currentJob.description || "").trim()) {
              payload.description_source = "employer_verified";
            }
            await api.patch(`/jobs/${currentJob.id}`, payload);
          } else {
            payload.extract = !payload.description && (Boolean(payload.url) || Boolean(payload.title));
            await api.post("/jobs/", payload);
          }
          await loadJobs();
          if (window.ApplyFlow?.syncNotificationDot) window.ApplyFlow.syncNotificationDot();
          window.ApplyFlow.notify("Saved", isEdit ? "Job updated." : "Job added to workspace.");
        },
      });

      backdrop.querySelector("#jm-deadline-clear")?.addEventListener("click", () => {
        const dl = backdrop.querySelector("#jm-deadline");
        if (dl) dl.value = "";
      });

      const genBtn = backdrop.querySelector("#jm-generate-btn");
      const modalAlert = backdrop.querySelector("#jm-modal-alert");
      const sourceBadge = backdrop.querySelector("#jm-source-badge");
      const hintEl = backdrop.querySelector("#jm-desc-hint");
      const titleInput = backdrop.querySelector("#jm-title");
      const companyInput = backdrop.querySelector("#jm-company");
      const locationInput = backdrop.querySelector("#jm-location");
      const urlInput = backdrop.querySelector("#jm-url");
      const verifyUrlBtn = backdrop.querySelector("#jm-verify-url-btn");
      const urlStatusEl = backdrop.querySelector("#jm-url-status");
      const descInput = backdrop.querySelector("#jm-desc");

      function renderUrlStatus(status, validation = null) {
        if (!urlStatusEl) return;
        const val = urlInput?.value.trim() || "";
        if (!val) {
          urlStatusEl.innerHTML = `<span class="text text--small">No external URL — saved as manual entry.</span>`;
          return;
        }
        const m = urlStatusMeta(status, validation);
        const checkedTxt = validation?.checked_at ? ` · Checked ${utils.formatRelativeTime(validation.checked_at)}` : "";
        const canonicalTxt = validation?.final_url && validation.final_url !== val
          ? ` · Resolves to ${validation.final_url.slice(0, 72)}${validation.final_url.length > 72 ? "…" : ""}`
          : "";
        urlStatusEl.innerHTML = `<span class="badge ${m.cls}"><span class="badge__dot"></span>${utils.escapeHtml(m.label)}</span><span class="text text--small">${utils.escapeHtml(m.message + checkedTxt + canonicalTxt)}</span>`;
      }

      if (currentJob?.url) {
        renderUrlStatus(currentJob.url_status, currentJob.extraction_metadata?.url_validation || null);
      } else {
        renderUrlStatus(null);
      }

      urlInput?.addEventListener("input", () => {
        if (!urlInput.value.trim()) renderUrlStatus(null);
        else renderUrlStatus("unknown", { message: "URL edited — click Verify link or Save to re-check reachability." });
      });

      verifyUrlBtn?.addEventListener("click", async () => {
        const raw = urlInput?.value.trim() || "";
        if (!raw) {
          renderUrlStatus(null);
          return;
        }
        renderUrlStatus("pending");
        utils.setButtonLoading(verifyUrlBtn, true, "Checking...");
        try {
          const res = await api.post("/jobs/validate-url", { url: raw, check_reachability: true });
          renderUrlStatus(res.status, res);
          if (currentJob) {
            currentJob.url_status = res.status;
          }
        } catch (err) {
          renderUrlStatus("unreachable", { message: err.message || "Could not verify this link. Check your connection or try again." });
        } finally {
          utils.setButtonLoading(verifyUrlBtn, false);
        }
      });

      const isVerifiedEmployer = currentJob?.description_source === "employer_verified";
      if (isVerifiedEmployer && genBtn) {
        genBtn.textContent = "Generate separate AI draft";
        genBtn.dataset.originalHtml = "Generate separate AI draft";
        genBtn.title = "Preserves the employer-verified posting and shows a separate AI-inferred draft.";
      }

      async function runSmartGeneration({ regenerate = false, tryExtractFirst = true } = {}) {
        if (!currentJob || generating) return;
        generating = true;
        const previousDesc = descInput.value;
        const loadingMsg = tryExtractFirst && !regenerate
          ? "Connecting to local AI (Ollama) and checking link extraction…"
          : "Generation in progress via local Ollama (qwen2.5:3b)…";
        utils.showBannerMessage(modalAlert, loadingMsg, "info");
        utils.setButtonLoading(genBtn, true, "Generating...");
        try {
          const extMetaLocal = currentJob?.extraction_metadata || {};
          const qList = Array.isArray(extMetaLocal.applicant_questions) ? extMetaLocal.applicant_questions : (Array.isArray(extMetaLocal.form_questions) ? extMetaLocal.form_questions : null);
          const draftOnly = Boolean(currentJob?.description_source === "employer_verified");
          const res = await api.post(`/jobs/${currentJob.id}/generate-description`, {
            title: titleInput.value.trim() || null,
            company: companyInput.value.trim() || null,
            location: locationInput.value.trim() || null,
            source: backdrop.querySelector("#jm-source")?.value.trim() || null,
            existing_description: (!draftOnly && descInput.value.trim() && currentJob?.description_source !== "ai_inferred") ? descInput.value.trim() : null,
            applicant_questions: qList,
            try_extract_first: draftOnly ? false : tryExtractFirst,
            regenerate,
            draft_only: draftOnly,
          });
          currentJob = res.job;
          if (res.job?.title) titleInput.value = res.job.title;
          if (res.job?.company) companyInput.value = res.job.company;
          if (res.job?.location) locationInput.value = res.job.location;
          if (res.job?.url) renderUrlStatus(res.job.url_status, res.job.extraction_metadata?.url_validation || null);

          if (currentJob?.description_source === "employer_verified" && res.generation_status === "generated" && res.separate_draft_description) {
            descInput.value = previousDesc;
            let draftBox = backdrop.querySelector("#jm-separate-draft");
            if (!draftBox) {
              draftBox = document.createElement("div");
              draftBox.id = "jm-separate-draft";
              draftBox.style.cssText = "margin-top:10px;padding:12px;border-radius:10px;border:1px solid color-mix(in srgb, var(--brand) 25%, var(--border));background:var(--bg);";
              descInput.closest("label")?.insertAdjacentElement("afterend", draftBox);
            }
            draftBox.innerHTML = `<div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;"><span class="badge badge--info"><span class="badge__dot"></span>Separate AI-inferred draft</span><small class="text text--small">Employer-verified posting preserved</small></div><p class="text text--small" style="margin:0 0 8px;">${utils.escapeHtml(res.disclaimer || "AI-generated role description. These responsibilities and qualifications are inferred from the job title and have not been verified by the employer.")}</p><textarea readonly rows="5" style="width:100%;font-size:12.5px;">${utils.escapeHtml(res.separate_draft_description)}</textarea>`;
            utils.showBannerMessage(modalAlert, "Separate AI draft generated below. Your employer-verified description was preserved unchanged.", "info");
            return;
          }

          const newMeta = sourceMeta(res.job);
          if (sourceBadge) {
            sourceBadge.className = `badge ${newMeta.badgeClass}`;
            sourceBadge.innerHTML = `<span class="badge__dot"></span>${utils.escapeHtml(newMeta.label)}`;
          }
          if (hintEl) hintEl.textContent = newMeta.note;

          if (res.generation_status === "extracted" || res.generation_status === "generated") {
            // Populate generated/extracted text cleanly for review and editing before saving
            descInput.value = res.job.description || previousDesc;
            const badgeKind = res.generation_status === "extracted" ? "success" : "info";
            const msg = res.generation_status === "extracted"
              ? "Employer job description extracted from URL. Review before saving."
              : (res.disclaimer || "AI-generated role description. These responsibilities and qualifications are inferred from the job title and have not been verified by the employer.");
            utils.showBannerMessage(modalAlert, msg, badgeKind);
            if (genBtn) {
              if (res.generation_status === "extracted") {
                genBtn.disabled = true;
              } else {
                genBtn.textContent = "Regenerate AI description";
                genBtn.dataset.originalHtml = "Regenerate AI description";
              }
            }
            await loadJobs();
          } else if (res.generation_status === "title_required") {
            descInput.value = previousDesc;
            utils.showBannerMessage(modalAlert, res.detail || "Enter a job title first to infer role expectations.", "warning");
            titleInput.focus();
          } else {
            // Preserve unsaved form text on any AI error / unavailable / model_missing state
            descInput.value = previousDesc;
            const statusLabels = {
              ai_disabled: "Local AI (Ollama) is disabled. Start staging with LOCAL_AI_ENABLED=true and model qwen2.5:3b, or paste the job description manually.",
              ollama_unavailable: "Ollama service unavailable at http://127.0.0.1:11434. Start Ollama or paste the job description manually.",
              model_missing: "Local Ollama model unavailable. Ensure qwen2.5:3b is pulled in Ollama and try again.",
              ai_timeout: "Generation timed out waiting for local Ollama. Try again or paste the description manually.",
              ai_busy: "Local AI queue is busy with another request. Please wait a moment and try again.",
              ai_error: "Generation failed. Your unsaved edits were preserved — try again or paste manually.",
            };
            utils.showBannerMessage(modalAlert, res.detail || statusLabels[res.generation_status] || "Generation failed. Please paste the job description manually.", "warning");
          }
        } catch (err) {
          descInput.value = previousDesc;
          utils.showBannerMessage(modalAlert, err.message || "Generation failed. Your unsaved edits were preserved.", "error");
        } finally {
          generating = false;
          utils.setButtonLoading(genBtn, false);
        }
      }

      genBtn?.addEventListener("click", () => {
        const isAlreadyInferred = currentJob?.description_source === "ai_inferred" || Boolean(descInput.value.trim());
        runSmartGeneration({ regenerate: isAlreadyInferred, tryExtractFirst: !isAlreadyInferred });
      });

      if (options.autoGenerate && currentJob && !currentJob.description) {
        runSmartGeneration({ regenerate: false, tryExtractFirst: true });
      }
    }

    function renderInspector() {
      if (!inspectorEl || !splitEl) return;
      if (!jobs.length) {
        inspectorEl.hidden = true;
        splitEl.classList.remove("has-inspector");
        return;
      }
      const job = jobs.find((j) => j.id === selectedJobId) || jobs[0];
      selectedJobId = job.id;
      const src = sourceMeta(job);
      const isBusy = activeJobIds.has(job.id);
      const safeSourceHref = job.url && utils.isValidHttpUrl(job.url) ? utils.escapeHtml(job.url) : null;
      const excerpt = job.description
        ? job.description.slice(0, 900) + (job.description.length > 900 ? "…" : "")
        : "No job description saved yet. Generate an AI-inferred description or paste the official posting to analyze compatibility.";

      inspectorEl.hidden = false;
      splitEl.classList.add("has-inspector");
      inspectorEl.innerHTML = `
        <div class="jw-inspector__head">
          <div style="min-width:0;">
            <span class="label" style="margin-bottom:4px;">SELECTED JOB</span>
            <h3 class="jw-inspector__title">${utils.escapeHtml(job.title || job.url || `Job #${job.id}`)}</h3>
            <p class="jw-inspector__meta">${utils.escapeHtml([job.company, job.location, job.source].filter(Boolean).join(" · ") || "Workspace entry")}</p>
          </div>
          <span class="badge ${src.badgeClass}">${utils.escapeHtml(src.label)}</span>
        </div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
          ${urlStatusBadge(job)}
          ${extractionBadge(job, isBusy)}
          ${job.application_deadline ? utils.planningBadge(job.application_deadline, "Deadline") : ""}
        </div>
        <div class="jw-inspector__excerpt">${utils.escapeHtml(excerpt)}</div>
        <div class="jw-inspector__actions">
          ${job.description
            ? `<a class="button button--primary" href="${utils.pageUrl(`/ai-job-intelligence?job_id=${job.id}`)}">${job.analysis_status === "completed" ? "Open Job Intelligence" : "Analyze Compatibility"}</a>`
            : `<button type="button" class="button button--primary" data-insp-action="generate">Generate AI description</button>`}
          <div class="jw-inspector__actions-row">
            <button type="button" class="button button--secondary" data-insp-action="edit">Edit details</button>
            <button type="button" class="button button--secondary" data-insp-action="prepare-app">Prepare application</button>
          </div>
          <div class="jw-inspector__actions-row">
            <a class="button button--ghost" href="${utils.pageUrl(`/interview-prep?job_id=${job.id}`)}">Prep interview</a>
            ${job.url && job.description_source !== "employer_verified" ? `<button type="button" class="button button--ghost" data-insp-action="retry">Retry extract</button>` : ""}
            ${safeSourceHref ? `<a class="button button--ghost" href="${safeSourceHref}" target="_blank" rel="noopener noreferrer">Open career site</a>` : ""}
            <button type="button" class="button button--ghost" style="color:var(--danger);" data-insp-action="delete">Delete</button>
          </div>
        </div>
      `;

      inspectorEl.querySelectorAll("button[data-insp-action]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const act = btn.dataset.inspAction;
          if (act === "generate") openJobModal(job, { autoGenerate: true });
          else if (act === "edit") openJobModal(job, { autoGenerate: false });
          else if (act === "prepare-app") window.location.href = utils.pageUrl(`/application-review?job_id=${job.id}`);
          else if (act === "retry") rowsEl?.querySelector(`button[data-job-action="retry"][data-id="${job.id}"]`)?.click();
          else if (act === "delete") rowsEl?.querySelector(`button[data-job-action="delete"][data-id="${job.id}"]`)?.click();
        });
      });
    }

    function renderTable() {
      if (totalBadge) totalBadge.textContent = `${jobsTotal} job${jobsTotal === 1 ? "" : "s"}`;
      if (!rowsEl) return;

      if (!jobs.length) {
        rowsEl.innerHTML = `
          <div class="af-empty-state" style="margin-top:12px;">
            <strong>No saved jobs yet</strong>
            <p>Paste job URLs above or click "Add job manually" to start building your workspace.</p>
          </div>
        `;
        renderInspector();
        utils.renderPaginationBar(pagEl, { total: 0, limit: PAGE_SIZE, offset: 0, label: "jobs" });
        return;
      }

      if (!jobs.some((j) => j.id === selectedJobId)) {
        selectedJobId = jobs[0].id;
      }

      rowsEl.innerHTML = jobs
        .map((job) => {
          const isBusy = activeJobIds.has(job.id);
          const urlBadge = urlStatusBadge(job);

          const extBadge = extractionBadge(job, isBusy);

          const rowWarning = !job.description && job.extraction_status !== "completed" ? "is-warning" : "";
          const srcLabel = sourceMeta(job);
          const metaReason = job.extraction_metadata?.error_reason;
          const titleDisplay = job.title || job.url || `Job #${job.id}`;
          const subParts = [job.company, job.location, srcLabel.label].filter(Boolean);
          const subDisplay = subParts.join(" · ") + (metaReason && !job.description ? ` · ${metaReason}` : "");
          const safeSourceHref = job.url && utils.isValidHttpUrl(job.url) ? utils.escapeHtml(job.url) : null;

          const deadlineHtml = job.application_deadline
            ? `<div style="margin-top:4px;">${utils.planningBadge(job.application_deadline, "Deadline")}</div>`
            : "";
          const isSelected = job.id === selectedJobId;
          return `
            <div class="table-row ${rowWarning} ${isSelected ? "is-selected" : ""}" data-job-id="${job.id}">
              <span><b>${utils.escapeHtml(titleDisplay)}</b><small>${utils.escapeHtml(subDisplay)}</small>${deadlineHtml}</span>
              <span>${utils.escapeHtml(job.source || "Manual")}</span>
              ${urlBadge}
              ${extBadge}
              <span style="display:flex;gap:6px;flex-wrap:wrap;">
                ${!job.description
                  ? `<button type="button" class="button button--secondary" data-job-action="generate" data-id="${job.id}">Generate AI description</button>`
                  : `<a class="button button--secondary" href="${utils.pageUrl(`/ai-job-intelligence?job_id=${job.id}`)}">${job.analysis_status === "completed" ? "View match" : "Analyze compatibility"}</a>`}
                ${job.description_source === "ai_inferred" ? `<button type="button" class="button button--ghost" data-job-action="regenerate" data-id="${job.id}">Regenerate</button>` : ""}
                ${job.candidate_fit_summary ? `<button type="button" class="button button--ghost" data-job-action="fit" data-id="${job.id}">View candidate fit</button>` : ""}
                <button type="button" class="button button--ghost" data-job-action="details" data-id="${job.id}">View extracted details</button>
                ${job.url && job.description_source !== "employer_verified" ? `<button type="button" class="button button--ghost" data-job-action="retry" data-id="${job.id}">Retry extraction</button>` : ""}
                <button type="button" class="button button--ghost" data-job-action="edit" data-id="${job.id}">Edit job details</button>
                ${safeSourceHref ? `<a class="button button--ghost" href="${safeSourceHref}" target="_blank" rel="noopener noreferrer">View source</a>` : ""}
                <button type="button" class="button button--ghost" style="color:var(--danger);" data-job-action="delete" data-id="${job.id}">Delete</button>
              </span>
            </div>
          `;
        })
        .join("");

      rowsEl.querySelectorAll("button[data-job-action]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const id = Number(btn.dataset.id);
          const job = jobs.find((j) => j.id === id);
          if (!job) return;
          const act = btn.dataset.jobAction;
          if (act === "generate") {
            openJobModal(job, { autoGenerate: true });
          } else if (act === "regenerate") {
            openJobModal(job, { autoGenerate: false });
          } else if (act === "edit") {
            openJobModal(job, { autoGenerate: false });
          } else if (act === "fit") {
            openCandidateFitModal(job);
          } else if (act === "details") {
            openExtractedDetailsModal(job);
          } else if (act === "retry") {
            activeJobIds.add(job.id);
            renderTable();
            try {
              await api.post(`/jobs/${job.id}/extract`, {});
              await loadJobs();
              window.ApplyFlow.notify("Extraction updated", "Retried extraction for job URL.");
            } catch (err) {
              utils.showBannerMessage(alertEl, err.message || "Retry extraction failed.", "error");
            } finally {
              activeJobIds.delete(job.id);
              renderTable();
            }
          } else if (act === "delete") {
            utils.openModal({
              title: "Delete job",
              confirmText: "Delete",
              danger: true,
              bodyHtml: `<p class="text">Remove <strong>${utils.escapeHtml(job.title || job.url || `Job #${job.id}`)}</strong> from your workspace?</p>`,
              onConfirm: async () => {
                await api.del(`/jobs/${job.id}`);
                await loadJobs();
                window.ApplyFlow.notify("Deleted", "Job removed from workspace.");
              },
            });
          }
        });
      });
      rowsEl.querySelectorAll(".table-row[data-job-id]").forEach((row) => {
        row.addEventListener("click", (e) => {
          if (e.target.closest("button, a")) return;
          selectedJobId = Number(row.dataset.jobId);
          rowsEl.querySelectorAll(".table-row[data-job-id]").forEach((r) => {
            r.classList.toggle("is-selected", Number(r.dataset.jobId) === selectedJobId);
          });
          renderInspector();
        });
      });
      renderInspector();
      utils.renderPaginationBar(pagEl, {
        total: jobsTotal,
        limit: PAGE_SIZE,
        offset: jobsOffset,
        label: "jobs",
        onPageChange: (nextOffset) => {
          jobsOffset = nextOffset;
          loadJobs(false);
        },
      });
    }

    textarea?.addEventListener("input", evaluateUrls);

    clearBtn?.addEventListener("click", () => {
      textarea.value = "";
      evaluateUrls();
      textarea.focus();
    });

    manualBtn?.addEventListener("click", () => openJobModal(null));

    importBtn?.addEventListener("click", () => importInput?.click());
    importInput?.addEventListener("change", async () => {
      const file = importInput.files?.[0];
      if (!file) return;
      const text = await file.text();
      const urls = text
        .split(/[\r\n,;]+/)
        .map((s) => s.trim().replace(/^["']|["']$/g, ""))
        .filter((s) => utils.isValidHttpUrl(s))
        .slice(0, 25);
      if (!urls.length) {
        utils.showBannerMessage(alertEl, "No valid HTTP/HTTPS URLs found in the selected file.", "warning");
      } else {
        textarea.value = urls.join("\n");
        evaluateUrls();
        window.ApplyFlow.notify("Imported URLs", `Loaded ${urls.length} URL(s) from ${file.name}.`);
      }
      importInput.value = "";
    });

    submitUrlsBtn?.addEventListener("click", async () => {
      if (submittingBatch) return;
      utils.showBannerMessage(alertEl, "");
      const evalRes = evaluateUrls();
      if (evalRes.total === 0) {
        utils.showBannerMessage(alertEl, "Paste at least one job URL before saving.", "warning");
        textarea?.focus();
        return;
      }
      if (evalRes.total > 25) {
        utils.showBannerMessage(alertEl, "You can submit up to 25 job URLs at a time.", "error");
        return;
      }
      const rawLines = textarea.value
        .split("\n")
        .map((l) => l.trim())
        .filter(Boolean);

      submittingBatch = true;
      utils.setButtonLoading(submitUrlsBtn, true, "Saving & extracting...");
      try {
        const result = await api.post("/jobs/batch", { urls: rawLines, extract: true });
        const summary = [
          `${result.created.length} saved`,
          result.duplicates.length ? `${result.duplicates.length} duplicate(s) skipped` : null,
          result.invalid.length ? `${result.invalid.length} invalid` : null,
        ]
          .filter(Boolean)
          .join(" · ");

        utils.showBannerMessage(
          alertEl,
          `Processed URLs: ${summary}.`,
          result.created.length > 0 ? "success" : "warning"
        );
        if (result.created.length > 0) {
          textarea.value = "";
          evaluateUrls();
        }
        await loadJobs();
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Failed to save jobs.", "error");
      } finally {
        submittingBatch = false;
        utils.setButtonLoading(submitUrlsBtn, false);
      }
    });

    let searchTimer = null;
    searchInput?.addEventListener("input", () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => loadJobs(true), 220);
    });
    sortSelect?.addEventListener("change", () => loadJobs(true));
    filterSelect?.addEventListener("change", () => loadJobs(true));

    evaluateUrls();
    await loadJobs();

    const params = new URLSearchParams(window.location.search);
    const focusJobId = Number(params.get("job_id"));
    if (focusJobId) {
      const target = jobs.find((j) => j.id === focusJobId);
      if (target && !target.description) openJobModal(target, { autoGenerate: true });
    }
  });
})();
