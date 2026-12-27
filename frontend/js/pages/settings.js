/**
 * ApplyFlow AI — Account Settings, Password Change, Preferences, Data Export & Deletion
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    let user = await auth.requireAuth();
    if (!user) return;

    const navBtns = Array.from(document.querySelectorAll("#settings-nav button[data-settings-tab]"));
    const panels = Array.from(document.querySelectorAll("[data-settings-panel]"));
    const alertEl = document.getElementById("settings-alert");

    const avatarEl = document.getElementById("set-avatar");
    const displayNameEl = document.getElementById("set-display-name");
    const memberSinceEl = document.getElementById("set-member-since");
    const fullNameInput = document.getElementById("set-full-name");
    const emailInput = document.getElementById("set-email");
    const tzSelect = document.getElementById("set-timezone");
    const langSelect = document.getElementById("set-language");
    const discardBtn = document.getElementById("set-discard-btn");
    const saveAccountBtn = document.getElementById("set-save-account-btn");

    const passForm = document.getElementById("set-password-form");
    const curPassInput = document.getElementById("set-cur-pass");
    const newPassInput = document.getElementById("set-new-pass");
    const confPassInput = document.getElementById("set-conf-pass");
    const savePassBtn = document.getElementById("set-save-pass-btn");

    const prefEmail = document.getElementById("pref-email-updates");
    const prefAction = document.getElementById("pref-action-required");
    const prefWeekly = document.getElementById("pref-weekly-summary");
    const savePrefsBtn = document.getElementById("set-save-prefs-btn");

    const exportDataBtn = document.getElementById("set-export-data-btn");
    const deleteAccountBtn = document.getElementById("set-delete-account-btn");
    const refreshAiBtn = document.getElementById("set-refresh-ai-btn");
    const aiStatusBody = document.getElementById("set-ai-status-body");
    const logoutBtn = document.getElementById("settings-logout-btn");
    const secLogoutBtn = document.getElementById("set-sec-logout-btn");

    async function loadAiEngineStatus(verify = false) {
      if (!aiStatusBody) return;
      if (refreshAiBtn) utils.setButtonLoading(refreshAiBtn, true, "Checking…");
      try {
        const st = await api.get(verify ? "/jobs/ai/status?check_embedding=true" : "/jobs/ai/status");
        const isReady = Boolean(st.available && st.configured);
        const badgeCls = isReady ? "badge--success" : st.configured ? "badge--warning" : "badge--info";
        const badgeText = isReady ? (st.ready ? "Warmed up" : "Installed") : st.status ? String(st.status).replace(/_/g, " ") : "Unavailable";
        const warmupTxt = st.warmup_state
          ? `${st.warmup_state}${st.warmup_elapsed_ms !== null && st.warmup_elapsed_ms !== undefined ? ` (${Number(st.warmup_elapsed_ms)} ms)` : ""}`
          : "Not reported";
        aiStatusBody.innerHTML = `
          <div class="af-item-row">
            <div>
              <strong>Provider &amp; model</strong>
              <p class="text text--small">${utils.escapeHtml(st.provider || "none")} · ${utils.escapeHtml(st.model || "not configured")}</p>
            </div>
            <span class="badge ${badgeCls}"><span class="badge__dot"></span>${utils.escapeHtml(badgeText)}</span>
          </div>
          <div class="af-item-row">
            <div>
              <strong>Warm-up / availability</strong>
              <p class="text text--small">${utils.escapeHtml(warmupTxt)}${st.reason ? ` — ${utils.escapeHtml(st.reason)}` : ""}</p>
            </div>
          </div>
          <div class="af-item-row">
            <div>
              <strong>Local embeddings</strong>
              <p class="text text--small">nomic-embed-text &middot; ${utils.escapeHtml(st.embedding_status || (st.embedding_available ? "Installed" : "Unavailable"))}${st.embedding_dimensions ? " (" + Number(st.embedding_dimensions) + " dimensions)" : ""}</p>
            </div>
          </div>
          <div class="af-item-row">
            <div>
              <strong>Scoring authority</strong>
              <p class="text text--small">Deterministic <code>compat-v3.1</code> compatibility engine. Local AI never assigns the score.</p>
            </div>
          </div>
        `;
      } catch (err) {
        aiStatusBody.innerHTML = `<div class="af-inline-alert" data-type="error">${utils.escapeHtml(err.message || "Could not load AI engine status.")}</div>`;
      } finally {
        if (refreshAiBtn) utils.setButtonLoading(refreshAiBtn, false);
      }
    }

    refreshAiBtn?.addEventListener("click", () => loadAiEngineStatus(true));

    function showSection(key) {
      utils.showBannerMessage(alertEl, "");
      navBtns.forEach((b) => b.classList.toggle("is-active", b.dataset.settingsTab === key));
      panels.forEach((p) => {
        p.hidden = p.dataset.settingsPanel !== key;
      });
      if (key === "ai") {
        loadAiEngineStatus();
      }
    }

    navBtns.forEach((btn) => {
      btn.addEventListener("click", () => showSection(btn.dataset.settingsTab));
    });

    function populateUserFields() {
      if (avatarEl) avatarEl.textContent = utils.initials(user.full_name || user.email, "AF");
      if (displayNameEl) displayNameEl.textContent = user.full_name || user.email;
      if (memberSinceEl) {
        memberSinceEl.textContent = user.created_at ? `Member since ${utils.formatDate(user.created_at)}` : "Active member";
      }
      if (fullNameInput) fullNameInput.value = user.full_name || "";
      if (emailInput) emailInput.value = user.email || "";
      if (tzSelect) tzSelect.value = user.timezone || "Central";
      if (langSelect) langSelect.value = user.preferred_language || "English";

      const prefs = user.notification_preferences || {};
      if (prefEmail) prefEmail.checked = prefs.email_updates !== false;
      if (prefAction) prefAction.checked = prefs.action_required !== false;
      if (prefWeekly) prefWeekly.checked = Boolean(prefs.weekly_summary);
    }

    discardBtn?.addEventListener("click", () => {
      populateUserFields();
      utils.showBannerMessage(alertEl, "Reverted unsaved changes.", "info");
    });

    saveAccountBtn?.addEventListener("click", async () => {
      utils.showBannerMessage(alertEl, "");
      const full_name = fullNameInput?.value.trim() || "";
      const email = emailInput?.value.trim() || "";
      if (full_name.length < 2) {
        utils.showBannerMessage(alertEl, "Full name must be at least 2 characters.", "error");
        return;
      }
      if (!utils.isValidEmail(email)) {
        utils.showBannerMessage(alertEl, "Please enter a valid email address.", "error");
        return;
      }

      utils.setButtonLoading(saveAccountBtn, true, "Saving...");
      try {
        user = await api.patch("/auth/me/", {
          full_name,
          email,
          timezone: tzSelect?.value || "Central",
          preferred_language: langSelect?.value || "English",
        });
        window.ApplyFlow.state.setState({ user });
        window.ApplyFlow.state.hydrateTopbar(user);
        populateUserFields();
        utils.showBannerMessage(alertEl, "Account information updated.", "success");
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Could not update account.", "error");
      } finally {
        utils.setButtonLoading(saveAccountBtn, false);
      }
    });

    passForm?.addEventListener("submit", async (e) => {
      e.preventDefault();
      utils.showBannerMessage(alertEl, "");
      const current_password = curPassInput?.value || "";
      const new_password = newPassInput?.value || "";
      const confirm = confPassInput?.value || "";

      if (!current_password) {
        utils.showBannerMessage(alertEl, "Enter your current password.", "error");
        return;
      }
      if (new_password.length < 8) {
        utils.showBannerMessage(alertEl, "New password must be at least 8 characters.", "error");
        return;
      }
      if (new_password !== confirm) {
        utils.showBannerMessage(alertEl, "New passwords do not match.", "error");
        return;
      }

      utils.setButtonLoading(savePassBtn, true, "Updating...");
      try {
        await api.post("/auth/change-password", { current_password, new_password });
        passForm.reset();
        utils.showBannerMessage(alertEl, "Password updated successfully.", "success");
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Could not update password.", "error");
      } finally {
        utils.setButtonLoading(savePassBtn, false);
      }
    });

    savePrefsBtn?.addEventListener("click", async () => {
      utils.showBannerMessage(alertEl, "");
      utils.setButtonLoading(savePrefsBtn, true, "Saving...");
      try {
        user = await api.patch("/auth/me/", {
          notification_preferences: {
            email_updates: Boolean(prefEmail?.checked),
            action_required: Boolean(prefAction?.checked),
            weekly_summary: Boolean(prefWeekly?.checked),
          },
        });
        window.ApplyFlow.state.setState({ user });
        utils.showBannerMessage(alertEl, "Notification preferences saved.", "success");
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Failed to save preferences.", "error");
      } finally {
        utils.setButtonLoading(savePrefsBtn, false);
      }
    });

    exportDataBtn?.addEventListener("click", async () => {
      utils.setButtonLoading(exportDataBtn, true, "Exporting...");
      try {
        const [me, profile, documents, jobs, applications] = await Promise.all([
          api.get("/auth/me/"),
          api.get("/profile/"),
          api.get("/documents/"),
          api.get("/jobs/"),
          api.get("/applications/"),
        ]);
        const bundle = {
          exported_at: new Date().toISOString(),
          user: me,
          profile,
          documents,
          jobs,
          applications,
        };
        const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" });
        const url = URL.createObjectURL(blob);
        const a = document.createElement("a");
        a.href = url;
        a.download = "applyflow-export.json";
        document.body.appendChild(a);
        a.click();
        a.remove();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
      } catch (err) {
        utils.showBannerMessage(alertEl, err.message || "Failed to export data.", "error");
      } finally {
        utils.setButtonLoading(exportDataBtn, false);
      }
    });

    deleteAccountBtn?.addEventListener("click", () => {
      utils.openModal({
        title: "Delete account permanently",
        subtitle: "This action cannot be undone.",
        confirmText: "Delete my account",
        danger: true,
        bodyHtml: `
          <div class="af-form-stack">
            <div class="af-inline-alert" data-type="error">All profile entries, uploaded documents, saved jobs, and application records will be permanently deleted.</div>
            <label>Enter your current password<input id="del-acc-pass" type="password" autocomplete="current-password" /></label>
            <label>Type <strong>DELETE</strong> to confirm<input id="del-acc-confirm" type="text" placeholder="DELETE" /></label>
          </div>
        `,
        onConfirm: async (backdrop) => {
          const password = backdrop.querySelector("#del-acc-pass").value;
          const confirmation = backdrop.querySelector("#del-acc-confirm").value.trim();
          if (!password) throw new Error("Password is required.");
          if (confirmation.toUpperCase() !== "DELETE") throw new Error("Type DELETE to confirm.");
          await api.request("/auth/me", { method: "DELETE", body: { password, confirmation } });
          api.clearToken();
          window.location.href = utils.pageUrl("/login");
          return false;
        },
      });
    });

    logoutBtn?.addEventListener("click", () => auth.logout());
    secLogoutBtn?.addEventListener("click", () => auth.logout());

    populateUserFields();
    showSection("account");
  });
})();
