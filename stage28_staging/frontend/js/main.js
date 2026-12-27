/**
 * ApplyFlow AI — Core Bootstrap, Accessible Toast Region, Global Search & Notifications
 */
(function () {
  let toastTimer = null;

  function ensureToastRegion() {
    let region = document.querySelector(".af-toast-region");
    if (!region) {
      region = document.createElement("div");
      region.className = "af-toast-region";
      region.setAttribute("aria-live", "polite");
      region.setAttribute("aria-atomic", "true");
      document.body.appendChild(region);
    }
    return region;
  }

  function notify(title, message) {
    const region = ensureToastRegion();
    region.innerHTML = "";
    const toast = document.createElement("div");
    toast.className = "af-toast";
    toast.setAttribute("role", "status");
    toast.setAttribute("title", "Click to dismiss");
    toast.style.cursor = "pointer";
    const strong = document.createElement("strong");
    strong.textContent = title;
    const span = document.createElement("span");
    span.textContent = message || "";
    toast.append(strong, span);
    toast.addEventListener("click", () => {
      if (toastTimer) clearTimeout(toastTimer);
      toast.remove();
    });
    region.appendChild(toast);

    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toast.remove();
    }, 3600);
  }

  async function openGlobalSearch() {
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!api || !utils || !api.getToken()) {
      notify("Sign in required", "Please sign in to search your jobs and applications.");
      return;
    }

    utils.openModal({
      title: "Quick search",
      subtitle: "Search saved jobs and applications",
      bodyHtml: `
        <div class="af-form-stack">
          <input id="af-global-search-input" aria-label="Search jobs and applications" type="search" placeholder="Search role, company, or status..." autofocus />
          <div id="af-global-search-results" aria-live="polite" class="af-item-list">
            <p class="text text--small">Loading your workspace records...</p>
          </div>
        </div>
      `,
      cancelText: "Close",
      hideConfirm: true,
      onRender: async (backdrop) => {
        const input = backdrop.querySelector("#af-global-search-input");
        const resultsEl = backdrop.querySelector("#af-global-search-results");
        let revision = 0;
        let timer;
        async function renderResults() {
          const request = ++revision;
          const query = new URLSearchParams({ search: input.value.trim(), limit: "6" });
          resultsEl.setAttribute("aria-busy", "true");
          const [jobs, apps] = await Promise.allSettled([
            api.get(`/jobs/?${query}`),
            api.get(`/applications/?${query}`),
          ]);
          if (request !== revision || !backdrop.isConnected) return;
          resultsEl.removeAttribute("aria-busy");
          const matchedApps = apps.value || [];
          const matchedJobs = jobs.value || [];
          const rows = [];
          if (jobs.status === "rejected" || apps.status === "rejected") {
            rows.push('<div role="alert">Some results could not load. <button type="button" class="button button--secondary" data-search-retry>Retry</button></div>');
          }
          matchedApps.forEach((a) => {
            rows.push(`
              <a class="af-item-row" href="${utils.pageUrl(`/applications?app_id=${a.id}`)}">
                <div>
                  <strong>${utils.escapeHtml(a.title || "Untitled role")}</strong>
                  <p class="text text--small">Application · ${utils.escapeHtml(a.company || "Unknown")}</p>
                </div>
                ${utils.statusBadge(a.status)}
              </a>
            `);
          });
          matchedJobs.slice(0, 6).forEach((j) => {
            rows.push(`
              <a class="af-item-row" href="${utils.pageUrl(`/ai-job-intelligence?job_id=${j.id}`)}">
                <div>
                  <strong>${utils.escapeHtml(j.title || j.url || "Saved job")}</strong>
                  <p class="text text--small">Job · ${utils.escapeHtml(j.company || j.source || "Workspace")}</p>
                </div>
                <span class="badge badge--info">${utils.escapeHtml(j.analysis_status || "pending")}</span>
              </a>
            `);
          });

          resultsEl.innerHTML = rows.length
            ? rows.join("")
            : `<div class="af-empty-state"><strong>No matching records</strong><p>Try another keyword or add a new job in Job Workspace.</p></div>`;
          resultsEl.querySelector("[data-search-retry]")?.addEventListener("click", renderResults);
        }

        input.addEventListener("input", () => {
          revision++;
          resultsEl.textContent = "Searching...";
          resultsEl.setAttribute("aria-busy", "true");
          clearTimeout(timer);
          timer = setTimeout(() => { if (backdrop.isConnected) renderResults(); }, 200);
        });
        input.focus();
        renderResults();
      },
    });
  }

  async function openNotifications() {
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!api || !utils || !api.getToken()) return;

    utils.openModal({
      title: "Notifications & action items",
      subtitle: "Live items from your application queue",
      bodyHtml: `<div id="af-notify-list" class="af-item-list"><p class="text text--small">Loading queue...</p></div>`,
      cancelText: "Close",
      hideConfirm: true,
      onRender: async (backdrop) => {
        const listEl = backdrop.querySelector("#af-notify-list");
        try {
          const [queue, upcomingRes] = await Promise.all([
            api.get("/applications/queue"),
            api.get("/applications/upcoming?days=7"),
          ]);
          const qItems = Array.isArray(queue) ? queue : [];
          const actionItems = qItems.filter((a) => a.status === "requires_action");
          const shownQueue = [...actionItems, ...qItems.filter(a => a.status !== "requires_action")];
          const planningItems = Array.isArray(upcomingRes?.items) ? upcomingRes.items : [];

          if (!shownQueue.length && !planningItems.length) {
            listEl.innerHTML = `<div class="af-empty-state"><strong>You're all caught up</strong><p>No active queue alerts, overdue items, or upcoming events within 7 days.</p></div>`;
            return;
          }

          const rows = [];
          if (planningItems.length) rows.push("<h3>Dates and reminders</h3>");
          planningItems.forEach((p) => {
            const typeLabel = p.type === "interview" ? "Interview" : p.type === "follow_up" ? "Follow-up" : "Deadline";
            const badgeCls = p.is_overdue ? "badge--danger" : "badge--warning";
            const badgeTxt = p.is_overdue ? `Overdue ${typeLabel}` : typeLabel;
            rows.push(`
              <a class="af-item-row" href="${utils.escapeHtml(utils.pageUrl(p.target_url))}">
                <div>
                  <strong>${utils.escapeHtml(p.title)} · ${utils.escapeHtml(p.company || "Workspace")}</strong>
                  <p class="text text--small">${utils.escapeHtml(typeLabel)} · ${utils.escapeHtml(utils.formatDateTime(p.due_at))}</p>
                </div>
                <span class="badge ${badgeCls}"><span class="badge__dot"></span>${utils.escapeHtml(badgeTxt)}</span>
              </a>
            `);
          });

          if (shownQueue.length) rows.push("<h3>Application queue</h3>");
          shownQueue.forEach((a) => {
            rows.push(`
              <a class="af-item-row" href="${utils.pageUrl(`/applications?tab=${a.status === "requires_action" ? "requires-action" : "active-queue"}&app_id=${a.id}`)}">
                <div>
                  <strong>${utils.escapeHtml(a.title || "Untitled role")} · ${utils.escapeHtml(a.company || "")}</strong>
                  <p class="text text--small">${utils.escapeHtml(a.requires_action_reason || a.current_stage || "In queue")}</p>
                </div>
                ${utils.statusBadge(a.status)}
              </a>
            `);
          });

          listEl.innerHTML = rows.join("");
          const uid = window.ApplyFlow.state?.getState()?.user?.id;
          const items = [...planningItems.map(p => [p.target_url,p.type,p.due_at]),
            ...shownQueue.map(a => [a.id,a.status,a.updated_at])];
          const key = "af-read-" + uid;
          let read = new Set();
          try { if (uid) read = new Set(JSON.parse(sessionStorage.getItem(key) || "[]")); } catch {}
          const ids = items.map(item => JSON.stringify(item));
          const links = [...listEl.querySelectorAll("a")];
          const mark = i => {
            read.add(ids[i]);
            links[i].classList.remove("unread");
            links[i].querySelector(".read-label")?.remove();
            try { if (uid) sessionStorage.setItem(key, JSON.stringify(ids.filter(id => read.has(id)))); } catch {}
          };
          links.forEach((link,i) => {
            if (!read.has(ids[i])) {
              link.classList.add("unread");
              link.querySelector("strong").insertAdjacentHTML("afterbegin", '<small class="read-label">New </small>');
            }
            link.addEventListener("click", () => mark(i));
          });
          if (links.some(link => link.classList.contains("unread"))) {
            const button = document.createElement("button");
            button.className = "button button--secondary";
            button.textContent = "Mark all read for this session";
            button.onclick = () => { links.forEach((_,i) => mark(i)); button.remove(); };
            listEl.prepend(button);
          }
        } catch (err) {
          listEl.innerHTML = '<p role="alert">Notifications could not load.</p><button type="button" class="button button--secondary">Retry</button>';
          listEl.querySelector("button").onclick = openNotifications;
        }
      },
    });
  }

  async function syncNotificationDot() {
    const notifyBtn = document.querySelector(".notify");
    const dot = notifyBtn?.querySelector("i");
    const api = window.ApplyFlow?.api;
    if (!dot || !api || !api.getToken()) {
      if (dot) dot.hidden = true;
      return;
    }
    try {
      const [queue, upcomingRes] = await Promise.all([
        api.getWithMeta("/applications/queue?limit=1"),
        api.get("/applications/upcoming?days=7"),
      ]);
      const qCount = queue.total;
      const uCount = Number(upcomingRes?.total || 0);
      const total = qCount + uCount;
      dot.hidden = total === 0;
      if (notifyBtn) {
        notifyBtn.setAttribute(
          "aria-label",
          total > 0 ? `Notifications (${total} active)` : "Notifications (all caught up)"
        );
      }
    } catch {
      notifyBtn.setAttribute("aria-label", "Notifications (status unavailable)");
      dot.hidden = true;
    }
  }

  window.ApplyFlow = Object.assign(window.ApplyFlow || {}, { notify, openGlobalSearch, openNotifications, syncNotificationDot });

  document.addEventListener("DOMContentLoaded", () => {
    const searchBtn = document.querySelector(".search-button");
    if (searchBtn) {
      searchBtn.removeAttribute("data-demo-action");
      searchBtn.removeAttribute("data-demo-detail");
      searchBtn.addEventListener("click", (e) => {
        e.preventDefault();
        openGlobalSearch();
      });
    }

    const notifyBtn = document.querySelector(".notify");
    if (notifyBtn) {
      notifyBtn.removeAttribute("data-demo-action");
      notifyBtn.removeAttribute("data-demo-detail");
      const dot = notifyBtn.querySelector("i");
      if (dot) dot.hidden = true;
      notifyBtn.addEventListener("click", (e) => {
        e.preventDefault();
        openNotifications();
      });
      syncNotificationDot();
    }
  });

  document.addEventListener("keydown", (event) => {
    if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
      event.preventDefault();
      openGlobalSearch();
    }
  });
})();
