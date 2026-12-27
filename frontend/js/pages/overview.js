/**
 * ApplyFlow AI — Overview Dashboard (Real Backend Data)
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) {
      const greeting = document.getElementById("overview-greeting");
      const subtitle = document.getElementById("overview-subtitle");
      if (greeting) greeting.textContent = "Workspace failed to load";
      if (subtitle) {
        subtitle.textContent = "One or more app scripts did not finish loading. Refresh the page or sign in again.";
      }
      return;
    }

    const user = await auth.requireAuth();
    if (!user) return;

    const dateEyebrow = document.getElementById("overview-date");
    const greetingEl = document.getElementById("overview-greeting");
    const subtitleEl = document.getElementById("overview-subtitle");
    const attentionBanner = document.getElementById("overview-attention-banner");
    const attentionTitle = document.getElementById("overview-attention-title");
    const attentionDesc = document.getElementById("overview-attention-desc");

    const profilePctEl = document.getElementById("ov-profile-pct");
    const profileRingEl = document.getElementById("ov-profile-ring");
    const profileRingText = document.getElementById("ov-profile-ring-text");
    const profileBarEl = document.getElementById("ov-profile-bar");
    const profileTipEl = document.getElementById("ov-profile-tip");

    const activeCountEl = document.getElementById("ov-active-count");
    const activeSubEl = document.getElementById("ov-active-sub");
    const activeBadgeEl = document.getElementById("ov-active-badge");

    const submittedCountEl = document.getElementById("ov-submitted-count");
    const submittedSubEl = document.getElementById("ov-submitted-sub");
    const submittedBadgeEl = document.getElementById("ov-submitted-badge");

    const attentionCountEl = document.getElementById("ov-attention-count");
    const attentionSubEl = document.getElementById("ov-attention-sub");

    const copilotMainEl = document.getElementById("ov-copilot-main");
    const copilotListEl = document.getElementById("ov-copilot-list");

    const activityListEl = document.getElementById("ov-activity-list");
    const chartLabelsEl = document.getElementById("ov-chart-labels");
    const chartBarsEl = document.getElementById("ov-chart-bars");
    const chartLegendEl = document.getElementById("ov-chart-legend");

    const quickInput = document.getElementById("quick-link");
    const quickBtn = document.getElementById("quick-analyze-btn");
    const upcomingBadgeEl = document.getElementById("ov-upcoming-badge");
    const upcomingListEl = document.getElementById("ov-upcoming-list");

    // Set current local date & time-of-day greeting
    const now = new Date();
    if (dateEyebrow) {
      dateEyebrow.textContent = now
        .toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" })
        .toUpperCase();
    }
    const hour = now.getHours();
    const partOfDay = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
    const firstName = (user.full_name || user.email || "there").trim().split(/\s+/)[0];
    if (greetingEl) greetingEl.textContent = `${partOfDay}, ${firstName}`;

    try {
      const [overview, profile, upcoming] = await Promise.all([
        api.get("/applications/overview"),
        api.get("/profile/").catch(() => null),
        api.get("/applications/upcoming?days=30").catch(() => ({ items: [], total: 0, overdue_count: 0 })),
      ]);

      if (upcomingBadgeEl) {
        const totalUp = Number(upcoming?.total || 0);
        const overdueUp = Number(upcoming?.overdue_count || 0);
        upcomingBadgeEl.className = overdueUp > 0 ? "badge badge--danger" : totalUp > 0 ? "badge badge--warning" : "badge badge--info";
        upcomingBadgeEl.innerHTML = `<span class="badge__dot"></span>${overdueUp > 0 ? `${overdueUp} overdue · ` : ""}${totalUp} scheduled`;
      }
      if (upcomingListEl) {
        const items = Array.isArray(upcoming?.items) ? upcoming.items : [];
        if (!items.length) {
          upcomingListEl.innerHTML = `<div class="af-empty-state"><strong>No upcoming deadlines or interviews</strong><p>Add a job deadline in Job Workspace or schedule an interview/follow-up in Applications.</p></div>`;
        } else {
          upcomingListEl.innerHTML = items
            .slice(0, 8)
            .map((it) => {
              const typeLabel = it.type === "interview" ? "Interview" : it.type === "follow_up" ? "Follow-up" : "Deadline";
              const bCls = it.is_overdue ? "badge--danger" : it.days_until <= 7 ? "badge--warning" : "badge--neutral";
              const bTxt = it.is_overdue ? `Overdue ${typeLabel}` : it.days_until <= 7 ? `${typeLabel} soon` : typeLabel;
              return `
                <a class="af-item-row" href="${utils.escapeHtml(utils.pageUrl(it.target_url))}">
                  <div>
                    <strong>${utils.escapeHtml(it.title)}</strong>
                    <p class="text text--small">${utils.escapeHtml(it.company || "Workspace")} · ${utils.escapeHtml(typeLabel)} · ${utils.escapeHtml(utils.formatDateTime(it.due_at))}</p>
                  </div>
                  <span class="badge ${bCls}"><span class="badge__dot"></span>${utils.escapeHtml(bTxt)}</span>
                </a>
              `;
            })
            .join("");
        }
      }

      if (subtitleEl) {
        if (overview.total_applications === 0 && overview.saved_jobs === 0) {
          subtitleEl.textContent = "Add your first job link or complete your career profile to get started.";
        } else {
          subtitleEl.textContent = `${overview.total_applications} ${overview.total_applications === 1 ? "application" : "applications"} overall. ${overview.in_progress} in progress and ${overview.requires_action} awaiting your input.`;
        }
      }

      // Attention banner
      if (attentionBanner) {
        const firstAction = (overview.recent_activity || []).find((a) => a.status === "requires_action");
        if (overview.requires_action > 0) {
          attentionBanner.hidden = false;
          if (attentionTitle) {
            attentionTitle.textContent =
              overview.requires_action === 1
                ? "One application needs your input"
                : `${overview.requires_action} applications need your input`;
          }
          if (attentionDesc) {
            attentionDesc.textContent = firstAction
              ? `${firstAction.company}: ${firstAction.requires_action_reason || "Action required before continuing."}`
              : "Review paused applications in your queue.";
          }
        } else {
          attentionBanner.hidden = true;
        }
      }

      // Profile strength
      const pct = Number(overview.profile_completeness || 0);
      if (profilePctEl) profilePctEl.textContent = `${pct}%`;
      if (profileRingEl) profileRingEl.style.setProperty("--ring", `${pct}%`);
      if (profileRingText) profileRingText.textContent = String(pct);
      if (profileBarEl) profileBarEl.style.width = `${pct}%`;
      if (profileTipEl) {
        const missing = [];
        if (!profile?.summary) missing.push("a professional summary");
        if (!profile?.experiences?.length) missing.push("work experience");
        if (!profile?.skills?.length) missing.push("skills");
        if (!profile?.educations?.length) missing.push("education");
        profileTipEl.textContent = missing.length
          ? `Add ${missing.slice(0, 2).join(" and ")} to strengthen job matching.`
          : "Your core career profile sections are filled in.";
      }

      // Pipeline / Submissions / Attention KPI cards
      if (activeCountEl) activeCountEl.textContent = String(overview.in_progress || 0);
      if (activeSubEl) {
        activeSubEl.textContent = `Across ${overview.unique_companies || 0} compan${overview.unique_companies === 1 ? "y" : "ies"}`;
      }
      if (activeBadgeEl) {
        activeBadgeEl.textContent = `${overview.interviews || 0} interview${overview.interviews === 1 ? "" : "s"}`;
      }

      if (submittedCountEl) submittedCountEl.textContent = String(overview.submitted || 0);
      if (submittedSubEl) {
        submittedSubEl.textContent = overview.submitted > 0 ? "Verified application records" : "No verified submissions yet";
      }
      if (submittedBadgeEl) {
        submittedBadgeEl.textContent = `${overview.total_applications || 0} total`;
      }

      if (attentionCountEl) attentionCountEl.textContent = String(overview.requires_action || 0);
      if (attentionSubEl) {
        attentionSubEl.textContent =
          overview.requires_action > 0
            ? `${overview.requires_action} awaiting your action`
            : `${overview.saved_jobs || 0} saved job${overview.saved_jobs === 1 ? "" : "s"} in workspace`;
      }

      // Data-driven next steps (no hardcoded projects or percentages)
      if (copilotMainEl) {
        if (overview.documents_count === 0) {
          copilotMainEl.innerHTML = `
            <span>01</span>
            <div>
              <strong>Upload your primary resume</strong>
              <p class="text">No documents uploaded yet. Upload a PDF or DOCX resume to unlock tailored review and matching.</p>
              <div class="chip-row"><span>Document Studio</span><span>Required for applying</span></div>
            </div>
            <a class="button button--secondary" href="${utils.pageUrl("/documents")}">Upload resume</a>
          `;
        } else if (overview.saved_jobs === 0) {
          copilotMainEl.innerHTML = `
            <span>01</span>
            <div>
              <strong>Add target job links to your workspace</strong>
              <p class="text">You have ${overview.documents_count} document(s) ready. Save job postings to run profile compatibility analysis.</p>
              <div class="chip-row"><span>Job Workspace</span><span>Next step</span></div>
            </div>
            <a class="button button--secondary" href="${utils.pageUrl("/job-workspace")}">Add jobs</a>
          `;
        } else {
          copilotMainEl.innerHTML = `
            <span>01</span>
            <div>
              <strong>Review ${overview.saved_jobs} saved job${overview.saved_jobs === 1 ? "" : "s"} and active drafts</strong>
              <p class="text">Compare requirements against your verified profile before approving any application.</p>
              <div class="chip-row"><span>${overview.saved_jobs} saved jobs</span><span>${overview.documents_count} documents</span></div>
            </div>
            <a class="button button--secondary" href="${utils.pageUrl("/ai-job-intelligence")}">Open intelligence</a>
          `;
        }
      }

      if (copilotListEl) {
        const items = [];
        items.push(`
          <div>
            <span class="number">02</span>
            <div>
              <strong>Profile completeness is ${pct}%</strong>
              <p class="text text--small">${(profile?.skills || []).length} skill(s) · ${(profile?.experiences || []).length} experience(s) · ${(profile?.educations || []).length} education(s)</p>
            </div>
            <a class="circle-arrow" href="${utils.pageUrl("/career")}" aria-label="Edit career profile"><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg></a>
          </div>
        `);
        items.push(`
          <div>
            <span class="number">03</span>
            <div>
              <strong>${overview.requires_action > 0 ? `${overview.requires_action} application(s) require action` : "Track applications and outcomes"}</strong>
              <p class="text text--small">${overview.submitted || 0} submitted · ${overview.interviews || 0} interview(s) · ${overview.failed || 0} failed</p>
            </div>
            <a class="circle-arrow" href="${utils.pageUrl("/applications")}" aria-label="View applications"><svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg></a>
          </div>
        `);
        copilotListEl.innerHTML = items.join("");
      }

      // Recent application activity
      if (activityListEl) {
        const recent = overview.recent_activity || [];
        if (!recent.length) {
          activityListEl.innerHTML = `
            <div class="af-empty-state">
              <strong>No applications yet</strong>
              <p>Save a job in Job Workspace and review your details to create your first application record.</p>
              <a class="button button--secondary" href="${utils.pageUrl("/job-workspace")}">Go to Job Workspace</a>
            </div>
          `;
        } else {
          activityListEl.innerHTML = recent
            .map((a) => {
              const logo = utils.initials(a.company, "JB");
              const when = utils.formatRelativeTime(a.submitted_at || a.created_at);
              return `
                <a class="app-row" href="${utils.pageUrl(`/applications?app_id=${a.id}`)}">
                  <span class="company-logo">${utils.escapeHtml(logo)}</span>
                  <span class="app-row__main"><strong>${utils.escapeHtml(a.title)}</strong><small>${utils.escapeHtml(a.company)}</small></span>
                  ${utils.statusBadge(a.status)}
                  <span class="app-date">${utils.escapeHtml(when)}</span>
                  <svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg>
                </a>
              `;
            })
            .join("");
        }
      }

      // Weekly momentum chart from real timestamps
      const stages = document.getElementById("pipeline-stages");
      const counts = overview.counts_by_status;
      if (stages) {
        const rows = [
          ["Active queue", "active-queue", overview.in_progress - (counts?.draft || 0) + overview.requires_action],
          ["Submitted", "submitted", overview.submitted],
          ["Interview", "interview", overview.interviews],
          ["Rejected", "rejected", counts?.rejected],
          ["Failed", "failed", overview.failed],
        ];
        if (!counts) rows[0] = ["Needs action", "requires-action", overview.requires_action];
        else rows.unshift(["Drafts", "all", counts.draft || 0]);
        stages.innerHTML = overview.total_applications ? rows.filter(row => row[2] != null).map(([name,tab,n]) =>
          `<a href="/applications?tab=${tab}"><span>${name}</span><progress max="${overview.total_applications}" value="${n}" aria-label="${name}"></progress><b>${n}</b></a>`
        ).join("") : '<div class="af-empty-state"><p>Your first draft starts the pipeline.</p><a class="text-link" href="/job-workspace">Add a job</a></div>';
      }
      const momentum = overview.weekly_momentum || [];
      const maxVal = Math.max(4, ...momentum.map((d) => d.total || 0));
      if (chartLabelsEl) {
        const step = Math.ceil(maxVal / 3);
        chartLabelsEl.innerHTML = `<span>${step * 3}</span><span>${step * 2}</span><span>${step}</span><span>0</span>`;
      }
      if (chartBarsEl) {
        chartBarsEl.innerHTML = momentum
          .map((d) => {
            const h = d.total > 0 ? Math.max(10, Math.round((d.total / maxVal) * 100)) : 4;
            const cls = d.submitted > 0 ? "highlight" : "";
            return `<div title="${utils.escapeHtml(`${d.date}: ${d.total} application(s)`)}"><span class="${cls}" style="height: ${h}%"></span><small>${utils.escapeHtml(d.label)}</small></div>`;
          })
          .join("");
      }
      if (chartLegendEl) {
        const weekSubmitted = momentum.reduce((sum, d) => sum + (d.submitted || 0), 0);
        const weekInProg = momentum.reduce((sum, d) => sum + (d.in_progress || 0), 0);
        chartLegendEl.innerHTML = `
          <span><i class="blue-dot"></i>Submitted ${weekSubmitted}</span>
          <span><i class="pale-dot"></i>In progress ${weekInProg}</span>
        `;
      }
    } catch (err) {
      window.ApplyFlow?.notify("Failed to load overview", err.message || "Could not load dashboard metrics.");
    }

    // Quick job submission
    if (quickBtn && quickInput) {
      let submittingQuick = false;
      quickBtn.addEventListener("click", async (e) => {
        e.preventDefault();
        if (submittingQuick) return;
        const urlVal = quickInput.value.trim();
        if (!utils.isValidHttpUrl(urlVal)) {
          window.ApplyFlow?.notify("Invalid URL", "Enter a valid http:// or https:// job posting link.");
          quickInput.focus();
          return;
        }
        submittingQuick = true;
        utils.setButtonLoading(quickBtn, true, "Saving...");
        try {
          const job = await api.post("/jobs/", { url: urlVal, extract: true });
          if (job.description) {
            window.location.href = utils.pageUrl(`/ai-job-intelligence?job_id=${job.id}`);
          } else {
            window.location.href = utils.pageUrl(`/job-workspace?job_id=${job.id}`);
          }
        } catch (err) {
          window.ApplyFlow?.notify("Could not add job", err.message || "Failed to save job link.");
        } finally {
          submittingQuick = false;
          utils.setButtonLoading(quickBtn, false);
        }
      });
    }
  });
})();
