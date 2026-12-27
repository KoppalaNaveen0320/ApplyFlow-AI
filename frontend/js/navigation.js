/**
 * ApplyFlow AI — Single-Row Primary Navigation & Workspace Directories (Phase 5.1)
 *
 * One compact 56px top bar with 6 directly clickable primary destinations:
 *   Overview · Career · Opportunities · Applications · Interviews · Insights
 *
 * Settings remains accessible through the Account menu (and mobile directory drawer).
 * Secondary dropdowns are reserved exclusively for Quick Add and Account menu actions.
 *
 * Each primary workspace renders a compact, purposeful, in-flow module directory
 * inside <main> so all 12 modules stay 1-click accessible with zero double-row header
 * chrome, zero nested dropdown mazes, and zero permanent vertical sidebar.
 */
(function () {
  const current = document.body.dataset.page || "";
  const AUTH_ONLY_PAGES = new Set(["login", "register", "onboarding"]);

  const ICONS = {
    overview: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" /><rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" /></svg>`,
    "action-center": `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 11l3 3L22 4" /><path d="M21 12v7a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11" /></svg>`,
    career: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="4" /><path d="M4.5 21a7.5 7.5 0 0 1 15 0" /></svg>`,
    documents: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 2h8l4 4v16H6z" /><path d="M14 2v5h5M9 12h6M9 16h6" /></svg>`,
    workspace: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7.5.5l2-2a5 5 0 0 0-7-7l-1.2 1.2" /><path d="M14 11a5 5 0 0 0-7.5-.5l-2 2a5 5 0 0 0 7 7l1.2-1.2" /></svg>`,
    intelligence: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m12 2 1.6 5.1L19 9l-5.4 1.9L12 16l-1.6-5.1L5 9l5.4-1.9z" /><path d="m19 16 .8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8z" /></svg>`,
    review: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" /><path d="M14 2v6h6M9 15l2 2 4-4" /></svg>`,
    applications: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="7" width="18" height="13" rx="2" /><path d="M8 7V4h8v3M3 12h18M10 12v2h4v-2" /></svg>`,
    automation: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z" /></svg>`,
    interview: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" /></svg>`,
    readiness: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 20V10M18 20V4M6 20v-4" /></svg>`,
    analytics: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 3v18h18" /><path d="m7 14 4-4 4 4 5-6" /></svg>`,
    settings: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3" /><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.01A1.65 1.65 0 0 0 9.91 3.1V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51h.01a1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.01a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" /></svg>`,
    logout: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" /><path d="m16 17 5-5-5-5M21 12H9" /></svg>`,
    chevron: `<svg class="icon af-chevron" width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6" /></svg>`,
    arrowRight: `<svg class="icon af-step-arrow" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6" /></svg>`,
    check: `<svg class="icon af-check" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m5 12 4 4L19 6" /></svg>`,
    plus: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 5v14M5 12h14" /></svg>`,
    search: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="10.5" cy="10.5" r="7" /><path d="m16 16 5 5" /></svg>`,
    bell: `<svg class="icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.85" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4" /></svg>`,
    menu: `<svg class="icon" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6h16M4 12h16M4 18h16" /></svg>`,
    close: `<svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18M6 6l12 12" /></svg>`,
    more: `<svg class="icon" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="5" cy="12" r="1.5" /><circle cx="12" cy="12" r="1.5" /><circle cx="19" cy="12" r="1.5" /></svg>`,
    upload: `<svg class="icon" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 16V4M7 9l5-5 5 5M4 20h16" /></svg>`,
  };

  /**
   * 6 single-row primary destinations.
   * Each maps cleanly to its dedicated workspace directory containing all sibling modules.
   * Settings stays in the Account menu (and mobile drawer).
   */
  const WORKSPACES = [
    {
      id: "overview",
      label: "Overview",
      href: "/overview",
      icon: "overview",
      variant: "pills",
      match: ["overview", "action-center"],
      modules: [
        { key: "overview", label: "Dashboard", href: "/overview", icon: "overview", hint: "Pipeline & priorities" },
        { key: "action-center", label: "Action Center", href: "/action-center", icon: "action-center", hint: "Deadlines & follow-ups" },
      ],
    },
    {
      id: "career",
      label: "Career",
      href: "/career",
      icon: "career",
      variant: "underline",
      match: ["career", "documents"],
      modules: [
        { key: "career", label: "Career Profile", href: "/career", icon: "career", hint: "Skills, roles & facts" },
        { key: "documents", label: "Documents", href: "/documents", icon: "documents", hint: "Resumes & usage" },
      ],
    },
    {
      id: "opportunities",
      label: "Opportunities",
      href: "/job-workspace",
      icon: "workspace",
      variant: "sequence",
      match: ["workspace", "intelligence"],
      modules: [
        { key: "workspace", label: "Job Workspace", href: "/job-workspace", icon: "workspace", hint: "Save & triage listings", step: "01" },
        { key: "intelligence", label: "Job Intelligence", href: "/ai-job-intelligence", icon: "intelligence", hint: "Match & evidence proof", step: "02" },
      ],
    },
    {
      id: "applications",
      label: "Applications",
      href: "/applications",
      icon: "applications",
      variant: "rail",
      match: ["review", "applications", "automation"],
      modules: [
        { key: "review", label: "Application Review", href: "/application-review", icon: "review", hint: "Approve drafts & answers" },
        { key: "applications", label: "Applications", href: "/applications", icon: "applications", hint: "Track queue & outcomes" },
        { key: "automation", label: "Auto-Apply Engine", href: "/automation", icon: "automation", hint: "Batch fill & submit" },
      ],
    },
    {
      id: "interviews",
      label: "Interviews",
      href: "/interview-prep",
      icon: "interview",
      variant: "studio",
      match: ["interview", "readiness"],
      modules: [
        { key: "interview", label: "Interview Prep", href: "/interview-prep", icon: "interview", hint: "Practice job-specific Q&A" },
        { key: "readiness", label: "Readiness", href: "/interview-readiness", icon: "readiness", hint: "Coverage & weak areas" },
      ],
    },
    {
      id: "insights",
      label: "Insights",
      href: "/analytics",
      icon: "analytics",
      variant: "single",
      match: ["analytics"],
      modules: [
        { key: "analytics", label: "Career Analytics", href: "/analytics", icon: "analytics", hint: "Trends & outcomes" },
      ],
      related: [
        { label: "Dashboard", href: "/overview" },
        { label: "Readiness", href: "/interview-readiness" },
      ],
    },
  ];

  const DRAWER_GROUPS = [
    ...WORKSPACES,
    {
      id: "account",
      label: "Account",
      modules: [
        { key: "settings", label: "Settings", href: "/settings", icon: "settings", hint: "Security & preferences" },
      ],
    },
  ];

  const QUICK_ADD_ITEMS = [
    { label: "Auto-Apply batch", href: "/automation", icon: "automation", desc: "Paste multiple job URLs to automate" },
    { label: "Add job links", href: "/job-workspace", icon: "workspace", desc: "Paste one or more job URLs" },
    { label: "Upload resume", href: "/documents", icon: "upload", desc: "Add PDF, DOCX, or TXT document" },
    { label: "Draft application", href: "/application-review", icon: "review", desc: "Prepare answers for a saved role" },
    { label: "Start interview prep", href: "/interview-prep", icon: "interview", desc: "Generate job-specific questions" },
    { label: "Open Action Center", href: "/action-center", icon: "action-center", desc: "Triage overdue & upcoming tasks" },
  ];

  const pageUrl = (path) => (window.ApplyFlow?.utils?.pageUrl ? window.ApplyFlow.utils.pageUrl(path) : path);
  const esc = (val) => (window.ApplyFlow?.utils?.escapeHtml ? window.ApplyFlow.utils.escapeHtml(val) : String(val ?? ""));

  /* -----------------------------------------------------------------------
   * Secondary Action Menus ONLY (Quick Add & Account Menu)
   * --------------------------------------------------------------------- */
  const menus = [];
  let activeMenu = null;

  function clampMenuToViewport(panel) {
    panel.classList.remove("af-menu-panel--align-end");
    panel.style.left = "";
    panel.style.right = "";
    const rect = panel.getBoundingClientRect();
    const margin = 8;
    if (rect.right > window.innerWidth - margin) {
      panel.classList.add("af-menu-panel--align-end");
      const flipped = panel.getBoundingClientRect();
      if (flipped.left < margin) {
        panel.style.right = "auto";
        panel.style.left = `${margin - (panel.offsetParent?.getBoundingClientRect().left || 0)}px`;
      }
    } else if (rect.left < margin) {
      panel.style.left = `${margin - (panel.offsetParent?.getBoundingClientRect().left || 0)}px`;
    }
  }

  function closeAllMenus({ except = null, returnFocus = false } = {}) {
    menus.forEach((m) => {
      if (m === except) return;
      if (!m.panel.hidden) {
        m.panel.hidden = true;
        m.trigger.setAttribute("aria-expanded", "false");
        m.container.classList.remove("is-open");
        if (returnFocus && activeMenu === m) {
          m.trigger.focus({ preventScroll: true });
        }
      }
    });
    if (!except) activeMenu = null;
  }

  function getMenuItems(panel) {
    return Array.from(panel.querySelectorAll('[role="menuitem"]:not([disabled])')).filter(
      (el) => !el.hidden && el.offsetParent !== null
    );
  }

  function openMenu(menu, focusTarget = "none") {
    closeAllMenus({ except: menu });
    menu.panel.hidden = false;
    menu.trigger.setAttribute("aria-expanded", "true");
    menu.container.classList.add("is-open");
    activeMenu = menu;
    clampMenuToViewport(menu.panel);

    const items = getMenuItems(menu.panel);
    if (!items.length) return;
    if (focusTarget === "first") {
      const currentItem = items.find((el) => el.getAttribute("aria-current") === "page");
      (currentItem || items[0]).focus({ preventScroll: true });
    } else if (focusTarget === "last") {
      items[items.length - 1].focus({ preventScroll: true });
    }
  }

  function registerMenu(container, trigger, panel) {
    const entry = { container, trigger, panel };
    menus.push(entry);

    trigger.setAttribute("aria-haspopup", "menu");
    trigger.setAttribute("aria-expanded", "false");
    if (panel.id) trigger.setAttribute("aria-controls", panel.id);
    panel.hidden = true;

    trigger.addEventListener("click", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (panel.hidden) openMenu(entry, "none");
      else closeAllMenus({ returnFocus: false });
    });

    trigger.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "Enter" || e.key === " ") {
        if (e.key === "ArrowDown" || panel.hidden) {
          e.preventDefault();
          openMenu(entry, "first");
        } else {
          e.preventDefault();
          closeAllMenus();
        }
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        openMenu(entry, "last");
      } else if (e.key === "Escape" && !panel.hidden) {
        e.preventDefault();
        closeAllMenus({ returnFocus: true });
      }
    });

    panel.addEventListener("pointerdown", (e) => {
      if (!e.target.closest("a, button, input, select, textarea, [tabindex]")) {
        e.preventDefault();
      }
    });

    panel.addEventListener("click", (e) => {
      const item = e.target.closest('[role="menuitem"]');
      if (item && item.tagName === "A") closeAllMenus();
    });

    panel.addEventListener("keydown", (e) => {
      const items = getMenuItems(panel);
      if (!items.length) return;
      const idx = items.indexOf(document.activeElement);

      if (e.key === "Escape") {
        e.preventDefault();
        e.stopPropagation();
        closeAllMenus({ returnFocus: true });
      } else if (e.key === "ArrowDown") {
        e.preventDefault();
        items[(idx + 1) % items.length].focus();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        items[(idx - 1 + items.length) % items.length].focus();
      } else if (e.key === "Home") {
        e.preventDefault();
        items[0].focus();
      } else if (e.key === "End") {
        e.preventDefault();
        items[items.length - 1].focus();
      }
    });

    container.addEventListener("focusout", (e) => {
      if (!e.relatedTarget) return;
      if (!panel.hidden && !container.contains(e.relatedTarget)) {
        closeAllMenus();
      }
    });

    return entry;
  }

  document.addEventListener("pointerdown", (e) => {
    if (activeMenu && !activeMenu.container.contains(e.target)) {
      closeAllMenus();
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && activeMenu) {
      e.preventDefault();
      closeAllMenus({ returnFocus: true });
    }
  });

  /* -----------------------------------------------------------------------
   * Account User Sync
   * --------------------------------------------------------------------- */
  function renderAccountUser(user) {
    const nameEl = document.getElementById("af-account-name");
    const emailEl = document.getElementById("af-account-email");
    const avatarEls = document.querySelectorAll(".topbar .avatar");
    const initials = window.ApplyFlow?.utils?.initials?.(user?.full_name || user?.email, "AF") || "AF";

    if (user) {
      if (nameEl) nameEl.textContent = user.full_name || "Signed-in user";
      if (emailEl) emailEl.textContent = user.email || "";
      avatarEls.forEach((el) => {
        el.textContent = initials;
        el.setAttribute("title", `${user.full_name || user.email} — Account menu`);
      });
    } else {
      if (nameEl) nameEl.textContent = "Account";
      if (emailEl) emailEl.textContent = "Manage settings & session";
    }
  }

  /* -----------------------------------------------------------------------
   * Purposeful In-Page Workspace Directory (per primary workspace)
   * Keeps all 12 modules 1-click accessible WITHOUT a second sticky header row.
   * --------------------------------------------------------------------- */
  function injectWorkspaceDirectory(main) {
    if (!main || main.querySelector(".af-ws-dir") || main.querySelector(".af-breadcrumb")) return;
    const header = main.querySelector(".page-header");
    if (!header) return;

    if (current === "settings") {
      const nav = document.createElement("nav");
      nav.className = "af-ws-dir af-ws-dir--account";
      nav.setAttribute("aria-label", "Account context");
      nav.innerHTML = `
        <div class="af-ws-dir__trail">
          <span class="af-ws-dir__eyebrow">Account</span>
          <span class="af-ws-dir__sep" aria-hidden="true">/</span>
          <span class="af-ws-dir__current" aria-current="page">Settings</span>
        </div>
        <a class="af-ws-dir__back" href="${esc(pageUrl("/overview"))}">Back to Overview</a>
      `;
      header.parentNode.insertBefore(nav, header);
      return;
    }

    const ws = WORKSPACES.find((w) => w.match.includes(current));
    if (!ws) return;

    const nav = document.createElement("nav");
    nav.className = `af-ws-dir af-ws-dir--${ws.variant}`;
    nav.setAttribute("aria-label", `${ws.label} workspace`);
    nav.dataset.workspace = ws.id;

    if (ws.variant === "single") {
      const mod = ws.modules[0];
      const relatedLinks = (ws.related || [])
        .map((r) => `<a class="af-ws-related" href="${esc(pageUrl(r.href))}">${esc(r.label)}</a>`)
        .join("");
      nav.innerHTML = `
        <div class="af-ws-dir__trail">
          <span class="af-ws-dir__eyebrow">${esc(ws.label)}</span>
          <span class="af-ws-dir__sep" aria-hidden="true">/</span>
          <span class="af-ws-dir__current" aria-current="page">${esc(mod.label)}</span>
          <span class="af-ws-dir__hint">${esc(mod.hint)}</span>
        </div>
        <div class="af-ws-dir__related">${relatedLinks}</div>
      `;
    } else if (ws.variant === "sequence") {
      nav.innerHTML = `
        <span class="af-ws-dir__eyebrow">${esc(ws.label)}</span>
        <div class="af-ws-dir__items">
          ${ws.modules
            .map((m, idx) => {
              const active = m.key === current;
              const connector = idx > 0 ? `<span class="af-ws-seq-arrow" aria-hidden="true">${ICONS.arrowRight}</span>` : "";
              return `${connector}<a class="af-ws-link af-ws-link--seq${active ? " is-active" : ""}" href="${esc(pageUrl(m.href))}" data-ws-key="${esc(m.key)}"${active ? ' aria-current="page"' : ""}>
                <span class="af-ws-step">${esc(m.step)}</span>
                <span class="af-ws-link__copy">
                  <strong>${esc(m.label)}</strong>
                  <small>${esc(m.hint)}</small>
                </span>
              </a>`;
            })
            .join("")}
        </div>
      `;
    } else {
      nav.innerHTML = `
        <span class="af-ws-dir__eyebrow">${esc(ws.label)}</span>
        <div class="af-ws-dir__items">
          ${ws.modules
            .map((m) => {
              const active = m.key === current;
              return `<a class="af-ws-link${active ? " is-active" : ""}" href="${esc(pageUrl(m.href))}" data-ws-key="${esc(m.key)}"${active ? ' aria-current="page"' : ""}>
                ${ICONS[m.icon] || ""}
                <span class="af-ws-link__label">${esc(m.label)}</span>
                <span class="af-ws-link__hint">${esc(m.hint)}</span>
              </a>`;
            })
            .join("")}
        </div>
      `;
    }

    header.parentNode.insertBefore(nav, header);

    // ArrowLeft / ArrowRight / Home / End keyboard navigation inside workspace directory
    nav.addEventListener("keydown", (e) => {
      const links = Array.from(nav.querySelectorAll("a[href]")).filter((el) => el.offsetParent !== null);
      const idx = links.indexOf(document.activeElement);
      if (idx === -1 || links.length < 2) return;
      if (e.key === "ArrowRight") {
        e.preventDefault();
        links[(idx + 1) % links.length].focus();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        links[(idx - 1 + links.length) % links.length].focus();
      } else if (e.key === "Home") {
        e.preventDefault();
        links[0].focus();
      } else if (e.key === "End") {
        e.preventDefault();
        links[links.length - 1].focus();
      }
    });
  }

  /* -----------------------------------------------------------------------
   * Build Single-Row Primary Header Shell (56px)
   * --------------------------------------------------------------------- */
  function setupWorkspaceShell() {
    const header = document.querySelector("header.topbar");
    const main = document.querySelector("main.page");
    if (!header || !main) return;

    if (!document.querySelector(".skip-content")) {
      main.id = main.id || "workspace-content";
      main.tabIndex = -1;
      document.body.insertAdjacentHTML(
        "afterbegin",
        `<a class="skip-content" href="#${esc(main.id)}">Skip to content</a>`
      );
    }

    const existingSearchBtn = header.querySelector(".search-button");
    const existingNotifyBtn = header.querySelector(".notify");
    const existingAvatarEl = header.querySelector(".avatar");
    const initialAvatarText = existingAvatarEl?.textContent?.trim() || "AF";

    const bar = document.createElement("div");
    bar.className = "topbar__primary";

    const inner = document.createElement("div");
    inner.className = "topbar__inner topbar__primary-inner";

    // Left: Hamburger (mobile) + Brand
    const leftGroup = document.createElement("div");
    leftGroup.className = "topbar__left";

    const hamburger = document.createElement("button");
    hamburger.type = "button";
    hamburger.className = "icon-button af-hamburger";
    hamburger.setAttribute("aria-label", "Open workspace directory");
    hamburger.setAttribute("aria-expanded", "false");
    hamburger.setAttribute("aria-controls", "af-mobile-drawer");
    hamburger.innerHTML = ICONS.menu;

    const brand = document.createElement("a");
    brand.className = "brand";
    brand.href = pageUrl("/overview");
    brand.setAttribute("aria-label", "ApplyFlow AI — Go to Overview");
    brand.innerHTML = `<span class="brand__mark" aria-hidden="true"><span></span><span></span><span></span></span><span class="brand__wordmark">ApplyFlow <b>AI</b></span>`;
    leftGroup.append(hamburger, brand);

    // Center: Compact Single-Row Primary Navigation (6 destinations)
    const primaryNav = document.createElement("nav");
    primaryNav.className = "af-primary-nav";
    primaryNav.setAttribute("aria-label", "Primary navigation");
    primaryNav.innerHTML = WORKSPACES.map((ws) => {
      const isActive = ws.match.includes(current);
      return `<a class="af-primary-link${isActive ? " is-active" : ""}" href="${esc(pageUrl(ws.href))}" data-workspace-id="${esc(ws.id)}"${isActive ? ' aria-current="page"' : ""}>${ICONS[ws.icon] || ""}<span>${esc(ws.label)}</span></a>`;
    }).join("");

    // Left / Right / Home / End keyboard navigation across the 6 primary links
    primaryNav.addEventListener("keydown", (e) => {
      const links = Array.from(primaryNav.querySelectorAll(".af-primary-link"));
      const idx = links.indexOf(document.activeElement);
      if (idx === -1) return;
      if (e.key === "ArrowRight") {
        e.preventDefault();
        links[(idx + 1) % links.length].focus();
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        links[(idx - 1 + links.length) % links.length].focus();
      } else if (e.key === "Home") {
        e.preventDefault();
        links[0].focus();
      } else if (e.key === "End") {
        e.preventDefault();
        links[links.length - 1].focus();
      }
    });

    // Right: Search + Quick Add + Notifications + Account Menu
    const rightGroup = document.createElement("div");
    rightGroup.className = "global-actions topbar__right";

    let searchBtn = existingSearchBtn;
    if (!searchBtn) {
      searchBtn = document.createElement("button");
      searchBtn.type = "button";
      searchBtn.className = "icon-button search-button";
      searchBtn.setAttribute("aria-label", "Search workspace");
      searchBtn.addEventListener("click", (e) => {
        e.preventDefault();
        window.ApplyFlow?.openGlobalSearch?.();
      });
    }
    searchBtn.removeAttribute("data-demo-action");
    searchBtn.removeAttribute("data-demo-detail");
    searchBtn.classList.add("af-search-bar");
    searchBtn.setAttribute("aria-label", "Search workspace");
    const shortcutLabel = /Mac|iPhone|iPad/.test(navigator.platform || "") ? "⌘K" : "Ctrl K";
    searchBtn.innerHTML = `${ICONS.search}<span class="af-search-bar__label">Search</span><kbd>${shortcutLabel}</kbd>`;

    const quickAddWrap = document.createElement("div");
    quickAddWrap.className = "af-menu af-quick-add";
    quickAddWrap.innerHTML = `
      <button type="button" class="button button--primary af-quick-add__btn" id="af-quick-add-trigger" aria-label="Quick add">
        ${ICONS.plus}<span class="af-quick-add__label">Quick add</span>${ICONS.chevron}
      </button>
      <div class="af-menu-panel af-menu-panel--align-end" id="af-quick-add-menu" role="menu" aria-label="Quick add actions" hidden>
        <div class="af-menu-panel__heading">Quick actions</div>
        ${QUICK_ADD_ITEMS.map(
          (item) => `
          <a class="af-menu-item" role="menuitem" href="${esc(pageUrl(item.href))}">
            <span class="af-menu-item__icon">${ICONS[item.icon] || ""}</span>
            <span class="af-menu-item__copy">
              <strong>${esc(item.label)}</strong>
              <small>${esc(item.desc)}</small>
            </span>
          </a>`
        ).join("")}
      </div>
    `;

    let notifyBtn = existingNotifyBtn;
    if (!notifyBtn) {
      notifyBtn = document.createElement("button");
      notifyBtn.type = "button";
      notifyBtn.className = "icon-button notify";
      notifyBtn.setAttribute("aria-label", "Notifications");
      notifyBtn.innerHTML = `${ICONS.bell}<i hidden></i>`;
      notifyBtn.addEventListener("click", (e) => {
        e.preventDefault();
        window.ApplyFlow?.openNotifications?.();
      });
    } else {
      notifyBtn.removeAttribute("data-demo-action");
      notifyBtn.removeAttribute("data-demo-detail");
    }

    const isSettingsPage = current === "settings";
    const accountWrap = document.createElement("div");
    accountWrap.className = "af-menu af-account";
    accountWrap.innerHTML = `
      <button type="button" class="af-account__trigger${isSettingsPage ? " is-active" : ""}" id="af-account-trigger" aria-label="Account menu">
        <span class="avatar" aria-hidden="true">${esc(initialAvatarText)}</span>
        ${ICONS.chevron}
      </button>
      <div class="af-menu-panel af-menu-panel--align-end af-menu-panel--account" id="af-account-menu" role="menu" aria-label="Account menu" hidden>
        <div class="af-account__header">
          <strong id="af-account-name">Account</strong>
          <small id="af-account-email">Manage settings &amp; session</small>
        </div>
        <div class="af-menu-divider" role="separator"></div>
        <a class="af-menu-item${isSettingsPage ? " is-active" : ""}" role="menuitem" href="${esc(pageUrl("/settings"))}" data-nav-key="settings"${isSettingsPage ? ' aria-current="page"' : ""}>
          <span class="af-menu-item__icon">${ICONS.settings}</span>
          <span class="af-menu-item__copy">
            <strong>Settings</strong>
            <small>Account, security &amp; AI engine</small>
          </span>
          ${isSettingsPage ? `<span class="af-menu-item__check" aria-hidden="true">${ICONS.check}</span>` : ""}
        </a>
        <div class="af-menu-divider" role="separator"></div>
        <button type="button" class="af-menu-item af-menu-item--danger" role="menuitem" id="af-account-logout-btn">
          <span class="af-menu-item__icon">${ICONS.logout}</span>
          <span class="af-menu-item__copy">
            <strong>Sign out</strong>
            <small>End your current session</small>
          </span>
        </button>
      </div>
    `;

    rightGroup.append(searchBtn, quickAddWrap, notifyBtn, accountWrap);
    inner.append(leftGroup, primaryNav, rightGroup);
    bar.appendChild(inner);

    header.classList.add("af-header");
    header.replaceChildren(bar);

    registerMenu(
      quickAddWrap,
      quickAddWrap.querySelector("#af-quick-add-trigger"),
      quickAddWrap.querySelector("#af-quick-add-menu")
    );
    registerMenu(
      accountWrap,
      accountWrap.querySelector("#af-account-trigger"),
      accountWrap.querySelector("#af-account-menu")
    );

    accountWrap.querySelector("#af-account-logout-btn")?.addEventListener("click", async () => {
      closeAllMenus();
      if (window.ApplyFlow?.auth?.logout) await window.ApplyFlow.auth.logout();
      else window.location.href = pageUrl("/login");
    });

    if (window.ApplyFlow?.state?.subscribe) {
      window.ApplyFlow.state.subscribe((st) => renderAccountUser(st?.user));
      const existingUser = window.ApplyFlow.state.getState?.()?.user;
      if (existingUser) renderAccountUser(existingUser);
    }

    // Keep --af-header-offset synced accurately to real rendered single-row header height
    function syncHeaderOffset() {
      const h = Math.ceil(header.getBoundingClientRect().height || 56);
      document.documentElement.style.setProperty("--af-header-offset", `${h + 16}px`);
    }
    if (typeof ResizeObserver === "function") {
      new ResizeObserver(() => requestAnimationFrame(syncHeaderOffset)).observe(header);
    }
    window.addEventListener("resize", () => {
      if (activeMenu) clampMenuToViewport(activeMenu.panel);
      syncHeaderOffset();
    });
    requestAnimationFrame(syncHeaderOffset);

    setupMobileNav(hamburger);
    injectWorkspaceDirectory(main);

    document.body.classList.add("af-app-shell");
  }

  function setupMobileNav(hamburger) {
    let bottomNav = document.querySelector("nav.mobile-nav");
    if (!bottomNav) {
      bottomNav = document.createElement("nav");
      bottomNav.className = "mobile-nav";
      bottomNav.setAttribute("aria-label", "Mobile navigation");
      document.body.appendChild(bottomNav);
    } else if (bottomNav.closest("header.topbar")) {
      document.body.appendChild(bottomNav);
    }

    const bottomSlots = [
      { key: "overview", match: ["overview", "action-center"], label: "Overview", href: "/overview", icon: "overview" },
      { key: "workspace", match: ["workspace", "intelligence"], label: "Jobs", href: "/job-workspace", icon: "workspace" },
      { key: "applications", match: ["applications", "review"], label: "Apps", href: "/applications", icon: "applications" },
      { key: "interview", match: ["interview", "readiness"], label: "Prep", href: "/interview-prep", icon: "interview" },
    ];
    const moreKeys = new Set(["career", "documents", "analytics", "settings"]);

    bottomNav.innerHTML =
      bottomSlots
        .map((slot) => {
          const isMatch = slot.match.includes(current);
          return `<a href="${esc(pageUrl(slot.href))}" class="${isMatch ? "is-active" : ""}" data-nav-key="${esc(slot.key)}"${current === slot.key ? ' aria-current="page"' : ""}>${ICONS[slot.icon]}<span>${esc(slot.label)}</span></a>`;
        })
        .join("") +
      `<button type="button" class="mobile-nav__more${moreKeys.has(current) ? " is-active" : ""}" data-nav-more="true" aria-expanded="false" aria-controls="af-mobile-drawer">${ICONS.more}<span>All</span></button>`;

    let backdrop = document.getElementById("af-mobile-drawer-backdrop");
    if (!backdrop) {
      backdrop = document.createElement("div");
      backdrop.id = "af-mobile-drawer-backdrop";
      backdrop.className = "af-drawer-backdrop";
      backdrop.hidden = true;
      backdrop.innerHTML = `
        <div id="af-mobile-drawer" class="af-drawer" role="dialog" aria-modal="true" aria-label="Workspace directory">
          <div class="af-drawer__head">
            <a class="brand" href="${esc(pageUrl("/overview"))}">
              <span class="brand__mark" aria-hidden="true"><span></span><span></span><span></span></span>
              <span class="brand__wordmark">ApplyFlow <b>AI</b></span>
            </a>
            <button type="button" class="icon-button af-drawer__close" data-drawer-close aria-label="Close workspace directory">${ICONS.close}</button>
          </div>
          <div class="af-drawer__body">
            ${DRAWER_GROUPS.map(
              (group) => `
              <section class="af-drawer__group${group.id === "account" ? " af-drawer__group--account" : ""}">
                <div class="af-drawer__heading">${esc(group.label)}</div>
                ${group.modules
                  .map((item) => {
                    const isActive = item.key === current;
                    return `<a class="af-drawer__link${isActive ? " is-active" : ""}" href="${esc(pageUrl(item.href))}" data-nav-key="${esc(item.key)}"${isActive ? ' aria-current="page"' : ""}>${ICONS[item.icon] || ""}<span>${esc(item.label)}</span>${isActive ? `<span class="af-drawer__check" aria-hidden="true">${ICONS.check}</span>` : ""}</a>`;
                  })
                  .join("")}
              </section>`
            ).join("")}
            <section class="af-drawer__group af-drawer__group--account">
              <button type="button" class="af-drawer__link af-drawer__link--danger" id="af-drawer-logout-btn">${ICONS.logout}<span>Sign out</span></button>
            </section>
          </div>
        </div>
      `;
      document.body.appendChild(backdrop);
    }

    const moreBtn = bottomNav.querySelector("[data-nav-more]");
    const closeBtn = backdrop.querySelector("[data-drawer-close]");
    let drawerOpener = null;

    const openDrawer = (opener) => {
      closeAllMenus();
      drawerOpener = opener || hamburger;
      backdrop.hidden = false;
      document.body.classList.add("af-drawer-open");
      hamburger?.setAttribute("aria-expanded", "true");
      moreBtn?.setAttribute("aria-expanded", "true");
      closeBtn?.focus({ preventScroll: true });
    };

    const closeDrawer = () => {
      if (backdrop.hidden) return;
      backdrop.hidden = true;
      document.body.classList.remove("af-drawer-open");
      hamburger?.setAttribute("aria-expanded", "false");
      moreBtn?.setAttribute("aria-expanded", "false");
      drawerOpener?.focus?.({ preventScroll: true });
    };

    hamburger?.addEventListener("click", () => {
      if (backdrop.hidden) openDrawer(hamburger);
      else closeDrawer();
    });
    moreBtn?.addEventListener("click", () => {
      if (backdrop.hidden) openDrawer(moreBtn);
      else closeDrawer();
    });
    closeBtn?.addEventListener("click", closeDrawer);
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) closeDrawer();
    });
    backdrop.querySelector("#af-drawer-logout-btn")?.addEventListener("click", async () => {
      closeDrawer();
      if (window.ApplyFlow?.auth?.logout) await window.ApplyFlow.auth.logout();
      else window.location.href = pageUrl("/login");
    });

    document.addEventListener("keydown", (e) => {
      if (backdrop.hidden) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closeDrawer();
        return;
      }
      if (e.key === "Tab") {
        const focusables = Array.from(
          backdrop.querySelectorAll("a[href], button:not([disabled])")
        ).filter((el) => el.offsetParent !== null);
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    });

    window.addEventListener("resize", () => {
      if (window.innerWidth > 768 && !backdrop.hidden) closeDrawer();
    });
  }

  if (!AUTH_ONLY_PAGES.has(current)) {
    setupWorkspaceShell();
  }
})();
