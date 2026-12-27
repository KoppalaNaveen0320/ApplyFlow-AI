/**
 * ApplyFlow AI — Authentication & Session Management
 */
(function () {
  async function login(email, password, remember = true) {
    const api = window.ApplyFlow.api;
    const data = await api.post("/auth/login/", { email, password }, { skipAuthRedirect: true });
    api.setToken(data.access_token, remember);
    window.ApplyFlow.state.setState({ user: data.user });
    let profile = null;
    try {
      profile = await api.get("/profile/");
      window.ApplyFlow.state.setState({ profile });
    } catch {
      profile = null;
    }
    return { user: data.user, profile };
  }

  async function register(fullName, email, password) {
    const api = window.ApplyFlow.api;
    const data = await api.post(
      "/auth/register/",
      { full_name: fullName, email, password },
      { skipAuthRedirect: true }
    );
    api.setToken(data.access_token, true);
    window.ApplyFlow.state.setState({ user: data.user, profile: null });
    return data;
  }

  async function logout() {
    const api = window.ApplyFlow.api;
    try {
      if (api.getToken()) {
        await api.post("/auth/logout", {}, { skipAuthRedirect: true });
      }
    } catch {
      // Ignore network errors during logout
    } finally {
      api.clearToken();
      window.ApplyFlow.state.setState({
        user: null,
        profile: null,
        overview: null,
        documents: [],
        jobs: [],
        applications: [],
      });
      window.location.href = window.ApplyFlow.utils.pageUrl("/login");
    }
  }

  async function requireAuth() {
    const api = window.ApplyFlow.api;
    const utils = window.ApplyFlow.utils;
    if (!api.getToken()) {
      window.location.href = utils.pageUrl("/login");
      return null;
    }
    try {
      const user = await api.get("/auth/me/");
      window.ApplyFlow.state.setState({ user });
      window.ApplyFlow.state.hydrateTopbar(user);
      return user;
    } catch (err) {
      if (err.status !== 401 && err.status !== 403) {
        const main = document.querySelector("main") || document.body;
        const message = document.createElement("section");
        message.className = "card";
        message.innerHTML = '<h1 class="title title--2">Could not verify your session</h1><p class="text">Check your connection and try again.</p><button type="button" class="button button--primary">Retry</button>';
        main.replaceChildren(message);
        const retry = message.querySelector("button");
        retry.onclick = () => window.location.reload();
        retry.focus();
        return null;
      }
      api.clearToken();
      window.location.href = `${utils.pageUrl("/login")}?expired=1`;
      return null;
    }
  }

  async function redirectAfterLogin(profile) {
    const utils = window.ApplyFlow.utils;
    if (profile && profile.onboarding_completed) {
      window.location.href = utils.pageUrl("/overview");
    } else {
      window.location.href = utils.pageUrl("/onboarding");
    }
  }

  async function redirectIfAuthenticated() {
    const api = window.ApplyFlow.api;
    if (!api.getToken()) return false;
    try {
      const user = await api.get("/auth/me/", { skipAuthRedirect: true });
      window.ApplyFlow.state.setState({ user });
      const profile = await api.get("/profile/", { skipAuthRedirect: true }).catch(() => null);
      await redirectAfterLogin(profile);
      return true;
    } catch (err) {
      if (err.status === 401 || err.status === 403) api.clearToken();
      return false;
    }
  }

  window.ApplyFlow = window.ApplyFlow || {};
  window.ApplyFlow.auth = {
    login,
    register,
    logout,
    requireAuth,
    redirectAfterLogin,
    redirectIfAuthenticated,
  };
})();
