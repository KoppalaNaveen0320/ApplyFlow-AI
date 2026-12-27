/**
 * ApplyFlow AI — Shared Validation, Formatting & UI Utilities
 */
(function () {
  function isPagesRoute() {
    return window.location.pathname.includes("/pages/");
  }

  const CLEAN_ROUTE_MAP = {
    "index.html": "/",
    "login.html": "/login",
    "login": "/login",
    "register.html": "/register",
    "registration.html": "/register",
    "register": "/register",
    "onboarding.html": "/onboarding",
    "onboarding": "/onboarding",
    "overview.html": "/overview",
    "overview": "/overview",
    "action-center.html": "/action-center",
    "action-center": "/action-center",
    "career-profile.html": "/career",
    "career.html": "/career",
    "career": "/career",
    "document-studio.html": "/documents",
    "documents.html": "/documents",
    "documents": "/documents",
    "job-workspace.html": "/job-workspace",
    "job-workspace": "/job-workspace",
    "ai-job-intelligence.html": "/ai-job-intelligence",
    "ai-job-intelligence": "/ai-job-intelligence",
    "application-review.html": "/application-review",
    "application-review": "/application-review",
    "applications.html": "/applications",
    "applications": "/applications",
    "analytics.html": "/analytics",
    "analytics": "/analytics",
    "interview-prep.html": "/interview-prep",
    "interview-prep": "/interview-prep",
    "interview-readiness.html": "/interview-readiness",
    "interview-readiness": "/interview-readiness",
    "settings.html": "/settings",
    "settings": "/settings",
  };

  function pageUrl(filename) {
    const raw = String(filename || "").trim();
    const qIdx = raw.indexOf("?");
    const hIdx = raw.indexOf("#");
    let splitIdx = -1;
    if (qIdx >= 0 && hIdx >= 0) splitIdx = Math.min(qIdx, hIdx);
    else if (qIdx >= 0) splitIdx = qIdx;
    else if (hIdx >= 0) splitIdx = hIdx;

    const basePart = splitIdx >= 0 ? raw.slice(0, splitIdx) : raw;
    const suffix = splitIdx >= 0 ? raw.slice(splitIdx) : "";
    const key = basePart.replace(/^(?:\.?\/*|\/?pages\/)/, "").replace(/\/+$/, "");
    const cleanRoute = CLEAN_ROUTE_MAP[key] || (basePart.startsWith("/") ? basePart : `/${key}`);
    return `${cleanRoute}${suffix}`;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function initials(name, fallback = "AF") {
    const parts = String(name || "")
      .trim()
      .split(/\s+/)
      .filter(Boolean);
    if (!parts.length) return fallback;
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  function formatDate(isoStr) {
    if (!isoStr) return "—";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
  }

  function formatDateTime(isoStr) {
    if (!isoStr) return "—";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    });
  }

  function formatRelativeTime(isoStr) {
    if (!isoStr) return "—";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return String(isoStr);
    const diffSec = Math.floor((Date.now() - d.getTime()) / 1000);
    if (diffSec < 60) return "Just now";
    const diffMin = Math.floor(diffSec / 60);
    if (diffMin < 60) return `${diffMin} min ago`;
    const diffHr = Math.floor(diffMin / 60);
    if (diffHr < 24) return `${diffHr}h ago`;
    const diffDay = Math.floor(diffHr / 24);
    if (diffDay === 1) return "Yesterday";
    if (diffDay < 7) return `${diffDay} days ago`;
    return formatDate(isoStr);
  }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (!Number.isFinite(n) || n <= 0) return "0 B";
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  }

  function isValidEmail(email) {
    return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(String(email || "").trim());
  }

  function isValidHttpUrl(url) {
    try {
      const u = new URL(String(url || "").trim());
      return u.protocol === "http:" || u.protocol === "https:";
    } catch {
      return false;
    }
  }

  function safeHttpHref(url) {
    const raw = String(url || "").trim();
    return isValidHttpUrl(raw) ? escapeHtml(raw) : "";
  }

  function setButtonLoading(btn, loading, loadingLabel) {
    if (!btn) return;
    if (loading) {
      if (!btn.dataset.originalHtml) {
        btn.dataset.originalHtml = btn.innerHTML;
      }
      btn.disabled = true;
      btn.setAttribute("aria-busy", "true");
      if (loadingLabel) btn.textContent = loadingLabel;
    } else {
      btn.disabled = false;
      btn.removeAttribute("aria-busy");
      if (btn.dataset.originalHtml) {
        btn.innerHTML = btn.dataset.originalHtml;
      }
    }
  }

  function showBannerMessage(targetEl, message, type = "error") {
    if (!targetEl) return;
    let box = targetEl.querySelector(".af-inline-alert");
    if (!message) {
      if (box) box.remove();
      return;
    }
    if (!box) {
      box = document.createElement("div");
      box.className = "af-inline-alert";
      box.setAttribute("role", "alert");
      targetEl.prepend(box);
    }
    box.dataset.type = type;
    box.textContent = message;
  }

  function statusBadge(status) {
    const s = String(status || "draft").toLowerCase();
    const map = {
      draft: { cls: "badge--neutral", label: "Draft" },
      queued: { cls: "badge--info", label: "Queued" },
      processing: { cls: "badge--info", label: "Processing" },
      requires_action: { cls: "badge--warning", label: "Requires action" },
      submitted: { cls: "badge--success", label: "Submitted" },
      interview: { cls: "badge--success", label: "Interview" },
      failed: { cls: "badge--danger", label: "Failed" },
      rejected: { cls: "badge--danger", label: "Rejected" },
    };
    const info = map[s] || { cls: "badge--neutral", label: s.replace(/_/g, " ") };
    return `<span class="badge ${info.cls}"><span class="badge__dot"></span>${escapeHtml(info.label)}</span>`;
  }

  function openModal({ title, subtitle = "", bodyHtml = "", confirmText = "Save", cancelText = "Cancel", hideConfirm = false, danger = false, onRender, onConfirm, onClose }) {
    const existing = document.querySelector(".af-modal-backdrop");
    existing?.querySelector(".af-modal__close")?.click();
    const opener = document.activeElement;

    const backdrop = document.createElement("div");
    backdrop.className = "af-modal-backdrop";
    backdrop.innerHTML = `
      <div class="af-modal card" role="dialog" aria-modal="true" aria-labelledby="af-modal-title">
        <div class="af-modal__head">
          <div>
            <h2 class="title title--2" id="af-modal-title">${escapeHtml(title)}</h2>
            ${subtitle ? `<p class="text text--small">${escapeHtml(subtitle)}</p>` : ""}
          </div>
          <button type="button" class="icon-button af-modal__close" aria-label="Close modal">✕</button>
        </div>
        <div class="af-modal__body">${bodyHtml}</div>
        <div class="af-modal__foot">
          <button type="button" class="button button--secondary af-modal__cancel">${escapeHtml(cancelText)}</button>
          ${hideConfirm ? "" : `<button type="button" class="button ${danger ? "button--danger" : "button--primary"} af-modal__confirm">${escapeHtml(confirmText)}</button>`}
        </div>
      </div>
    `;
    document.body.appendChild(backdrop);

    const close = () => {
      if (!backdrop.isConnected) return;
      backdrop.remove();
      onClose?.();
      if (opener?.isConnected) opener.focus({ preventScroll: true });
    };
    backdrop.querySelector(".af-modal__close").addEventListener("click", close);
    backdrop.querySelector(".af-modal__cancel").addEventListener("click", close);
    backdrop.addEventListener("click", (e) => {
      if (e.target === backdrop) close();
    });

    backdrop.addEventListener("keydown", (event) => {
      if (event.defaultPrevented) return;
      if (event.key === "Escape") {
        event.preventDefault();
        close();
      }
      if (event.key !== "Tab") return;
      const controls = [...backdrop.querySelectorAll("button, input, select, textarea, a[href], [tabindex]")]
        .filter(el => el.tabIndex >= 0 && !el.disabled && el.getClientRects().length);
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (!controls.includes(document.activeElement) || document.activeElement === (event.shiftKey ? first : last)) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
    });
    backdrop.querySelector(".af-modal__close").focus({ preventScroll: true });

    if (typeof onRender === "function") {
      onRender(backdrop, close);
    }

    const confirmBtn = backdrop.querySelector(".af-modal__confirm");
    if (confirmBtn && typeof onConfirm === "function") {
      confirmBtn.addEventListener("click", async () => {
        setButtonLoading(confirmBtn, true, "Working...");
        try {
          const shouldClose = await onConfirm(backdrop, close);
          if (shouldClose !== false) close();
        } catch (err) {
          showBannerMessage(backdrop.querySelector(".af-modal__body"), err.message || "Operation failed", "error");
        } finally {
          if (document.body.contains(confirmBtn)) {
            setButtonLoading(confirmBtn, false);
          }
        }
      });
    }

    return { backdrop, close };
  }

  function toDatetimeLocalValue(isoStr) {
    if (!isoStr) return "";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return "";
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  }

  function fromDatetimeLocalValue(val) {
    const clean = String(val || "").trim();
    if (!clean) return null;
    const d = new Date(clean);
    if (Number.isNaN(d.getTime())) return null;
    return d.toISOString();
  }

  function planningBadge(isoStr, prefix = "") {
    if (!isoStr) return "";
    const d = new Date(isoStr);
    if (Number.isNaN(d.getTime())) return "";
    const diffMs = d.getTime() - Date.now();
    const diffDays = diffMs / (1000 * 60 * 60 * 24);
    const label = formatDateTime(isoStr);
    const lead = prefix ? `${prefix}: ` : "";
    if (diffMs < 0) {
      return `<span class="badge badge--danger"><span class="badge__dot"></span>${escapeHtml(lead)}Overdue (${escapeHtml(label)})</span>`;
    }
    if (diffDays <= 7) {
      return `<span class="badge badge--warning"><span class="badge__dot"></span>${escapeHtml(lead)}Soon (${escapeHtml(label)})</span>`;
    }
    return `<span class="badge badge--neutral"><span class="badge__dot"></span>${escapeHtml(lead)}${escapeHtml(label)}</span>`;
  }

  function renderPaginationBar(container, { total = 0, limit = 25, offset = 0, onPageChange, label = "items" } = {}) {
    if (!container) return;
    const safeLimit = Math.max(1, Number(limit) || 25);
    const safeTotal = Math.max(0, Number(total) || 0);
    const totalPages = Math.max(1, Math.ceil(safeTotal / safeLimit));
    const currentPage = Math.min(totalPages, Math.floor(Math.max(0, Number(offset) || 0) / safeLimit) + 1);

    if (safeTotal === 0) {
      container.innerHTML = "";
      container.hidden = true;
      return;
    }
    container.hidden = false;
    const startIdx = (currentPage - 1) * safeLimit + 1;
    const endIdx = Math.min(safeTotal, currentPage * safeLimit);
    container.innerHTML = `
      <nav class="af-pagination" aria-label="Pagination for ${escapeHtml(label)}">
        <span class="af-pagination__info">Showing ${startIdx}–${endIdx} of ${safeTotal} ${escapeHtml(label)} (Page ${currentPage} of ${totalPages})</span>
        <div class="af-pagination__controls">
          <button type="button" class="button button--secondary" data-page-dir="prev" ${currentPage <= 1 ? "disabled" : ""}>Previous</button>
          <button type="button" class="button button--secondary" data-page-dir="next" ${currentPage >= totalPages ? "disabled" : ""}>Next</button>
        </div>
      </nav>
    `;
    container.querySelector("[data-page-dir='prev']")?.addEventListener("click", () => {
      if (currentPage > 1 && typeof onPageChange === "function") {
        onPageChange((currentPage - 2) * safeLimit);
      }
    });
    container.querySelector("[data-page-dir='next']")?.addEventListener("click", () => {
      if (currentPage < totalPages && typeof onPageChange === "function") {
        onPageChange(currentPage * safeLimit);
      }
    });
  }

  window.ApplyFlow = window.ApplyFlow || {};
  window.ApplyFlow.utils = {
    isPagesRoute,
    pageUrl,
    escapeHtml,
    initials,
    formatDate,
    formatDateTime,
    formatRelativeTime,
    formatBytes,
    isValidEmail,
    isValidHttpUrl,
    safeHttpHref,
    setButtonLoading,
    showBannerMessage,
    statusBadge,
    openModal,
    toDatetimeLocalValue,
    fromDatetimeLocalValue,
    planningBadge,
    renderPaginationBar,
  };
})();
