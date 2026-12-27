/**
 * ApplyFlow AI — Shared Authenticated Application State
 */
(function () {
  const state = {
    user: null,
    profile: null,
    overview: null,
    documents: [],
    jobs: [],
    applications: [],
  };

  const listeners = new Set();

  function getState() {
    return state;
  }

  function setState(patch) {
    Object.assign(state, patch);
    listeners.forEach((fn) => {
      try {
        fn(state);
      } catch (err) {
        console.error("State subscriber error:", err);
      }
    });
  }

  function subscribe(fn) {
    listeners.add(fn);
    return () => listeners.delete(fn);
  }

  function hydrateTopbar(user) {
    if (!user) return;
    const initials = window.ApplyFlow?.utils?.initials(user.full_name || user.email, "AF") || "AF";
    document.querySelectorAll(".topbar .avatar").forEach((el) => {
      el.textContent = initials;
      el.setAttribute("title", `${user.full_name || user.email} — Settings`);
    });
    document.querySelectorAll(".demo-auth").forEach((el) => {
      if (window.ApplyFlow?.utils?.pageUrl) {
        el.setAttribute("href", window.ApplyFlow.utils.pageUrl("/settings"));
        el.setAttribute("aria-label", `Signed in as ${user.full_name || user.email}`);
        el.setAttribute("title", `Signed in as ${user.full_name || user.email}`);
      }
    });
  }

  window.ApplyFlow = window.ApplyFlow || {};
  window.ApplyFlow.state = {
    getState,
    setState,
    subscribe,
    hydrateTopbar,
  };
})();
