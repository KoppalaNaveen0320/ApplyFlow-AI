/**
 * ApplyFlow AI — Resume-First Onboarding Wizard (8 Steps)
 *
 * Step 1: Upload resume -> offers TWO explicit choices immediately after upload:
 *   1. Automatically Extract Details from Resume (local Ollama qwen2.5:3b + deterministic fallback)
 *   2. Enter Details Manually
 * Steps 2-6: Personal, Education, Experience, Projects, Skills (review/edit or manual entry)
 * Step 7: Review · Step 8: Finish
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const stepEls = Array.from(document.querySelectorAll("#onboarding-steps > div"));
    const mobileBar = document.getElementById("onboarding-progress-bar");
    const eyebrow = document.getElementById("onboarding-eyebrow");
    const heading = document.getElementById("onboarding-title");
    const desc = document.getElementById("onboarding-desc");
    const fieldsPanel = document.getElementById("onboarding-fields");
    const uploadPanel = document.getElementById("onboarding-upload");
    const uploadTitle = document.getElementById("onboarding-upload-title");
    const uploadStatus = document.getElementById("onboarding-upload-status");
    const fileInput = document.getElementById("onboarding-resume-input");
    const chooseFileBtn = document.getElementById("onboarding-choose-file");
    const choicePanel = document.getElementById("onboarding-choices");
    const extractBtn = document.getElementById("onboarding-opt-extract");
    const manualBtn = document.getElementById("onboarding-opt-manual");
    const alertEl = document.getElementById("onboarding-alert");
    const prevBtn = document.getElementById("onboarding-prev");
    const skipBtn = document.getElementById("onboarding-skip");
    const nextBtn = document.getElementById("onboarding-next");

    if (!stepEls.length || !prevBtn || !nextBtn) return;

    const totalSteps = 9;
    const checkSvg =
      '<svg class="icon" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 4 4L19 6"/></svg>';

    let profile;
    try {
      profile = await api.get("/profile/");
    } catch {
      utils.showBannerMessage(alertEl, "Could not load your saved profile. Retry before editing.");
      prevBtn.disabled = true;
      if (skipBtn) skipBtn.disabled = true;
      nextBtn.textContent = "Retry";
      nextBtn.onclick = () => window.location.reload();
      return;
    }
    let docs = await api.get("/documents/?category=resume").catch(() => []);
    let autoSettings = await api.get("/automation/settings").catch(() => ({ auto_submit_enabled: true, saved_answers: {} }));
    let saving = false;
    let entryMode = ""; // "extracted" | "manual" | ""
    let extractionNote = "";

    function getCurrentYearMonth() {
      const now = new Date();
      return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
    }

    function normalizeExpDraftFromProfile(prof) {
      const first = (prof?.experiences || [])[0];
      if (!first) return { id: null, title: "", company: "", start_date: "", end_date: "", current: false, description: "" };
      const isCurrent = Boolean(first.current) || String(first.end_date || "").toLowerCase() === "present";
      return {
        id: first.id || null,
        title: first.title || "",
        company: first.company || "",
        start_date: first.start_date || "",
        end_date: isCurrent ? "" : (first.end_date || ""),
        current: isCurrent,
        description: first.description || "",
      };
    }

    let expDraft = normalizeExpDraftFromProfile(profile);

    const params = new URLSearchParams(window.location.search);
    const rawStep = parseInt(params.get("step") || "0", 10);
    let step = Number.isFinite(rawStep) ? Math.max(0, Math.min(8, rawStep)) : 0;

    const STEP_META = [
      {
        title: `Welcome, ${user.full_name || "there"} — upload your resume`,
        desc: "Upload your resume first. Then choose to automatically extract your details or enter everything manually.",
      },
      {
        title: "Personal details & goals",
        desc: entryMode === "extracted"
          ? "Review and edit the personal details extracted from your resume."
          : "Enter your personal details, headline, contact info, and target role.",
      },
      {
        title: "Education",
        desc: "Review extracted degrees or add your education history.",
      },
      {
        title: "Work experience",
        desc: "Review extracted roles or add internships, employment, or freelance work.",
      },
      {
        title: "Projects",
        desc: "Review extracted projects or add notable academic and personal projects.",
      },
      {
        title: "Skills",
        desc: "Review extracted skills or add comma-separated core skills.",
      },
      {
        title: "Auto-Apply answers (answer once)",
        desc: "Save your common job-application answers once so Auto-Apply fills and submits links automatically without interrupting you.",
      },
      {
        title: "Review your profile",
        desc: "Confirm everything saved to your ApplyFlow account before entering your workspace.",
      },
      {
        title: "You’re ready to go",
        desc: "Finish setup to mark onboarding complete and open your workspace.",
      },
    ];

    function latestResumeDoc() {
      if (!docs.length) return null;
      return docs.find((d) => d.is_default) || docs[0];
    }

    function renderStepBody() {
      utils.showBannerMessage(alertEl, "");
      if (!fieldsPanel || !uploadPanel || !choicePanel) return;

      const isUploadStep = step === 0;
      fieldsPanel.hidden = isUploadStep;
      uploadPanel.hidden = !isUploadStep;
      const resumeDoc = latestResumeDoc();
      choicePanel.hidden = !(isUploadStep && resumeDoc);

      if (step === 0) {
        if (resumeDoc) {
          if (uploadTitle) uploadTitle.textContent = "Resume uploaded";
          if (uploadStatus) {
            uploadStatus.textContent = `${resumeDoc.original_name || resumeDoc.filename} (${utils.formatBytes(resumeDoc.size_bytes)}) saved securely to Document Studio.`;
          }
          if (chooseFileBtn) {
            chooseFileBtn.textContent = "Replace resume";
            chooseFileBtn.dataset.originalHtml = "Replace resume";
          }
        } else {
          if (uploadTitle) uploadTitle.textContent = "Upload your resume";
          if (uploadStatus) uploadStatus.textContent = "PDF, DOCX, DOC, or TXT · Up to 10 MB. Stored securely in your Document Studio.";
          if (chooseFileBtn) {
            chooseFileBtn.textContent = "Choose a file";
            chooseFileBtn.dataset.originalHtml = "Choose a file";
          }
        }
        if (extractionNote) {
          utils.showBannerMessage(alertEl, extractionNote, "info");
        }
      } else if (step === 1) {
        if (extractionNote) utils.showBannerMessage(alertEl, extractionNote, "info");
        fieldsPanel.innerHTML = `
          <label>Full name<input id="ob-full-name" value="${utils.escapeHtml(user.full_name || "")}" placeholder="e.g. Aarav Nair" /></label>
          <label>Professional headline<input id="ob-headline" value="${utils.escapeHtml(profile.headline || "")}" placeholder="e.g. Python Backend Engineer" /></label>
          <label>Target role<input id="ob-target-role" value="${utils.escapeHtml(profile.target_role || "")}" placeholder="e.g. Backend Engineer" /></label>
          <label>Experience level<select id="ob-exp-level">
            ${["Entry-level", "Mid-level", "Senior", "Staff / Principal", "Lead / Manager"]
              .map((opt) => `<option ${profile.experience_level === opt ? "selected" : ""}>${opt}</option>`)
              .join("")}
          </select></label>
          <label>Phone number<input id="ob-phone" value="${utils.escapeHtml(profile.phone || "")}" placeholder="+91 9876543210" /></label>
          <label>Location / Address<input id="ob-address" value="${utils.escapeHtml(profile.address || "")}" placeholder="Bengaluru, India" /></label>
          <label>Preferred work style<select id="ob-work-style">
            ${["Remote or hybrid", "Remote only", "Hybrid", "On-site"]
              .map((opt) => `<option ${profile.work_style === opt ? "selected" : ""}>${opt}</option>`)
              .join("")}
          </select></label>
          <label>Work authorization<input id="ob-work-auth" value="${utils.escapeHtml(profile.work_authorization || "")}" placeholder="e.g. Authorized to work in India" /></label>
          <label style="grid-column:1 / -1;">Target locations<input id="ob-locations" value="${utils.escapeHtml(profile.target_locations || "")}" placeholder="Bengaluru, Hyderabad, Remote" /></label>
          <label style="grid-column:1 / -1;">Professional summary<textarea id="ob-summary" placeholder="Brief overview of your background">${utils.escapeHtml(profile.summary || "")}</textarea></label>
        `;
      } else if (step === 2) {
        const existingEdus = (profile.educations || [])
          .map((e) => `<span class="badge badge--info">${utils.escapeHtml(e.degree || "Degree")} · ${utils.escapeHtml(e.institution || "")}${e.end_year ? ` (${utils.escapeHtml(e.end_year)})` : ""}</span>`)
          .join(" ");
        fieldsPanel.innerHTML = `
          ${existingEdus ? `<div style="grid-column:1 / -1;display:flex;flex-wrap:wrap;gap:6px;">${existingEdus}</div>` : ""}
          <label>Institution<input id="ob-edu-inst" placeholder="University or school name" /></label>
          <label>Degree<input id="ob-edu-deg" placeholder="e.g. B.Tech, B.S., M.S." /></label>
          <label>Field of study<input id="ob-edu-field" placeholder="e.g. Computer Science" /></label>
          <label>Graduation year<input id="ob-edu-end" type="number" min="1950" max="2035" placeholder="2026" /></label>
        `;
      } else if (step === 3) {
        const currentYm = getCurrentYearMonth();
        const existingExps = (profile.experiences || [])
          .map((e) => {
            const endLabel = e.current ? "Present" : (e.end_date || "");
            const range = [e.start_date, endLabel].filter(Boolean).join(" – ");
            return `<span class="badge badge--info">${utils.escapeHtml(e.title || "Role")} at ${utils.escapeHtml(e.company || "")}${range ? ` (${utils.escapeHtml(range)})` : ""}</span>`;
          })
          .join(" ");
        const endType = expDraft.current ? "text" : "month";
        const endVal = expDraft.current ? "Present" : (expDraft.end_date || "");
        fieldsPanel.innerHTML = `
          ${existingExps ? `<div style="grid-column:1 / -1;display:flex;flex-wrap:wrap;gap:6px;">${existingExps}</div>` : ""}
          <label>Job title<input id="ob-exp-title" value="${utils.escapeHtml(expDraft.title)}" placeholder="e.g. Backend Intern" /></label>
          <label>Company<input id="ob-exp-company" value="${utils.escapeHtml(expDraft.company)}" placeholder="e.g. Acme Corp" /></label>
          <label>Start date<input id="ob-exp-start" type="month" max="${currentYm}" value="${utils.escapeHtml(expDraft.start_date)}" /></label>
          <label>End date<input id="ob-exp-end" type="${endType}" ${expDraft.current ? "disabled" : ""} value="${utils.escapeHtml(endVal)}" /></label>
          <label class="onboarding-check"><input id="ob-exp-current" type="checkbox" ${expDraft.current ? "checked" : ""} />Currently working here</label>
          <label style="grid-column:1 / -1;">Description / achievements<textarea id="ob-exp-desc" placeholder="What did you build or accomplish?">${utils.escapeHtml(expDraft.description || "")}</textarea></label>
        `;
        const endEl = document.getElementById("ob-exp-end");
        const curEl = document.getElementById("ob-exp-current");
        curEl?.addEventListener("change", () => {
          expDraft.current = curEl.checked;
          if (!endEl) return;
          if (curEl.checked) {
            if (endEl.type === "month") expDraft.end_date = endEl.value || expDraft.end_date;
            endEl.type = "text";
            endEl.value = "Present";
            endEl.disabled = true;
          } else {
            endEl.disabled = false;
            endEl.type = "month";
            endEl.value = expDraft.end_date || "";
          }
        });
      } else if (step === 4) {
        const existingProjects = (profile.projects || [])
          .map((p) => `<span class="badge badge--info">${utils.escapeHtml(p.name || "Project")}${p.technologies ? ` · ${utils.escapeHtml(p.technologies)}` : ""}</span>`)
          .join(" ");
        fieldsPanel.innerHTML = `
          ${existingProjects ? `<div style="grid-column:1 / -1;display:flex;flex-wrap:wrap;gap:6px;">${existingProjects}</div>` : ""}
          <label>Project name<input id="ob-proj-name" placeholder="e.g. ApplyFlow AI" /></label>
          <label>Technologies used<input id="ob-proj-tech" placeholder="e.g. Python, FastAPI, PostgreSQL" /></label>
          <label style="grid-column:1 / -1;">Project URL (optional)<input id="ob-proj-url" placeholder="https://github.com/..." /></label>
          <label style="grid-column:1 / -1;">Description<textarea id="ob-proj-desc" placeholder="Briefly describe what you built and the outcome."></textarea></label>
        `;
      } else if (step === 5) {
        const existingSkills = (profile.skills || [])
          .map((s) => `<span class="badge badge--success">${utils.escapeHtml(s.name)}</span>`)
          .join(" ");
        fieldsPanel.innerHTML = `
          ${existingSkills ? `<div style="grid-column:1 / -1;display:flex;flex-wrap:wrap;gap:6px;">${existingSkills}</div>` : ""}
          <label style="grid-column:1 / -1;">Add skills (comma-separated)<input id="ob-skills" placeholder="e.g. Python, FastAPI, React, SQL, Docker" /></label>
        `;
      } else if (step === 6) {
        const sa = autoSettings?.saved_answers || {};
        const ynOpts = (cur) => `
          <option value="">Not set</option>
          <option value="Yes" ${cur === "Yes" ? "selected" : ""}>Yes</option>
          <option value="No" ${cur === "No" ? "selected" : ""}>No</option>`;
        const selOpts = (arr, cur) =>
          `<option value="">Not set</option>` +
          arr.map((o) => `<option value="${utils.escapeHtml(o)}" ${cur === o ? "selected" : ""}>${utils.escapeHtml(o)}</option>`).join("");
        const sectionHdr = (txt) => `<div style="grid-column:1 / -1;font-size:12px;font-weight:700;text-transform:uppercase;letter-spacing:0.04em;color:#2563eb;border-bottom:1px solid #e2e8f0;padding-bottom:4px;margin-top:8px;">${utils.escapeHtml(txt)}</div>`;
        fieldsPanel.innerHTML = `
          <div style="grid-column:1 / -1;" class="af-inline-alert" data-type="info">
            Based on standard Greenhouse, Lever, Workday, Ashby, SmartRecruiters, and Google Forms applications. Answer once to automate future links. Passwords, OTPs, gov IDs, legal attestations, and anonymous EEO forms are never stored here.
          </div>
          ${sectionHdr("1. Eligibility & Work Authorization (All ATS Portals)")}
          <label>Date of birth<input id="ob-aa-dob" type="date" value="${utils.escapeHtml(sa.date_of_birth || "")}" /></label>
          <label>Are you at least 18 years old?<select id="ob-aa-over18">${ynOpts(sa.over_18)}</select></label>
          <label>Authorized to work in India?<select id="ob-aa-auth-in">${ynOpts(sa.work_authorization_india)}</select></label>
          <label>Legally authorized to work in the US?<select id="ob-aa-auth-us">${ynOpts(sa.work_authorization_us)}</select></label>
          <label>Authorized to work in UK?<select id="ob-aa-auth-uk">${ynOpts(sa.work_authorization_uk)}</select></label>
          <label>Authorized to work in Canada?<select id="ob-aa-auth-ca">${ynOpts(sa.work_authorization_canada)}</select></label>
          <label>Authorized to work in EU?<select id="ob-aa-auth-eu">${ynOpts(sa.work_authorization_eu)}</select></label>
          <label>Will you require visa sponsorship?<select id="ob-aa-sponsor">${ynOpts(sa.visa_sponsorship)}</select></label>
          <label>Previously worked at target company? (default)<select id="ob-aa-former">${ynOpts(sa.worked_here_before)}</select></label>
          <label>Willing to travel if required?<select id="ob-aa-travel">${ynOpts(sa.willing_to_travel)}</select></label>
          ${sectionHdr("2. Location, Schedule, Links & Compensation")}
          <label>Notice period / Earliest start date<input id="ob-aa-notice" value="${utils.escapeHtml(sa.notice_period || profile.notice_period || "")}" placeholder="e.g. Immediate, 2 weeks, 30 days" /></label>
          <label>Total years of experience<input id="ob-aa-exp-yrs" value="${utils.escapeHtml(sa.total_experience_years || "")}" placeholder="e.g. 0, 1, 2" /></label>
          <label>Expected salary / CTC / hourly rate<input id="ob-aa-salary" value="${utils.escapeHtml(sa.expected_salary || "")}" placeholder="e.g. 6 LPA or $80,000" /></label>
          <label>Current salary / CTC (optional)<input id="ob-aa-cur-ctc" value="${utils.escapeHtml(sa.current_ctc || "")}" placeholder="e.g. 0 / Fresher" /></label>
          <label>Employment type desired<select id="ob-aa-emp-type">${selOpts(["Full-time", "Internship", "Part-time", "Contract", "Seasonal", "Temporary"], sa.employment_type)}</select></label>
          <label>Comfortable with remote/hybrid/on-site?<select id="ob-aa-work-arr">${selOpts(["Yes", "No", "Remote only", "Hybrid", "On-site"], sa.work_arrangement)}</select></label>
          <label>Willing to relocate?<select id="ob-aa-relocate">${ynOpts(sa.relocation_willingness)}</select></label>
          <label>Reliable transportation to work?<select id="ob-aa-transport">${ynOpts(sa.reliable_transportation)}</select></label>
          <label>Available for weekends / holidays / shifts?<select id="ob-aa-weekends">${ynOpts(sa.work_weekends)}</select></label>
          <label>How did you hear about us? (default)<input id="ob-aa-referral" value="${utils.escapeHtml(sa.referral_source || "")}" placeholder="e.g. Company Career Site, LinkedIn" /></label>
          <label>GitHub / GitLab URL (tech roles)<input id="ob-aa-github" value="${utils.escapeHtml(sa.github_url || "")}" placeholder="https://github.com/..." /></label>
          <label>Portfolio / Personal Website URL<input id="ob-aa-portfolio" value="${utils.escapeHtml(sa.portfolio_url || "")}" placeholder="https://..." /></label>
          ${sectionHdr("3. Education")}
          <label>Highest level of education<select id="ob-aa-edu-level">${selOpts(["High School / Diploma", "Associate Degree", "Bachelor's Degree", "Master's Degree", "Doctorate / PhD"], sa.highest_education)}</select></label>
          <label>Expected graduation year<input id="ob-aa-grad-yr" type="number" min="1980" max="2035" value="${utils.escapeHtml(sa.expected_graduation_year || "")}" placeholder="e.g. 2027" /></label>
          <label>Active backlogs / standing arrears<input id="ob-aa-backlogs" value="${utils.escapeHtml(sa.active_backlogs || "")}" placeholder="e.g. 0" /></label>
          <label>History of arrears / past backlogs?<select id="ob-aa-arrear-hist">${ynOpts(sa.arrear_history)}</select></label>
          <label class="onboarding-check" style="grid-column:1 / -1;"><input id="ob-aa-autosubmit" type="checkbox" ${autoSettings?.auto_submit_enabled !== false ? "checked" : ""} />Automatically submit supported forms after filling &amp; verifying all required fields</label>
        `;
      } else if (step === 7) {
        const saCount = Object.values(autoSettings?.saved_answers || {}).filter((v) => String(v || "").trim()).length;
        fieldsPanel.innerHTML = `
          <div style="grid-column:1 / -1;" class="af-item-list">
            <div class="af-item-row"><div><strong>Resume &amp; Setup Mode</strong><p class="text text--small">${latestResumeDoc() ? utils.escapeHtml(latestResumeDoc().original_name || latestResumeDoc().filename) : "No resume uploaded"} · ${entryMode === "extracted" ? "Auto-extracted from resume" : "Manual entry"}</p></div><span class="badge badge--info">${profile.completeness || 0}% complete</span></div>
            <div class="af-item-row"><div><strong>Name &amp; Headline</strong><p class="text text--small">${utils.escapeHtml(user.full_name || "—")} · ${utils.escapeHtml(profile.headline || profile.target_role || "Not specified")}</p></div></div>
            <div class="af-item-row"><div><strong>Experience, Education &amp; Projects</strong><p class="text text--small">${(profile.experiences || []).length} experience(s) · ${(profile.educations || []).length} education(s) · ${(profile.projects || []).length} project(s)</p></div></div>
            <div class="af-item-row"><div><strong>Skills &amp; Links</strong><p class="text text--small">${(profile.skills || []).length} skill(s) · ${(profile.links || []).length} link(s)</p></div></div>
            <div class="af-item-row"><div><strong>Auto-Apply Defaults</strong><p class="text text--small">${saCount} reusable application answer(s) saved · Auto-submit: ${autoSettings?.auto_submit_enabled ? "On" : "Off"}</p></div><span class="badge ${saCount >= 5 ? "badge--success" : "badge--neutral"}">${saCount} saved</span></div>
          </div>
        `;
      } else if (step === 8) {
        fieldsPanel.innerHTML = `
          <div style="grid-column:1 / -1;" class="af-inline-alert" data-type="info">
            Your profile is ${profile.completeness || 0}% complete. Click "Complete setup" below to save your onboarding status and open your ApplyFlow AI overview.
          </div>
        `;
      }
    }

    function render() {
      stepEls.forEach((el, idx) => {
        el.classList.toggle("active", idx <= step);
        const circle = el.querySelector("span");
        if (circle) circle.innerHTML = idx < step ? checkSvg : String(idx + 1);
      });

      if (mobileBar) mobileBar.style.width = `${Math.round(((step + 1) / totalSteps) * 100)}%`;
      if (eyebrow) eyebrow.textContent = `STEP ${step + 1} OF ${totalSteps}`;
      if (heading) heading.textContent = STEP_META[step].title;
      if (desc) desc.textContent = STEP_META[step].desc;

      prevBtn.disabled = step === 0;
      if (skipBtn) skipBtn.hidden = step === 8;
      nextBtn.hidden = step === 0 && Boolean(latestResumeDoc());
      nextBtn.textContent = step === 8 ? "Complete setup" : "Save & continue";

      renderStepBody();
    }

    async function persistCurrentStep() {
      if (step === 0) {
        return;
      } else if (step === 1) {
        const full_name = document.getElementById("ob-full-name")?.value.trim() || "";
        if (full_name && full_name !== (user.full_name || "")) {
          await api.patch("/auth/me", { full_name }).catch(() => {});
          user.full_name = full_name;
        }
        profile = await api.patch("/profile/", {
          headline: document.getElementById("ob-headline")?.value.trim() || "",
          target_role: document.getElementById("ob-target-role")?.value.trim() || "",
          experience_level: document.getElementById("ob-exp-level")?.value || "",
          phone: document.getElementById("ob-phone")?.value.trim() || "",
          address: document.getElementById("ob-address")?.value.trim() || "",
          work_style: document.getElementById("ob-work-style")?.value || "",
          work_authorization: document.getElementById("ob-work-auth")?.value.trim() || "",
          target_locations: document.getElementById("ob-locations")?.value.trim() || "",
          summary: document.getElementById("ob-summary")?.value.trim() || "",
        });
      } else if (step === 2) {
        const institution = document.getElementById("ob-edu-inst")?.value.trim() || "";
        const degree = document.getElementById("ob-edu-deg")?.value.trim() || "";
        const field_of_study = document.getElementById("ob-edu-field")?.value.trim() || "";
        const endRaw = document.getElementById("ob-edu-end")?.value.trim() || "";
        if (institution || degree) {
          profile = await api.post("/profile/educations/", {
            institution,
            degree,
            field_of_study,
            end_year: endRaw ? parseInt(endRaw, 10) : null,
          });
        }
      } else if (step === 3) {
        const title = document.getElementById("ob-exp-title")?.value.trim() || "";
        const company = document.getElementById("ob-exp-company")?.value.trim() || "";
        const start_date = document.getElementById("ob-exp-start")?.value.trim() || "";
        const isCurrent = Boolean(document.getElementById("ob-exp-current")?.checked);
        const rawEnd = document.getElementById("ob-exp-end")?.value.trim() || "";
        const description = document.getElementById("ob-exp-desc")?.value.trim() || "";
        if (!title && !company && !start_date && !rawEnd && !isCurrent && !description) return;
        const payload = {
          title,
          company,
          start_date: start_date || null,
          end_date: isCurrent ? null : (rawEnd || null),
          current: isCurrent,
          description,
        };
        if (expDraft.id) profile = await api.patch(`/profile/experiences/${expDraft.id}`, payload);
        else profile = await api.post("/profile/experiences/", payload);
        expDraft = normalizeExpDraftFromProfile(profile);
      } else if (step === 4) {
        const name = document.getElementById("ob-proj-name")?.value.trim() || "";
        const technologies = document.getElementById("ob-proj-tech")?.value.trim() || "";
        const url = document.getElementById("ob-proj-url")?.value.trim() || "";
        const description = document.getElementById("ob-proj-desc")?.value.trim() || "";
        if (name) {
          profile = await api.post("/profile/projects/", { name, technologies, url, description });
        }
      } else if (step === 5) {
        const rawSkills = document.getElementById("ob-skills")?.value || "";
        const list = rawSkills.split(",").map((s) => s.trim()).filter(Boolean);
        const existingLower = new Set((profile.skills || []).map((s) => (s.name || "").toLowerCase()));
        for (const name of list) {
          if (!existingLower.has(name.toLowerCase())) {
            profile = await api.post("/profile/skills/", { name, category: "Core", level: 3 });
            existingLower.add(name.toLowerCase());
          }
        }
      } else if (step === 6) {
        const val = (id) => (document.getElementById(id)?.value || "").trim();
        const updates = {
          date_of_birth: val("ob-aa-dob"),
          over_18: val("ob-aa-over18"),
          notice_period: val("ob-aa-notice"),
          total_experience_years: val("ob-aa-exp-yrs"),
          work_authorization_india: val("ob-aa-auth-in"),
          work_authorization_us: val("ob-aa-auth-us"),
          work_authorization_uk: val("ob-aa-auth-uk"),
          work_authorization_canada: val("ob-aa-auth-ca"),
          work_authorization_eu: val("ob-aa-auth-eu"),
          visa_sponsorship: val("ob-aa-sponsor"),
          worked_here_before: val("ob-aa-former"),
          willing_to_travel: val("ob-aa-travel"),
          relocation_willingness: val("ob-aa-relocate"),
          reliable_transportation: val("ob-aa-transport"),
          work_weekends: val("ob-aa-weekends"),
          work_arrangement: val("ob-aa-work-arr"),
          expected_salary: val("ob-aa-salary"),
          current_ctc: val("ob-aa-cur-ctc"),
          employment_type: val("ob-aa-emp-type"),
          highest_education: val("ob-aa-edu-level"),
          expected_graduation_year: val("ob-aa-grad-yr"),
          active_backlogs: val("ob-aa-backlogs"),
          arrear_history: val("ob-aa-arrear-hist"),
          referral_source: val("ob-aa-referral"),
          github_url: val("ob-aa-github"),
          portfolio_url: val("ob-aa-portfolio"),
        };
        const merged = { ...(autoSettings?.saved_answers || {}) };
        for (const [k, v] of Object.entries(updates)) {
          if (v) merged[k] = v;
        }
        const autoSub = Boolean(document.getElementById("ob-aa-autosubmit")?.checked);
        autoSettings = await api.patch("/automation/settings", {
          auto_submit_enabled: autoSub,
          saved_answers: merged,
        });
        if (updates.notice_period) {
          profile = await api.patch("/profile/", { notice_period: updates.notice_period });
        }
      } else if (step === 8) {
        profile = await api.patch("/profile/", { onboarding_completed: true });
      }
    }

    if (chooseFileBtn && fileInput) {
      chooseFileBtn.addEventListener("click", () => fileInput.click());
      fileInput.addEventListener("change", async () => {
        const file = fileInput.files?.[0];
        if (!file) return;
        utils.setButtonLoading(chooseFileBtn, true, "Uploading...");
        utils.showBannerMessage(alertEl, "");
        extractionNote = "";
        try {
          const fd = new FormData();
          fd.append("file", file);
          fd.append("category", "resume");
          fd.append("is_default", "true");
          await api.upload("/documents/upload", fd);
          docs = await api.get("/documents/?category=resume");
          render();
          window.ApplyFlow?.notify("Resume uploaded", "Choose Automatic Extraction or Manual Entry below.");
        } catch (err) {
          utils.showBannerMessage(alertEl, err.message || "Resume upload failed.", "error");
        } finally {
          utils.setButtonLoading(chooseFileBtn, false);
          fileInput.value = "";
        }
      });
    }

    extractBtn?.addEventListener("click", async () => {
      const resumeDoc = latestResumeDoc();
      if (!resumeDoc) return;
      extractBtn.disabled = true;
      manualBtn.disabled = true;
      const origHtml = extractBtn.innerHTML;
      extractBtn.innerHTML = `<span class="onboarding-choice-badge">Working</span><strong>Extracting details from resume…</strong><small>Reading education, experience, projects, skills, and contact info.</small>`;
      utils.showBannerMessage(alertEl, "");
      try {
        const res = await api.post(`/documents/${resumeDoc.id}/extract-profile?apply_to_profile=true`, {});
        profile = await api.get("/profile/");
        const freshMe = await api.get("/auth/me/").catch(() => null);
        if (freshMe?.full_name) user.full_name = freshMe.full_name;
        expDraft = normalizeExpDraftFromProfile(profile);
        entryMode = "extracted";
        const c = res.applied_counts || {};
        extractionNote =
          `Extracted from ${res.document_name} (${res.extraction_source}): ` +
          `${c.educations || 0} education(s), ${c.experiences || 0} experience(s), ` +
          `${c.projects || 0} project(s), ${c.skills || 0} skill(s), ${c.links || 0} link(s). Review and edit any step below.`;
        step = 1;
        render();
      } catch (err) {
        extractBtn.innerHTML = origHtml;
        utils.showBannerMessage(alertEl, err.message || "Could not extract details automatically. Try Enter Details Manually.", "error");
      } finally {
        extractBtn.disabled = false;
        manualBtn.disabled = false;
      }
    });

    manualBtn?.addEventListener("click", () => {
      entryMode = "manual";
      extractionNote = "";
      step = 1;
      render();
    });

    prevBtn.addEventListener("click", () => {
      step = Math.max(0, step - 1);
      render();
    });

    skipBtn?.addEventListener("click", () => {
      step = Math.min(8, step + 1);
      render();
    });

    nextBtn.addEventListener("click", async () => {
      if (saving) return;
      saving = true;
      utils.setButtonLoading(nextBtn, true, step === 8 ? "Finishing..." : "Saving...");
      utils.showBannerMessage(alertEl, "");
      try {
        await persistCurrentStep();
        if (step === 8) {
          window.location.href = utils.pageUrl("/overview");
          return;
        }
        step = Math.min(8, step + 1);
        render();
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Could not save onboarding data.", "error");
      } finally {
        saving = false;
        utils.setButtonLoading(nextBtn, false);
      }
    });

    render();
  });
})();
