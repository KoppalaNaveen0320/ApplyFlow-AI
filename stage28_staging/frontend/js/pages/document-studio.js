/**
 * ApplyFlow AI — Document Studio (Multipart Upload, Preview, Download, Rename, Default, Delete)
 */
(function () {
  const MAX_BYTES = 10 * 1024 * 1024;
  const ALLOWED_EXT = [".pdf", ".docx", ".doc", ".txt", ".png", ".jpg", ".jpeg"];

  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const PAGE_SIZE = 25;
    let activeCategory = "resume";
    let allDocs = [];
    let docSummary = { total: 0, total_size_bytes: 0, counts_by_category: { resume: 0, cover_letter: 0, certificate: 0, supporting: 0 }, has_default_resume: false, usage_counts: {} };
    let docsTotal = 0;
    let docsOffset = 0;
    let allApps = [];
    let uploading = false;

    const tabbar = document.getElementById("ds-tabbar");
    const gridEl = document.getElementById("ds-grid");
    const uploadBtn = document.getElementById("ds-upload-btn");
    const browseBtn = document.getElementById("ds-browse-btn");
    const dropzone = document.getElementById("ds-dropzone");
    const fileInput = document.getElementById("ds-file-input");
    const alertEl = document.getElementById("ds-alert");
    const healthRing = document.getElementById("ds-health-ring");
    const healthPct = document.getElementById("ds-health-pct");
    const healthTitle = document.getElementById("ds-health-title");
    const healthDesc = document.getElementById("ds-health-desc");
    const activityEl = document.getElementById("ds-activity");
    let pagEl = document.getElementById("ds-pagination");
    if (!pagEl && gridEl?.parentElement) {
      pagEl = document.createElement("div");
      pagEl.id = "ds-pagination";
      gridEl.insertAdjacentElement("afterend", pagEl);
    }

    let documentRequest = 0;
    async function loadDocuments(resetPage = false) {
      const request = ++documentRequest;
      if (resetPage) docsOffset = 0;
      try {
        const [paged, summary] = await Promise.all([
          api.getWithMeta(`/documents/?category=${encodeURIComponent(activeCategory)}&limit=${PAGE_SIZE}&offset=${docsOffset}`),
          api.get("/documents/summary"),
        ]);
        if (request !== documentRequest) return;
        allDocs = paged.data;
        docsTotal = paged.total;
        if (docsTotal > 0 && allDocs.length === 0 && docsOffset > 0) {
          docsOffset = Math.max(0, Math.floor((docsTotal - 1) / PAGE_SIZE) * PAGE_SIZE);
          return loadDocuments(false);
        }
        if (summary && typeof summary === "object") {
          docSummary = summary;
        }
        window.ApplyFlow.state.setState({ documents: allDocs });
        render();
      } catch (err) {
        if (request !== documentRequest) return;
        utils.showBannerMessage(alertEl, err.message || "Failed to load documents.", "error");
      }
    }

    function getDocUsageCount(docId) {
      const map = docSummary.usage_counts || {};
      return Number(map[String(docId)] || 0);
    }

    function openUsageModal(doc) {
      const { backdrop } = utils.openModal({
        title: `Applications using ${doc.original_name || doc.filename}`,
        cancelText: "Close",
        hideConfirm: true,
        bodyHtml: '<div role="status" tabindex="-1"></div><div data-usage></div><div data-pages></div>',
      });
      const status = backdrop.querySelector('[role="status"]');
      const list = backdrop.querySelector("[data-usage]");
      const pages = backdrop.querySelector("[data-pages]");
      const limit = 10;
      async function load(offset) {
        status.textContent = "Loading linked applications...";
        list.replaceChildren();
        pages.replaceChildren();
        try {
          const { data: used, total } = await api.getWithMeta(
            `/applications/?selected_resume_id=${doc.id}&limit=${limit}&offset=${offset}`
          );
          if (!backdrop.isConnected) return;
          if (!used.length && offset) return load(0);
          const bodyHtml = used.length
            ? `<div class="af-item-list">
                ${used
                  .map(
                    (a) => `
                      <a class="af-item-row" href="${utils.pageUrl(`/applications?app_id=${a.id}`)}">
                        <div>
                          <strong>${utils.escapeHtml(a.title || "Untitled role")}</strong>
                          <p class="text text--small">${utils.escapeHtml(a.company || "Company")} · Attempt #${Number(a.attempt_number || 1)} · ${utils.escapeHtml(utils.formatDateTime(a.submitted_at || a.updated_at || a.created_at))}</p>
                        </div>
                        ${utils.statusBadge(a.status)}
                      </a>`
                  )
                  .join("")}
              </div>`
            : `<div class="af-empty-state"><strong>Not used in any application yet</strong><p>Select this resume in Application Review to link it to an application.</p></div>`;
    
          status.textContent = total ? `${total} linked applications` : "";
          list.innerHTML = bodyHtml;
          utils.renderPaginationBar(pages, { total, limit, offset, onPageChange: load, label: "applications" });
          if (total) status.focus();
        } catch {
          status.textContent = "Could not load linked applications.";
          list.innerHTML = '<button class="button button--secondary" type="button">Retry</button>';
          list.firstChild.onclick = () => load(offset);
          list.firstChild.focus();
        }
      }
      load(0);
    }

    function updateTabCounts() {
      const counts = docSummary.counts_by_category || { resume: 0, cover_letter: 0, certificate: 0, supporting: 0 };
      if (!tabbar) return;
      tabbar.querySelectorAll("button[data-tab-target]").forEach((btn) => {
        const cat = btn.getAttribute("data-tab-target");
        const badge = btn.querySelector("span");
        if (badge && counts[cat] !== undefined) {
          badge.textContent = String(counts[cat]);
        }
      });
    }

    function renderSidebar() {
      const c = docSummary.counts_by_category || {};
      const resumeCount = Number(c.resume || 0);
      const hasDefault = Boolean(docSummary.has_default_resume);
      let score = 0;
      if (resumeCount > 0) score += 50;
      if (hasDefault) score += 30;
      if (Number(c.cover_letter || 0) > 0 || Number(c.certificate || 0) > 0) score += 20;

      if (healthRing) healthRing.style.setProperty("--ring", `${score}%`);
      if (healthPct) healthPct.textContent = String(score);
      if (healthTitle) {
        healthTitle.textContent =
          resumeCount === 0
            ? "No resumes yet"
            : hasDefault
              ? "Ready for matching"
              : "Set a default resume";
      }
      if (healthDesc) {
        const totalDocs = Number(docSummary.total || 0);
        const totalSize = Number(docSummary.total_size_bytes || 0);
        healthDesc.textContent = `${totalDocs} document(s) stored · ${utils.formatBytes(totalSize)} total.`;
      }

      if (activityEl) {
        if (!allDocs.length) {
          activityEl.innerHTML = `<p class="text text--small">Upload your first document to see activity here.</p>`;
        } else {
          activityEl.innerHTML = allDocs
            .slice(0, 4)
            .map(
              (d) => `
              <div class="history-item">
                <span><svg class="icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 2h8l4 4v16H6z" /></svg></span>
                <div>
                  <strong>${utils.escapeHtml(d.original_name || d.filename)}</strong>
                  <small>${utils.escapeHtml(d.category.replace("_", " "))} · ${utils.escapeHtml(utils.formatRelativeTime(d.uploaded_at))}</small>
                </div>
              </div>
            `
            )
            .join("");
        }
      }
    }

    async function handlePreview(doc) {
      try {
        const blob = await api.fetchBlob(`/documents/${doc.id}/preview`);
        const url = URL.createObjectURL(blob);
        const mime = (doc.file_type || "").toLowerCase();
        let previewBody = `<iframe title="Document preview" src="${url}" style="width:100%;height:65vh;border:1px solid var(--border);border-radius:8px;"></iframe>`;
        if (mime.startsWith("image/")) {
          previewBody = `<img src="${url}" alt="${utils.escapeHtml(doc.original_name || doc.filename)}" style="max-width:100%;max-height:65vh;border-radius:8px;display:block;margin:auto;" />`;
        }
        utils.openModal({
          title: doc.original_name || doc.filename,
          subtitle: `${doc.category.replace("_", " ")} · ${utils.formatBytes(doc.size_bytes)}`,
          bodyHtml: previewBody,
          onClose: () => URL.revokeObjectURL(url),
          cancelText: "Close",
          confirmText: "Download",
          onConfirm: async () => {
            await api.download(`/documents/${doc.id}/download`, doc.original_name || doc.filename);
          },
        });
      } catch (err) {
        window.ApplyFlow.notify("Preview unavailable", err.message || "Use Download to view this file.");
      }
    }

    function openRenameModal(doc) {
      utils.openModal({
        title: "Edit document details",
        bodyHtml: `
          <div class="af-form-stack">
            <label>Display name<input id="doc-rename-input" value="${utils.escapeHtml(doc.original_name || doc.filename)}" /></label>
            <label>Category
              <select id="doc-cat-select">
                <option value="resume" ${doc.category === "resume" ? "selected" : ""}>Resume</option>
                <option value="cover_letter" ${doc.category === "cover_letter" ? "selected" : ""}>Cover letter</option>
                <option value="certificate" ${doc.category === "certificate" ? "selected" : ""}>Certificate</option>
                <option value="supporting" ${doc.category === "supporting" ? "selected" : ""}>Supporting file</option>
              </select>
            </label>
          </div>
        `,
        onConfirm: async (backdrop) => {
          const original_name = backdrop.querySelector("#doc-rename-input").value.trim();
          const category = backdrop.querySelector("#doc-cat-select").value;
          if (!original_name) throw new Error("Document name cannot be empty.");
          await api.patch(`/documents/${doc.id}`, { original_name, category });
          await loadDocuments();
          window.ApplyFlow.notify("Document updated", `Saved changes for ${original_name}.`);
        },
      });
    }

    function openDeleteModal(doc) {
      const usedCount = getDocUsageCount(doc.id);
      const usageWarn = usedCount > 0
        ? `<div class="af-inline-alert" data-type="warning" style="margin-top:10px;">Used by <strong>${usedCount}</strong> application record(s). Deleting this file will leave those application records unlinked from this resume file.</div>`
        : "";
      utils.openModal({
        title: "Delete document",
        confirmText: "Delete",
        danger: true,
        bodyHtml: `<p class="text">Permanently delete <strong>${utils.escapeHtml(doc.original_name || doc.filename)}</strong>?</p>${usageWarn}`,
        onConfirm: async () => {
          await api.del(`/documents/${doc.id}`);
          await loadDocuments();
          window.ApplyFlow.notify("Deleted", "Document removed.");
        },
      });
    }

    function render() {
      updateTabCounts();
      renderSidebar();
      if (!gridEl) return;

      const filtered = allDocs;
      if (!filtered.length) {
        gridEl.innerHTML = `
          <div class="af-empty-state" style="grid-column: 1 / -1;">
            <strong>No ${utils.escapeHtml(activeCategory.replace("_", " "))}s uploaded yet</strong>
            <p>Drop a PDF, DOCX, TXT, or image file above to upload your first document in this category.</p>
            <button type="button" class="button button--secondary" id="ds-empty-upload">Upload now</button>
          </div>
        `;
        document.getElementById("ds-empty-upload")?.addEventListener("click", () => fileInput?.click());
        utils.renderPaginationBar(pagEl, { total: 0, limit: PAGE_SIZE, offset: 0, label: "documents" });
        return;
      }

      gridEl.innerHTML = filtered
        .map((doc) => {
          const name = doc.original_name || doc.filename;
          const badge = doc.is_default
            ? `<span class="badge badge--success"><span class="badge__dot"></span>Default</span>`
            : `<span class="badge badge--neutral"><span class="badge__dot"></span>${utils.escapeHtml(doc.category.replace("_", " "))}</span>`;
          const usageCount = doc.category === "resume" ? getDocUsageCount(doc.id) : 0;
          const usageHtml =
            doc.category === "resume"
              ? usageCount > 0
                ? `<p class="text text--small" style="margin-top:6px;"><button type="button" class="inline-link" style="border:0;background:transparent;padding:0;cursor:pointer;font-size:12px;" data-doc-action="usage" data-id="${doc.id}">Used in ${usageCount} application${usageCount === 1 ? "" : "s"}</button></p>`
                : `<p class="text text--small" style="margin-top:6px;opacity:0.75;" data-doc-usage-zero="${doc.id}">0 applications</p>`
              : "";
          return `
            <section class="card document-card ${doc.is_default ? "is-selected" : ""}" data-doc-id="${doc.id}">
              <div class="doc-preview">
                <div class="paper"><i></i><i></i><i></i><i></i></div>
                ${doc.is_default ? `<span class="default-ribbon">DEFAULT</span>` : ""}
              </div>
              <div class="document-card__body">
                ${badge}
                <h3 class="title title--3">${utils.escapeHtml(name)}</h3>
                <p class="text text--small">${utils.escapeHtml(utils.formatBytes(doc.size_bytes))} · ${utils.escapeHtml(utils.formatRelativeTime(doc.uploaded_at))}</p>
                ${usageHtml}
                <div class="doc-actions" style="flex-wrap:wrap;">
                  <button type="button" class="button button--secondary" data-doc-action="preview" data-id="${doc.id}">Preview</button>
                  <button type="button" class="button button--secondary" data-doc-action="download" data-id="${doc.id}">Download</button>
                  ${!doc.is_default && doc.category === "resume" ? `<button type="button" class="button button--ghost" data-doc-action="default" data-id="${doc.id}">Set default</button>` : ""}
                  <button type="button" class="button button--ghost" data-doc-action="rename" data-id="${doc.id}">Rename</button>
                  <button type="button" class="button button--ghost" style="color:var(--danger);" data-doc-action="delete" data-id="${doc.id}">Delete</button>
                </div>
              </div>
            </section>
          `;
        })
        .join("");

      gridEl.querySelectorAll("button[data-doc-action]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const id = Number(btn.dataset.id);
          const doc = allDocs.find((d) => d.id === id);
          if (!doc) return;
          const action = btn.dataset.docAction;
          if (action === "preview") return handlePreview(doc);
          if (action === "download") {
            try {
              await api.download(`/documents/${doc.id}/download`, doc.original_name || doc.filename);
            } catch (err) {
              window.ApplyFlow.notify("Download failed", err.message);
            }
          }
          if (action === "default") {
            try {
              await api.post(`/documents/${doc.id}/default`, {});
              await loadDocuments();
              window.ApplyFlow.notify("Default updated", `${doc.original_name || doc.filename} is now your default resume.`);
            } catch (err) {
              window.ApplyFlow.notify("Error", err.message);
            }
          }
          if (action === "rename") openRenameModal(doc);
          if (action === "delete") openDeleteModal(doc);
          if (action === "usage") openUsageModal(doc);
        });
      });
      utils.renderPaginationBar(pagEl, {
        total: docsTotal,
        limit: PAGE_SIZE,
        offset: docsOffset,
        label: "documents",
        onPageChange: (nextOffset) => {
          docsOffset = nextOffset;
          loadDocuments(false);
        },
      });
    }

    async function uploadFiles(fileList) {
      if (uploading || !fileList || !fileList.length) return;
      utils.showBannerMessage(alertEl, "");
      const files = Array.from(fileList);
      const category = activeCategory;
      let uploaded = 0;

      for (const file of files) {
        const dotIdx = file.name.lastIndexOf(".");
        const ext = dotIdx >= 0 ? file.name.slice(dotIdx).toLowerCase() : "";
        if (!ALLOWED_EXT.includes(ext)) {
          utils.showBannerMessage(alertEl, `Unsupported file type for "${file.name}". Allowed: PDF, DOCX, DOC, TXT, PNG, JPG.`, "error");
          return;
        }
        if (file.size === 0) {
          utils.showBannerMessage(alertEl, `"${file.name}" is empty.`, "error");
          return;
        }
        if (file.size > MAX_BYTES) {
          utils.showBannerMessage(alertEl, `"${file.name}" exceeds the 10 MB limit.`, "error");
          return;
        }
      }

      uploading = true;
      utils.setButtonLoading(uploadBtn, true, "Uploading...");
      utils.setButtonLoading(browseBtn, true, "Uploading...");
      try {
        let needsDefault = category === "resume" && !(await api.get("/documents/summary")).has_default_resume;
        for (const file of files) {
          const fd = new FormData();
          fd.append("file", file);
          fd.append("category", category);
          fd.append("is_default", String(needsDefault));
          // Stable ASCII key across retries, independent of filename length and character set.
          const bytes = await new Blob([category, "\0", file.name, "\0", file]).arrayBuffer();
          const digest = await crypto.subtle.digest("SHA-256", bytes);
          const idemKey = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, "0")).join("");
          const saved = await api.upload("/documents/upload", fd, { headers: { "Idempotency-Key": idemKey } });
          if (saved.is_default) needsDefault = false;
          uploaded++;
        }
        await loadDocuments(true);
        window.ApplyFlow.notify("Upload complete", `Saved ${files.length} document(s).`);
      } catch (err) {
        if (uploaded) await loadDocuments(true);
        utils.showBannerMessage(alertEl, `Saved ${uploaded} of ${files.length}. ${err.message || "Document upload failed."}`, "error");
      } finally {
        uploading = false;
        utils.setButtonLoading(uploadBtn, false);
        utils.setButtonLoading(browseBtn, false);
        if (fileInput) fileInput.value = "";
      }
    }

    if (tabbar && window.ApplyFlow.initTabs) {
      window.ApplyFlow.initTabs(tabbar, (key) => {
        activeCategory = key;
        loadDocuments(true);
      });
    }

    uploadBtn?.addEventListener("click", () => fileInput?.click());
    browseBtn?.addEventListener("click", () => fileInput?.click());
    fileInput?.addEventListener("change", () => uploadFiles(fileInput.files));

    if (dropzone) {
      dropzone.addEventListener("dragover", (e) => {
        e.preventDefault();
        dropzone.style.borderColor = "var(--brand)";
      });
      dropzone.addEventListener("dragleave", () => {
        dropzone.style.borderColor = "";
      });
      dropzone.addEventListener("drop", (e) => {
        e.preventDefault();
        dropzone.style.borderColor = "";
        if (e.dataTransfer?.files?.length) {
          uploadFiles(e.dataTransfer.files);
        }
      });
    }

    await loadDocuments();
  });
})();
