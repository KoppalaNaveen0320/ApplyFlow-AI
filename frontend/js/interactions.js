/**
 * ApplyFlow AI — Transparent Feedback for Static Prototype Controls
 * Avoids dead clicks without fabricating backend operations.
 */
(function () {
  document.addEventListener("click", (event) => {
    const trigger = event.target.closest("[data-demo-action]");
    if (!trigger) return;
    const title = trigger.getAttribute("data-demo-action") || "Prototype Control";
    const detail =
      trigger.getAttribute("data-demo-detail") ||
      "Static UI control preserved from the original Figma export (no backend service connected).";
    if (window.ApplyFlow && typeof window.ApplyFlow.notify === "function") {
      window.ApplyFlow.notify(title, detail);
    }
  });
})();
