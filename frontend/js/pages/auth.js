/**
 * ApplyFlow AI — Login & Registration Forms, Password Visibility & Strength Meter
 */
(function () {
  // Password visibility & strength meter
  document.querySelectorAll(".password-input").forEach((wrap) => {
    const input = wrap.querySelector("input");
    const toggle = wrap.querySelector("button");
    if (!input || !toggle) return;

    toggle.addEventListener("click", (event) => {
      event.preventDefault();
      const hidden = input.type === "password";
      input.type = hidden ? "text" : "password";
      toggle.textContent = hidden ? "Hide" : "Show";
      toggle.setAttribute("aria-label", hidden ? "Hide password" : "Show password");
    });

    if (input.id === "reg-password" || !input.id) {
      const strength = document.getElementById("password-strength");
      if (strength) {
        const label = strength.querySelector("small");
        input.addEventListener("input", () => {
          const val = input.value;
          let score = 0;
          if (val.length >= 1) score = 1;
          if (val.length >= 6) score = 2;
          if (val.length >= 8 && (/[0-9]/.test(val) || /[A-Z]/.test(val))) score = 3;
          if (val.length >= 10 && /[0-9]/.test(val) && /[^A-Za-z0-9]/.test(val)) score = 4;
          strength.setAttribute("data-score", String(score));
          if (label) {
            const texts = ["Password strength", "Weak password", "Fair password", "Good password", "Strong password"];
            label.textContent = texts[score];
          }
        });
      }
    }
  });

  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !utils) return;

    const params = new URLSearchParams(window.location.search);
    if (params.get("expired") === "1") {
      const loginAlert = document.getElementById("login-alert");
      if (loginAlert) {
        utils.showBannerMessage(loginAlert, "Your session expired. Please sign in again.", "warning");
      }
    } else {
      await auth.redirectIfAuthenticated();
    }

    // Login handler
    const loginForm = document.getElementById("login-form");
    if (loginForm) {
      const emailInput = document.getElementById("login-email");
      const passwordInput = document.getElementById("login-password");
      const rememberInput = document.getElementById("login-remember");
      const submitBtn = document.getElementById("login-submit");
      const alertEl = document.getElementById("login-alert");
      let submitting = false;

      loginForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (submitting) return;
        utils.showBannerMessage(alertEl, "");

        const email = (emailInput.value || "").trim();
        const password = passwordInput.value || "";

        if (!utils.isValidEmail(email)) {
          utils.showBannerMessage(alertEl, "Please enter a valid email address.", "error");
          emailInput.focus();
          return;
        }
        if (!password) {
          utils.showBannerMessage(alertEl, "Please enter your password.", "error");
          passwordInput.focus();
          return;
        }

        submitting = true;
        utils.setButtonLoading(submitBtn, true, "Signing in...");
        try {
          const { profile } = await auth.login(email, password, Boolean(rememberInput?.checked));
          await auth.redirectAfterLogin(profile);
        } catch (err) {
          utils.showBannerMessage(alertEl, err.message || "Sign in failed. Please check your credentials.", "error");
        } finally {
          submitting = false;
          utils.setButtonLoading(submitBtn, false);
        }
      });
    }

    // Registration handler
    const regForm = document.getElementById("register-form");
    if (regForm) {
      const nameInput = document.getElementById("reg-name");
      const emailInput = document.getElementById("reg-email");
      const passwordInput = document.getElementById("reg-password");
      const confirmInput = document.getElementById("reg-confirm-password");
      const termsInput = document.getElementById("reg-terms");
      const submitBtn = document.getElementById("register-submit");
      const alertEl = document.getElementById("register-alert");
      let submitting = false;

      regForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (submitting) return;
        utils.showBannerMessage(alertEl, "");

        const fullName = (nameInput.value || "").trim();
        const email = (emailInput.value || "").trim();
        const password = passwordInput.value || "";
        const confirm = confirmInput.value || "";

        if (fullName.length < 2) {
          utils.showBannerMessage(alertEl, "Please enter your full name (at least 2 characters).", "error");
          nameInput.focus();
          return;
        }
        if (!utils.isValidEmail(email)) {
          utils.showBannerMessage(alertEl, "Please enter a valid email address.", "error");
          emailInput.focus();
          return;
        }
        if (password.length < 8) {
          utils.showBannerMessage(alertEl, "Password must be at least 8 characters long.", "error");
          passwordInput.focus();
          return;
        }
        if (password !== confirm) {
          utils.showBannerMessage(alertEl, "Passwords do not match.", "error");
          confirmInput.focus();
          return;
        }
        if (termsInput && !termsInput.checked) {
          utils.showBannerMessage(alertEl, "Please agree to the Terms of Service and Privacy Policy.", "error");
          termsInput.focus();
          return;
        }

        submitting = true;
        utils.setButtonLoading(submitBtn, true, "Creating account...");
        try {
          await auth.register(fullName, email, password);
          window.location.href = utils.pageUrl("/onboarding");
        } catch (err) {
          utils.showBannerMessage(alertEl, err.message || "Registration failed.", "error");
        } finally {
          submitting = false;
          utils.setButtonLoading(submitBtn, false);
        }
      });
    }
  });
})();
