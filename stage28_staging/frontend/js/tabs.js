/**
 * ApplyFlow AI — Reusable Accessible Tab Controller
 */
(function () {
  function initTabs(container, onChange) {
    const triggers = Array.from(container.querySelectorAll("[data-tab-target]"));
    if (!triggers.length) return;

    function activate(targetKey) {
      triggers.forEach((btn) => {
        const active = btn.getAttribute("data-tab-target") === targetKey;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", active ? "true" : "false");
      });
      if (typeof onChange === "function") {
        onChange(targetKey);
      }
    }

    triggers.forEach((btn) => {
      btn.addEventListener("click", () => {
        activate(btn.getAttribute("data-tab-target"));
      });
    });

    return { activate };
  }

  window.ApplyFlow = Object.assign(window.ApplyFlow || {}, { initTabs });
})();
