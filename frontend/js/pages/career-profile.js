/**
 * ApplyFlow AI — Career Profile Full CRUD
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    let currentUser = user;
    let profile = null;
    let autoSettings = { auto_submit_enabled: true, saved_answers: {} };

    const AUTO_ANSWER_FIELDS = [
      { key: "date_of_birth", label: "Date of birth", type: "date" },
      { key: "over_18", label: "At least 18 years old?", type: "yn" },
      { key: "work_authorization_india", label: "Authorized to work in India?", type: "yn" },
      { key: "work_authorization_us", label: "Authorized to work in United States?", type: "yn" },
      { key: "work_authorization_uk", label: "Authorized to work in UK?", type: "yn" },
      { key: "work_authorization_canada", label: "Authorized to work in Canada?", type: "yn" },
      { key: "work_authorization_eu", label: "Authorized to work in EU?", type: "yn" },
      { key: "visa_sponsorship", label: "Require visa sponsorship?", type: "yn" },
      { key: "worked_here_before", label: "Previously worked at target company?", type: "yn" },
      { key: "willing_to_travel", label: "Willing to travel if required?", type: "yn" },
      { key: "relocation_willingness", label: "Willing to relocate?", type: "yn" },
      { key: "reliable_transportation", label: "Reliable transportation to work?", type: "yn" },
      { key: "work_weekends", label: "Available for weekends / holidays / shifts?", type: "yn" },
      { key: "work_arrangement", label: "Remote / hybrid / on-site comfort", type: "select", options: ["Yes", "No", "Remote only", "Hybrid", "On-site"] },
      { key: "total_experience_years", label: "Total years of experience", type: "text", placeholder: "e.g. 0, 1, 2" },
      { key: "expected_salary", label: "Expected salary / CTC", type: "text", placeholder: "e.g. 6 LPA or $80,000" },
      { key: "current_ctc", label: "Current salary / CTC", type: "text", placeholder: "e.g. 0 / Fresher" },
      { key: "notice_period", label: "Notice period / Start date", type: "text", placeholder: "e.g. Immediate, 2 weeks" },
      { key: "employment_type", label: "Employment type", type: "select", options: ["Full-time", "Internship", "Part-time", "Contract", "Seasonal", "Temporary"] },
      { key: "highest_education", label: "Highest education", type: "select", options: ["High School / Diploma", "Associate Degree", "Bachelor's Degree", "Master's Degree", "Doctorate / PhD"] },
      { key: "expected_graduation_year", label: "Expected graduation year", type: "text", placeholder: "e.g. 2027" },
      { key: "active_backlogs", label: "Active backlogs / standing arrears", type: "text", placeholder: "e.g. 0" },
      { key: "arrear_history", label: "History of arrears / past backlogs?", type: "yn" },
      { key: "referral_source", label: "How did you hear about us?", type: "text", placeholder: "e.g. Company Career Site, LinkedIn" },
      { key: "github_url", label: "GitHub / GitLab URL", type: "text", placeholder: "https://github.com/..." },
      { key: "portfolio_url", label: "Portfolio / Website URL", type: "text", placeholder: "https://..." },
    ];

    const avatarEl = document.getElementById("cp-avatar");
    const nameEl = document.getElementById("cp-name");
    const headlineEl = document.getElementById("cp-headline");
    const pctEl = document.getElementById("cp-pct");
    const barEl = document.getElementById("cp-bar");
    const sectionsEl = document.getElementById("cp-sections");
    const refreshBtn = document.getElementById("cp-refresh-btn");
    const previewBtn = document.getElementById("cp-preview-btn");

    const asideBtns = Array.from(document.querySelectorAll(".aside-links button[data-target-sec]"));
    asideBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        asideBtns.forEach((b) => b.classList.toggle("is-active", b === btn));
        const target = document.getElementById(btn.getAttribute("data-target-sec"));
        if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });

    async function loadProfile(showToast = false) {
      try {
        [currentUser, profile, autoSettings] = await Promise.all([
          api.get("/auth/me/"),
          api.get("/profile/"),
          api.get("/automation/settings").catch(() => ({ auto_submit_enabled: true, saved_answers: {} })),
        ]);
        window.ApplyFlow.state.setState({ user: currentUser, profile });
        window.ApplyFlow.state.hydrateTopbar(currentUser);
        render();
        if (showToast) {
          window.ApplyFlow.notify("Profile refreshed", "Loaded latest records from server.");
        }
      } catch (err) {
        window.ApplyFlow.notify("Error loading profile", err.message);
      }
    }

    function getBreakdown() {
      const serverBreakdown = Array.isArray(profile?.completeness_breakdown) ? profile.completeness_breakdown : [];
      if (serverBreakdown.length) return serverBreakdown;
      return [];
    }

    function getSectionMeta(key) {
      return getBreakdown().find((item) => item.key === key) || null;
    }

    function renderSectionBadge(key) {
      const meta = getSectionMeta(key);
      if (!meta) return "";
      const cls = meta.status === "complete" ? "badge--success" : meta.status === "partial" ? "badge--warning" : "badge--neutral";
      return `<span class="badge ${cls}"><span class="badge__dot"></span>${meta.earned}% / ${meta.weight}%</span>`;
    }

    function renderSectionHint(key) {
      const meta = getSectionMeta(key);
      if (!meta || !meta.remaining || !Array.isArray(meta.missing) || !meta.missing.length) return "";
      return `<div class="section-missing-hint"><strong>${meta.remaining}% pending:</strong> ${utils.escapeHtml(meta.missing.join(" · "))}</div>`;
    }

    function jumpToSection(sectionId) {
      if (!sectionId) return;
      asideBtns.forEach((b) => b.classList.toggle("is-active", b.getAttribute("data-target-sec") === sectionId));
      const target = document.getElementById(sectionId);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
    }

    function renderHeader() {
      const displayName = currentUser?.full_name || currentUser?.email || "User";
      if (avatarEl) avatarEl.textContent = utils.initials(displayName, "AF");
      if (nameEl) nameEl.textContent = displayName;
      if (headlineEl) headlineEl.textContent = profile?.headline || profile?.target_role || "Add your professional headline";
      const breakdown = getBreakdown();
      const pct = breakdown.length
        ? Math.min(100, breakdown.reduce((sum, s) => sum + Number(s.earned || 0), 0))
        : Number(profile?.completeness || 0);
      const remaining = Math.max(0, 100 - pct);
      if (pctEl) pctEl.textContent = `${pct}%`;
      if (barEl) barEl.style.width = `${pct}%`;

      const pendingSummaryEl = document.getElementById("cp-pending-summary");
      const pendingListEl = document.getElementById("cp-pending-list");
      const pendingSections = breakdown.filter((s) => Number(s.remaining || 0) > 0);

      if (pendingSummaryEl) {
        if (!breakdown.length) {
          pendingSummaryEl.textContent = remaining ? `${remaining}% pending` : "All sections complete!";
          pendingSummaryEl.classList.toggle("is-complete", remaining === 0);
        } else if (remaining === 0) {
          pendingSummaryEl.textContent = "All 8 sections complete!";
          pendingSummaryEl.classList.add("is-complete");
        } else {
          const n = pendingSections.length;
          pendingSummaryEl.textContent = `${remaining}% pending · ${n} section${n === 1 ? "" : "s"} left`;
          pendingSummaryEl.classList.remove("is-complete");
        }
      }

      if (pendingListEl) {
        pendingListEl.innerHTML = pendingSections
          .map(
            (s) => `
            <button type="button" class="completion-row" data-jump-sec="${utils.escapeHtml(s.section_id)}" title="${utils.escapeHtml((s.missing || []).join(", "))}">
              <span class="completion-row__label">${utils.escapeHtml(s.label)}</span>
              <span class="completion-row__score ${s.status === "missing" ? "is-missing" : ""}">${s.earned}/${s.weight}%</span>
            </button>`
          )
          .join("");
        pendingListEl.querySelectorAll("button[data-jump-sec]").forEach((btn) => {
          btn.addEventListener("click", () => jumpToSection(btn.getAttribute("data-jump-sec")));
        });
      }

      // Update per-section % pills on every sidebar navigation button
      asideBtns.forEach((btn) => {
        const key = btn.getAttribute("data-sec-key");
        const pill = btn.querySelector("[data-sec-pct]");
        const meta = key ? breakdown.find((s) => s.key === key) : null;
        if (!pill || !meta) return;
        pill.textContent = `${meta.earned}/${meta.weight}%`;
        pill.classList.remove("is-complete", "is-partial", "is-missing");
        pill.classList.add(`is-${meta.status}`);
        pill.title = meta.remaining
          ? `${meta.remaining}% pending: ${(meta.missing || []).join(", ")}`
          : "Complete";
      });

      const aaPill = document.getElementById("cp-aa-pill");
      if (aaPill) {
        const sa = autoSettings?.saved_answers || {};
        const filled = AUTO_ANSWER_FIELDS.filter((f) => String(sa[f.key] || "").trim()).length;
        aaPill.textContent = `${filled}/${AUTO_ANSWER_FIELDS.length}`;
        aaPill.classList.remove("is-complete", "is-partial", "is-missing");
        aaPill.classList.add(filled >= 8 ? "is-complete" : filled > 0 ? "is-partial" : "is-missing");
        aaPill.title = `${filled} of ${AUTO_ANSWER_FIELDS.length} reusable auto-apply answers saved`;
      }
    }

    function renderItemRows(items, emptyText, renderMain, onEdit, onDelete) {
      if (!items || !items.length) {
        return `<div class="af-empty-state"><p style="margin:0;">${utils.escapeHtml(emptyText)}</p></div>`;
      }
      return `<div class="af-item-list">${items
        .map(
          (item) => `
          <div class="af-item-row" data-item-id="${item.id}">
            <div>${renderMain(item)}</div>
            <div class="af-item-row__actions">
              <button type="button" class="button button--ghost" data-action="edit" data-id="${item.id}">Edit</button>
              <button type="button" class="button button--ghost" style="color:var(--danger);" data-action="delete" data-id="${item.id}">Delete</button>
            </div>
          </div>
        `
        )
        .join("")}</div>`;
    }

    function bindRowActions(container, items, onEdit, onDelete) {
      if (!container) return;
      container.querySelectorAll("button[data-action]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const id = Number(btn.dataset.id);
          const item = items.find((x) => x.id === id);
          if (!item) return;
          if (btn.dataset.action === "edit") onEdit(item);
          if (btn.dataset.action === "delete") onDelete(item);
        });
      });
    }

    function openAutoAnswersModal() {
      const sa = autoSettings?.saved_answers || {};
      const fieldsHtml = AUTO_ANSWER_FIELDS.map((f) => {
        const cur = sa[f.key] || (f.key === "notice_period" ? (profile.notice_period || "") : "");
        if (f.type === "yn") {
          return `<label>${utils.escapeHtml(f.label)}<select id="aa-${f.key}">
            <option value="">Not set</option>
            <option value="Yes" ${cur === "Yes" ? "selected" : ""}>Yes</option>
            <option value="No" ${cur === "No" ? "selected" : ""}>No</option>
          </select></label>`;
        }
        if (f.type === "select") {
          return `<label>${utils.escapeHtml(f.label)}<select id="aa-${f.key}">
            <option value="">Not set</option>
            ${f.options.map((o) => `<option value="${utils.escapeHtml(o)}" ${cur === o ? "selected" : ""}>${utils.escapeHtml(o)}</option>`).join("")}
          </select></label>`;
        }
        return `<label>${utils.escapeHtml(f.label)}<input id="aa-${f.key}" type="${f.type === "date" ? "date" : "text"}" value="${utils.escapeHtml(cur)}" placeholder="${utils.escapeHtml(f.placeholder || "")}" /></label>`;
      }).join("");

      utils.openModal({
        title: "Edit auto-apply answers",
        subtitle: "Saved once and reused automatically on every job application form.",
        bodyHtml: `
          <div class="af-form-stack">
            <div class="af-form-grid-2">${fieldsHtml}</div>
            <label class="check-label" style="flex-direction:row;align-items:center;">
              <input type="checkbox" id="aa-autosubmit" ${autoSettings?.auto_submit_enabled !== false ? "checked" : ""} style="width:auto;" />
              Automatically submit supported forms after filling &amp; verifying all required fields
            </label>
          </div>
        `,
        onConfirm: async (backdrop) => {
          const merged = { ...(autoSettings?.saved_answers || {}) };
          for (const f of AUTO_ANSWER_FIELDS) {
            const v = (backdrop.querySelector(`#aa-${f.key}`)?.value || "").trim();
            if (v) merged[f.key] = v;
            else delete merged[f.key];
          }
          const autoSub = Boolean(backdrop.querySelector("#aa-autosubmit")?.checked);
          await api.patch("/automation/settings", {
            auto_submit_enabled: autoSub,
            saved_answers: merged,
          });
          if (merged.notice_period) {
            await api.patch("/profile/", { notice_period: merged.notice_period });
          }
          await loadProfile();
          window.ApplyFlow.notify("Saved", "Auto-apply answers updated for future job applications.");
        },
      });
    }

    function openPersonalModal() {
      utils.openModal({
        title: "Edit personal information",
        subtitle: "Stored securely in your profile",
        bodyHtml: `
          <div class="af-form-stack">
            <div class="af-form-grid-2">
              <label>Full name<input id="m-full-name" value="${utils.escapeHtml(currentUser.full_name || "")}" /></label>
              <label>Headline<input id="m-headline" value="${utils.escapeHtml(profile.headline || "")}" placeholder="e.g. Senior Backend Engineer" /></label>
              <label>Phone<input id="m-phone" value="${utils.escapeHtml(profile.phone || "")}" placeholder="+1 (555) 000-0000" /></label>
              <label>Location / Address<input id="m-address" value="${utils.escapeHtml(profile.address || "")}" placeholder="Austin, TX" /></label>
              <label>Target role<input id="m-target-role" value="${utils.escapeHtml(profile.target_role || "")}" /></label>
              <label>Experience level<input id="m-exp-level" value="${utils.escapeHtml(profile.experience_level || "")}" placeholder="e.g. Senior" /></label>
              <label>Target locations<input id="m-target-locs" value="${utils.escapeHtml(profile.target_locations || "")}" placeholder="Remote, New York" /></label>
              <label>Preferred work style<input id="m-work-style" value="${utils.escapeHtml(profile.work_style || "")}" placeholder="Remote or hybrid" /></label>
              <label>Work authorization<input id="m-work-auth" value="${utils.escapeHtml(profile.work_authorization || "")}" placeholder="e.g. US Citizen / Authorized" /></label>
              <label>Notice period<input id="m-notice" value="${utils.escapeHtml(profile.notice_period || "")}" placeholder="e.g. 2 weeks" /></label>
            </div>
          </div>
        `,
        onConfirm: async (backdrop) => {
          const full_name = backdrop.querySelector("#m-full-name").value.trim();
          if (full_name.length < 2) {
            throw new Error("Full name must be at least 2 characters.");
          }
          await api.patch("/auth/me/", { full_name });
          await api.patch("/profile/", {
            headline: backdrop.querySelector("#m-headline").value.trim(),
            phone: backdrop.querySelector("#m-phone").value.trim(),
            address: backdrop.querySelector("#m-address").value.trim(),
            target_role: backdrop.querySelector("#m-target-role").value.trim(),
            experience_level: backdrop.querySelector("#m-exp-level").value.trim(),
            target_locations: backdrop.querySelector("#m-target-locs").value.trim(),
            work_style: backdrop.querySelector("#m-work-style").value.trim(),
            work_authorization: backdrop.querySelector("#m-work-auth").value.trim(),
            notice_period: backdrop.querySelector("#m-notice").value.trim(),
          });
          await loadProfile();
          window.ApplyFlow.notify("Saved", "Personal information updated.");
        },
      });
    }

    function openSummaryModal() {
      utils.openModal({
        title: "Edit professional summary",
        bodyHtml: `
          <div class="af-form-stack">
            <label>Professional summary
              <textarea id="m-summary" placeholder="Summarize your experience, domain focus, and key strengths...">${utils.escapeHtml(profile.summary || "")}</textarea>
            </label>
          </div>
        `,
        onConfirm: async (backdrop) => {
          const summary = backdrop.querySelector("#m-summary").value.trim();
          await api.patch("/profile/", { summary });
          await loadProfile();
          window.ApplyFlow.notify("Saved", "Professional summary updated.");
        },
      });
    }

    function openChildModal(config, existing = null) {
      const isEdit = Boolean(existing);
      const fieldsHtml = config.fields
        .map((f) => {
          const val = existing ? existing[f.key] ?? "" : f.defaultValue ?? "";
          if (f.type === "textarea") {
            return `<label>${utils.escapeHtml(f.label)}<textarea id="cf-${f.key}" placeholder="${utils.escapeHtml(f.placeholder || "")}">${utils.escapeHtml(val)}</textarea></label>`;
          }
          if (f.type === "checkbox") {
            return `<label class="check-label" style="flex-direction:row;align-items:center;"><input type="checkbox" id="cf-${f.key}" ${val ? "checked" : ""} style="width:auto;" />${utils.escapeHtml(f.label)}</label>`;
          }
          if (f.type === "select") {
            return `<label>${utils.escapeHtml(f.label)}<select id="cf-${f.key}">${f.options.map((o) => `<option value="${utils.escapeHtml(o.value)}" ${String(val) === String(o.value) ? "selected" : ""}>${utils.escapeHtml(o.label)}</option>`).join("")}</select></label>`;
          }
          return `<label>${utils.escapeHtml(f.label)}<input id="cf-${f.key}" type="${f.type || "text"}" value="${utils.escapeHtml(val)}" placeholder="${utils.escapeHtml(f.placeholder || "")}" /></label>`;
        })
        .join("");

      utils.openModal({
        title: `${isEdit ? "Edit" : "Add"} ${config.singular}`,
        bodyHtml: `<div class="af-form-stack">${fieldsHtml}</div>`,
        onConfirm: async (backdrop) => {
          const payload = {};
          for (const f of config.fields) {
            const el = backdrop.querySelector(`#cf-${f.key}`);
            if (f.type === "checkbox") {
              payload[f.key] = Boolean(el.checked);
            } else if (f.type === "number") {
              const raw = el.value.trim();
              if (el.validity.badInput || (raw && !Number.isInteger(Number(raw)))) {
                el.focus();
                throw new Error(`Enter a whole number for ${f.label}.`);
              }
              payload[f.key] = raw ? Number(raw) : null;
            } else {
              payload[f.key] = el.value.trim();
            }
            if (f.required && !payload[f.key]) {
              el.focus();
              throw new Error(`${f.label} is required.`);
            }
          }
          if (config.endpoint === "skills") {
            const duplicate = profile.skills.some(skill => skill.id !== existing?.id &&
              skill.name?.trim().toLowerCase() === payload.name.toLowerCase());
            if (duplicate) {
              backdrop.querySelector("#cf-name").focus();
              throw new Error("This skill is already in your profile. Edit its level instead.");
            }
          }
          if (isEdit) {
            await api.patch(`/profile/${config.endpoint}/${existing.id}`, payload);
          } else {
            await api.post(`/profile/${config.endpoint}/`, payload);
          }
          await loadProfile();
          window.ApplyFlow.notify("Saved", `${config.singular} ${isEdit ? "updated" : "added"}.`);
        },
      });
    }

    function confirmDeleteChild(config, item, labelText) {
      utils.openModal({
        title: `Delete ${config.singular}`,
        confirmText: "Delete",
        danger: true,
        bodyHtml: `<p class="text">Remove <strong>${utils.escapeHtml(labelText)}</strong> from your profile?</p>`,
        onConfirm: async () => {
          await api.del(`/profile/${config.endpoint}/${item.id}`);
          await loadProfile();
          window.ApplyFlow.notify("Deleted", `${config.singular} removed.`);
        },
      });
    }

    const SECTION_CONFIGS = {
      experiences: {
        singular: "experience",
        endpoint: "experiences",
        fields: [
          { key: "title", label: "Job title", required: true, placeholder: "e.g. Senior Product Designer" },
          { key: "company", label: "Company", required: true, placeholder: "e.g. Acme Inc." },
          { key: "start_date", label: "Start date", placeholder: "YYYY-MM" },
          { key: "end_date", label: "End date", placeholder: "YYYY-MM" },
          { key: "current", label: "I currently work here", type: "checkbox" },
          { key: "description", label: "Highlights & responsibilities", type: "textarea" },
        ],
      },
      educations: {
        singular: "education",
        endpoint: "educations",
        fields: [
          { key: "institution", label: "Institution", required: true, placeholder: "e.g. State University" },
          { key: "degree", label: "Degree", required: true, placeholder: "e.g. B.S., BFA" },
          { key: "field_of_study", label: "Field of study", placeholder: "e.g. Computer Science" },
          { key: "start_year", label: "Start year", type: "number", placeholder: "2018" },
          { key: "end_year", label: "End year", type: "number", placeholder: "2022" },
          { key: "gpa", label: "GPA (optional)", placeholder: "3.8" },
        ],
      },
      skills: {
        singular: "skill",
        endpoint: "skills",
        fields: [
          { key: "name", label: "Skill name", required: true, placeholder: "e.g. Python, Figma, SQL" },
          { key: "category", label: "Category", placeholder: "e.g. Technical, Design, Leadership", defaultValue: "Technical" },
          {
            key: "level",
            label: "Proficiency level",
            type: "select",
            defaultValue: 3,
            options: [
              { value: 1, label: "1 — Foundational" },
              { value: 2, label: "2 — Working" },
              { value: 3, label: "3 — Proficient" },
              { value: 4, label: "4 — Advanced" },
              { value: 5, label: "5 — Expert" },
            ],
          },
        ],
      },
      projects: {
        singular: "project",
        endpoint: "projects",
        fields: [
          { key: "name", label: "Project name", required: true },
          { key: "technologies", label: "Technologies / Tools", placeholder: "FastAPI, PostgreSQL, HTML/CSS" },
          { key: "url", label: "Project URL (optional)", placeholder: "https://..." },
          { key: "description", label: "Description & measurable outcomes", type: "textarea" },
        ],
      },
      certifications: {
        singular: "certification",
        endpoint: "certifications",
        fields: [
          { key: "name", label: "Certification name", required: true },
          { key: "issuer", label: "Issuing organization", required: true },
          { key: "date", label: "Date issued", placeholder: "YYYY-MM" },
        ],
      },
      languages: {
        singular: "language",
        endpoint: "languages",
        fields: [
          { key: "name", label: "Language", required: true, placeholder: "e.g. English, Spanish" },
          {
            key: "proficiency",
            label: "Proficiency",
            type: "select",
            defaultValue: "Professional",
            options: [
              { value: "Native / Bilingual", label: "Native / Bilingual" },
              { value: "Fluent", label: "Fluent" },
              { value: "Professional", label: "Professional working" },
              { value: "Conversational", label: "Conversational" },
            ],
          },
        ],
      },
      links: {
        singular: "social link",
        endpoint: "links",
        fields: [
          { key: "platform", label: "Platform", required: true, placeholder: "LinkedIn, GitHub, Portfolio" },
          { key: "url", label: "URL", required: true, placeholder: "https://..." },
        ],
      },
    };

    function render() {
      renderHeader();
      if (!sectionsEl || !profile) return;

      const exps = profile.experiences || [];
      const edus = profile.educations || [];
      const skills = profile.skills || [];
      const projects = profile.projects || [];
      const certs = profile.certifications || [];
      const langs = profile.languages || [];
      const links = profile.links || [];

      sectionsEl.innerHTML = `
        <section class="card profile-section" id="profile-sec-1">
          <div class="section-index">01</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Personal information</h2><p class="text text--small">Contact details, target role, and work preferences</p></div></div>
              <div class="section-heading__actions">${renderSectionBadge("personal")}<button type="button" class="button button--ghost" id="btn-edit-personal">Edit</button></div>
            </div>
            ${renderSectionHint("personal")}
            <div class="profile-detail">
              <div>
                <strong>${utils.escapeHtml(currentUser.full_name || currentUser.email)}</strong>
                <p class="text">${utils.escapeHtml(profile.headline || "No headline set")} · ${utils.escapeHtml(profile.address || "No location set")}</p>
                <p class="text text--small">Target: ${utils.escapeHtml(profile.target_role || "Not set")} · Phone: ${utils.escapeHtml(profile.phone || "Not set")} · Auth: ${utils.escapeHtml(profile.work_authorization || "Not set")}</p>
              </div>
              <span class="badge ${profile.headline ? "badge--success" : "badge--neutral"}"><span class="badge__dot"></span>${profile.headline ? "Saved" : "Incomplete"}</span>
            </div>
          </div>
        </section>

        <section class="card profile-section" id="profile-sec-2">
          <div class="section-index">02</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Professional summary</h2><p class="text text--small">Concise overview used across compatibility checks</p></div></div>
              <div class="section-heading__actions">${renderSectionBadge("summary")}<button type="button" class="button button--ghost" id="btn-edit-summary">Edit</button></div>
            </div>
            ${renderSectionHint("summary")}
            <div class="profile-detail">
              <div>
                <strong>${profile.summary ? "Summary saved" : "No summary yet"}</strong>
                <p class="text">${utils.escapeHtml(profile.summary || "Add a professional summary to describe your core strengths.")}</p>
              </div>
              <span class="badge ${profile.summary ? "badge--success" : "badge--neutral"}"><span class="badge__dot"></span>${profile.summary ? "Complete" : "Empty"}</span>
            </div>
          </div>
        </section>

        <section class="card profile-section" id="profile-sec-3">
          <div class="section-index">03</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Work experience</h2><p class="text text--small">Employment, freelance, internship, and leadership roles</p></div></div>
              <div class="section-heading__actions">${renderSectionBadge("experiences")}<button type="button" class="button button--secondary" id="btn-add-exp">+ Add experience</button></div>
            </div>
            ${renderSectionHint("experiences")}
            <div id="list-experiences">
              ${renderItemRows(exps, "No work experience added yet.", (e) => `
                <strong>${utils.escapeHtml(e.title || "Role")} · ${utils.escapeHtml(e.company || "Company")}</strong>
                <p class="text text--small">${utils.escapeHtml(e.start_date || "")} – ${e.current ? "Present" : utils.escapeHtml(e.end_date || "")}</p>
                ${e.description ? `<p class="text text--small">${utils.escapeHtml(e.description)}</p>` : ""}
              `)}
            </div>
          </div>
        </section>

        <section class="card profile-section" id="profile-sec-4">
          <div class="section-index">04</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Education</h2><p class="text text--small">Degrees, schools, and academic credentials</p></div></div>
              <div class="section-heading__actions">${renderSectionBadge("educations")}<button type="button" class="button button--secondary" id="btn-add-edu">+ Add education</button></div>
            </div>
            ${renderSectionHint("educations")}
            <div id="list-educations">
              ${renderItemRows(edus, "No education entries added yet.", (e) => `
                <strong>${utils.escapeHtml(e.degree || "Degree")}${e.field_of_study ? `, ${utils.escapeHtml(e.field_of_study)}` : ""}</strong>
                <p class="text text--small">${utils.escapeHtml(e.institution || "")} ${e.end_year ? `· ${e.end_year}` : ""} ${e.gpa ? `· GPA ${utils.escapeHtml(e.gpa)}` : ""}</p>
              `)}
            </div>
          </div>
        </section>

        <section class="card profile-section" id="profile-sec-5">
          <div class="section-index">05</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Skills</h2><p class="text text--small">Verified skills matched against job descriptions</p></div></div>
              <div class="section-heading__actions">${renderSectionBadge("skills")}<button type="button" class="button button--secondary" id="btn-add-skill">+ Add skill</button></div>
            </div>
            ${renderSectionHint("skills")}
            <div id="list-skills">
              ${renderItemRows(skills, "No skills added yet.", (s) => `
                <strong>${utils.escapeHtml(s.name || "Skill")}</strong>
                <p class="text text--small">${utils.escapeHtml(s.category || "General")} · Level ${s.level || 1}/5</p>
              `)}
            </div>
          </div>
        </section>

        <section class="card profile-section" id="profile-sec-6">
          <div class="section-index">06</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Projects</h2><p class="text text--small">Portfolio work and measurable outcomes</p></div></div>
              <div class="section-heading__actions">${renderSectionBadge("projects")}<button type="button" class="button button--secondary" id="btn-add-project">+ Add project</button></div>
            </div>
            ${renderSectionHint("projects")}
            <div id="list-projects">
              ${renderItemRows(projects, "No projects added yet.", (p) => `
                <strong>${utils.escapeHtml(p.name || "Project")}</strong>
                <p class="text text--small">${utils.escapeHtml(p.technologies || "")}</p>
                ${p.description ? `<p class="text text--small">${utils.escapeHtml(p.description)}</p>` : ""}
              `)}
            </div>
          </div>
        </section>

        <section class="card profile-section" id="profile-sec-7">
          <div class="section-index">07</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Certifications</h2><p class="text text--small">Licenses and verified credentials</p></div></div>
              <div class="section-heading__actions">${renderSectionBadge("certifications")}<button type="button" class="button button--secondary" id="btn-add-cert">+ Add certification</button></div>
            </div>
            ${renderSectionHint("certifications")}
            <div id="list-certifications">
              ${renderItemRows(certs, "No certifications added yet.", (c) => `
                <strong>${utils.escapeHtml(c.name || "Certification")}</strong>
                <p class="text text--small">${utils.escapeHtml(c.issuer || "")} ${c.date ? `· ${utils.escapeHtml(c.date)}` : ""}</p>
              `)}
            </div>
          </div>
        </section>

        <section class="card profile-section" id="profile-sec-8">
          <div class="section-index">08</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Languages &amp; social links</h2><p class="text text--small">Spoken languages and public profile URLs</p></div></div>
              <div class="section-heading__actions">
                ${renderSectionBadge("languages_links")}
                <button type="button" class="button button--secondary" id="btn-add-lang">+ Language</button>
                <button type="button" class="button button--secondary" id="btn-add-link">+ Social link</button>
              </div>
            </div>
            ${renderSectionHint("languages_links")}
            <div id="list-languages">
              ${renderItemRows(langs, "No languages added yet.", (l) => `
                <strong>${utils.escapeHtml(l.name || "Language")}</strong>
                <p class="text text--small">${utils.escapeHtml(l.proficiency || "")}</p>
              `)}
            </div>
            <hr />
            <div id="list-links">
              ${renderItemRows(links, "No social links added yet.", (l) => `
                <strong>${utils.escapeHtml(l.platform || "Link")}</strong>
                <p class="text text--small">${utils.escapeHtml(l.url || "")}</p>
              `)}
            </div>
          </div>
        </section>

        <section class="card profile-section" id="profile-sec-9">
          <div class="section-index">09</div>
          <div class="profile-section__body">
            <div class="card-heading">
              <div><div><h2 class="title title--2">Auto-apply answers</h2><p class="text text--small">Answer common application questions once so Auto-Apply fills &amp; submits links hands-free</p></div></div>
              <div class="section-heading__actions">
                <span class="badge ${AUTO_ANSWER_FIELDS.filter((f) => String((autoSettings?.saved_answers || {})[f.key] || "").trim()).length >= 8 ? "badge--success" : "badge--warning"}"><span class="badge__dot"></span>${AUTO_ANSWER_FIELDS.filter((f) => String((autoSettings?.saved_answers || {})[f.key] || "").trim()).length} / ${AUTO_ANSWER_FIELDS.length} saved</span>
                <button type="button" class="button button--primary" id="btn-edit-auto-answers">Edit answers</button>
              </div>
            </div>
            <div class="af-item-list">
              ${AUTO_ANSWER_FIELDS.map((f) => {
                const v = (autoSettings?.saved_answers || {})[f.key];
                return `<div class="af-item-row"><div><strong>${utils.escapeHtml(f.label)}</strong><p class="text text--small">${v ? utils.escapeHtml(v) : "Not set yet — click Edit answers once to automate"}</p></div><span class="badge ${v ? "badge--success" : "badge--neutral"}">${v ? "Saved" : "Optional"}</span></div>`;
              }).join("")}
            </div>
          </div>
        </section>
      `;

      document.getElementById("btn-edit-personal")?.addEventListener("click", openPersonalModal);
      document.getElementById("btn-edit-summary")?.addEventListener("click", openSummaryModal);
      document.getElementById("btn-edit-auto-answers")?.addEventListener("click", openAutoAnswersModal);

      document.getElementById("btn-add-exp")?.addEventListener("click", () => openChildModal(SECTION_CONFIGS.experiences));
      document.getElementById("btn-add-edu")?.addEventListener("click", () => openChildModal(SECTION_CONFIGS.educations));
      document.getElementById("btn-add-skill")?.addEventListener("click", () => openChildModal(SECTION_CONFIGS.skills));
      document.getElementById("btn-add-project")?.addEventListener("click", () => openChildModal(SECTION_CONFIGS.projects));
      document.getElementById("btn-add-cert")?.addEventListener("click", () => openChildModal(SECTION_CONFIGS.certifications));
      document.getElementById("btn-add-lang")?.addEventListener("click", () => openChildModal(SECTION_CONFIGS.languages));
      document.getElementById("btn-add-link")?.addEventListener("click", () => openChildModal(SECTION_CONFIGS.links));

      bindRowActions(
        document.getElementById("list-experiences"),
        exps,
        (item) => openChildModal(SECTION_CONFIGS.experiences, item),
        (item) => confirmDeleteChild(SECTION_CONFIGS.experiences, item, `${item.title} at ${item.company}`)
      );
      bindRowActions(
        document.getElementById("list-educations"),
        edus,
        (item) => openChildModal(SECTION_CONFIGS.educations, item),
        (item) => confirmDeleteChild(SECTION_CONFIGS.educations, item, `${item.degree} — ${item.institution}`)
      );
      bindRowActions(
        document.getElementById("list-skills"),
        skills,
        (item) => openChildModal(SECTION_CONFIGS.skills, item),
        (item) => confirmDeleteChild(SECTION_CONFIGS.skills, item, item.name)
      );
      bindRowActions(
        document.getElementById("list-projects"),
        projects,
        (item) => openChildModal(SECTION_CONFIGS.projects, item),
        (item) => confirmDeleteChild(SECTION_CONFIGS.projects, item, item.name)
      );
      bindRowActions(
        document.getElementById("list-certifications"),
        certs,
        (item) => openChildModal(SECTION_CONFIGS.certifications, item),
        (item) => confirmDeleteChild(SECTION_CONFIGS.certifications, item, item.name)
      );
      bindRowActions(
        document.getElementById("list-languages"),
        langs,
        (item) => openChildModal(SECTION_CONFIGS.languages, item),
        (item) => confirmDeleteChild(SECTION_CONFIGS.languages, item, item.name)
      );
      bindRowActions(
        document.getElementById("list-links"),
        links,
        (item) => openChildModal(SECTION_CONFIGS.links, item),
        (item) => confirmDeleteChild(SECTION_CONFIGS.links, item, `${item.platform}: ${item.url}`)
      );
    }

    if (refreshBtn) {
      refreshBtn.addEventListener("click", () => loadProfile(true));
    }

    if (previewBtn) {
      previewBtn.addEventListener("click", () => {
        if (!profile) return;
        utils.openModal({
          title: currentUser?.full_name || "Career Profile Preview",
          subtitle: `${profile.headline || ""} · ${profile.completeness || 0}% complete`,
          cancelText: "Close",
          hideConfirm: true,
          bodyHtml: `
            <div class="af-form-stack">
              <div><strong>Summary</strong><p class="text text--small">${utils.escapeHtml(profile.summary || "Not provided")}</p></div>
              <div><strong>Experience (${(profile.experiences || []).length})</strong><p class="text text--small">${utils.escapeHtml((profile.experiences || []).map((e) => `${e.title} at ${e.company}`).join(", ") || "None")}</p></div>
              <div><strong>Education (${(profile.educations || []).length})</strong><p class="text text--small">${utils.escapeHtml((profile.educations || []).map((e) => `${e.degree} (${e.institution})`).join(", ") || "None")}</p></div>
              <div><strong>Skills (${(profile.skills || []).length})</strong><p class="text text--small">${utils.escapeHtml((profile.skills || []).map((s) => s.name).join(", ") || "None")}</p></div>
              <div><strong>Projects (${(profile.projects || []).length})</strong><p class="text text--small">${utils.escapeHtml((profile.projects || []).map(p => p.name).join(", ") || "None")}</p></div>
              <div><strong>Languages (${(profile.languages || []).length})</strong><p class="text text--small">${utils.escapeHtml((profile.languages || []).map((l) => `${l.name} (${l.proficiency})`).join(", ") || "None")}</p></div>
            </div>
          `,
        });
      });
    }

    await loadProfile();
  });
})();
