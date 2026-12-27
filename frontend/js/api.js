/**
 * ApplyFlow AI — Centralized Fetch API Client
 */
(function () {
  const TOKEN_KEY = "applyflow_token";
  const LOCAL_DEV_HOSTS = new Set(["127.0.0.1", "localhost", "[::1]", "::1"]);
  const IS_LOCAL_DEV = LOCAL_DEV_HOSTS.has(window.location.hostname);
  const DEFAULT_HOST = window.location.hostname === "127.0.0.1" ? "127.0.0.1" : "localhost";
  const DEFAULT_BASE = IS_LOCAL_DEV
    ? `http://${DEFAULT_HOST}:${({ "5589": 8089, "5590": 8090, "5591": 8091 })[window.location.port] || 8088}`
    : `${window.location.origin}/api`;

  function getApiBase() {
    if (window.APPLYFLOW_API_BASE) {
      return String(window.APPLYFLOW_API_BASE).replace(/\/+$/, "");
    }
    const meta = document.querySelector('meta[name="applyflow-api-base"]');
    if (meta && meta.content && meta.content.trim()) {
      return meta.content.trim().replace(/\/+$/, "");
    }
    if (IS_LOCAL_DEV) {
      const override = window.localStorage.getItem("applyflow_api_base");
      if (override) {
        return String(override).replace(/\/+$/, "");
      }
    }
    return DEFAULT_BASE.replace(/\/+$/, "");
  }

  function getToken() {
    return window.sessionStorage.getItem(TOKEN_KEY) || window.localStorage.getItem(TOKEN_KEY) || "";
  }

  function setToken(token, remember = true) {
    clearToken();
    if (!token) return;
    if (remember) {
      window.localStorage.setItem(TOKEN_KEY, token);
    } else {
      window.sessionStorage.setItem(TOKEN_KEY, token);
    }
  }

  function clearToken() {
    window.localStorage.removeItem(TOKEN_KEY);
    window.sessionStorage.removeItem(TOKEN_KEY);
  }

  function extractErrorMessage(payload, fallback) {
    if (!payload) return fallback;
    if (typeof payload === "string") return payload;
    if (typeof payload.detail === "string") return payload.detail;
    if (Array.isArray(payload.detail) && payload.detail.length > 0) {
      return payload.detail
        .map((item) => {
          if (typeof item === "string") return item;
          const loc = Array.isArray(item.loc) ? item.loc[item.loc.length - 1] : "";
          const msg = item.msg || "Invalid value";
          return loc && loc !== "body" ? `${loc}: ${msg}` : msg;
        })
        .join("; ");
    }
    if (payload.message) return payload.message;
    return fallback;
  }

  async function request(path, options = {}) {
    const url = path.startsWith("http") ? path : `${getApiBase()}${path.startsWith("/") ? path : `/${path}`}`;
    const headers = Object.assign({}, options.headers || {});
    const token = getToken();
    if (token && !headers.Authorization) {
      headers.Authorization = `Bearer ${token}`;
    }

    const fetchOpts = {
      method: options.method || "GET",
      headers,
    };

    if (options.body !== undefined) {
      if (options.body instanceof FormData) {
        fetchOpts.body = options.body;
      } else {
        headers["Content-Type"] = headers["Content-Type"] || "application/json";
        fetchOpts.body = typeof options.body === "string" ? options.body : JSON.stringify(options.body);
      }
    }

    let response;
    try {
      response = await fetch(url, fetchOpts);
    } catch {
      const err = new Error("Unable to reach the ApplyFlow API server. Please ensure the backend is running.");
      err.status = 0;
      throw err;
    }

    if (response.status === 204) {
      return null;
    }

    const contentType = response.headers.get("content-type") || "";
    const isJson = contentType.includes("application/json");
    const data = isJson ? await response.json().catch(() => null) : await response.text().catch(() => "");

    if (!response.ok) {
      const message = extractErrorMessage(data, `Request failed (${response.status})`);
      const err = new Error(message);
      err.status = response.status;
      err.data = data;

      const isAuthEndpoint = path.includes("/auth/login") || path.includes("/auth/register");
      if (response.status === 401 && !isAuthEndpoint && !options.skipAuthRedirect) {
        clearToken();
        if (window.ApplyFlow?.utils?.pageUrl) {
          const loginHref = `${window.ApplyFlow.utils.pageUrl("/login")}?expired=1`;
          const p = window.location.pathname.replace(/\/+$/, "");
          if (p !== "/login" && !p.endsWith("/login.html")) {
            window.location.href = loginHref;
          }
        }
      }
      throw err;
    }

    return data;
  }

  async function getWithMeta(path, options = {}) {
    const url = path.startsWith("http") ? path : `${getApiBase()}${path.startsWith("/") ? path : `/${path}`}`;
    const headers = Object.assign({}, options.headers || {});
    const token = getToken();
    if (token && !headers.Authorization) {
      headers.Authorization = `Bearer ${token}`;
    }

    let response;
    try {
      response = await fetch(url, { method: "GET", headers });
    } catch {
      const err = new Error("Unable to reach the ApplyFlow API server. Please ensure the backend is running.");
      err.status = 0;
      throw err;
    }

    const contentType = response.headers.get("content-type") || "";
    const isJson = contentType.includes("application/json");
    const data = isJson ? await response.json().catch(() => null) : await response.text().catch(() => "");

    if (!response.ok) {
      const message = extractErrorMessage(data, `Request failed (${response.status})`);
      const err = new Error(message);
      err.status = response.status;
      err.data = data;
      if (response.status === 401 && !options.skipAuthRedirect) {
        clearToken();
        if (window.ApplyFlow?.utils?.pageUrl) {
          const loginHref = `${window.ApplyFlow.utils.pageUrl("/login")}?expired=1`;
          const p = window.location.pathname.replace(/\/+$/, "");
          if (p !== "/login" && !p.endsWith("/login.html")) {
            window.location.href = loginHref;
          }
        }
      }
      throw err;
    }

    const totalHdr = response.headers.get("x-total-count");
    const total = totalHdr !== null && totalHdr !== "" ? Number(totalHdr) : (Array.isArray(data) ? data.length : 0);
    const limitHdr = response.headers.get("x-limit");
    const offsetHdr = response.headers.get("x-offset");
    return {
      data: Array.isArray(data) ? data : [],
      total: Number.isFinite(total) ? total : 0,
      limit: limitHdr !== null && limitHdr !== "" ? Number(limitHdr) : null,
      offset: offsetHdr !== null && offsetHdr !== "" ? Number(offsetHdr) : 0,
    };
  }

  async function fetchBlob(path) {
    const url = path.startsWith("http") ? path : `${getApiBase()}${path.startsWith("/") ? path : `/${path}`}`;
    const headers = {};
    const token = getToken();
    if (token) headers.Authorization = `Bearer ${token}`;

    const response = await fetch(url, { headers });
    if (!response.ok) {
      const ct = response.headers.get("content-type") || "";
      const errData = ct.includes("application/json") ? await response.json().catch(() => null) : null;
      throw new Error(extractErrorMessage(errData, `File request failed (${response.status})`));
    }
    return response.blob();
  }

  async function download(path, filename) {
    const blob = await fetchBlob(path);
    const objectUrl = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = objectUrl;
    a.download = filename || "download";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
  }

  window.ApplyFlow = window.ApplyFlow || {};
  window.ApplyFlow.api = {
    getApiBase,
    getToken,
    setToken,
    clearToken,
    request,
    get: (path, opts) => request(path, Object.assign({}, opts, { method: "GET" })),
    getWithMeta,
    post: (path, body, opts) => request(path, Object.assign({}, opts, { method: "POST", body })),
    put: (path, body, opts) => request(path, Object.assign({}, opts, { method: "PUT", body })),
    patch: (path, body, opts) => request(path, Object.assign({}, opts, { method: "PATCH", body })),
    del: (path, opts) => request(path, Object.assign({}, opts, { method: "DELETE" })),
    upload: (path, formData, opts) => request(path, Object.assign({}, opts, { method: "POST", body: formData })),
    fetchBlob,
    download,
  };
})();
