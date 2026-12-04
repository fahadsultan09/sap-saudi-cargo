import { config } from "./config.js";

let redirectingToLogin = false;

if (typeof window !== "undefined") {
  window.addEventListener("pageshow", () => {
    redirectingToLogin = false;
  });
}

function base() {
  return String(config.apiBaseUrl || "").replace(/\/+$/, "");
}

export function signOutUrl() {
  return `${base()}/auth/logout`;
}

export function signInUrl(returnTo = "/") {
  const safeTarget = returnTo && returnTo.startsWith("/") ? returnTo : "/";
  return `${base()}/auth/login?returnTo=${encodeURIComponent(safeTarget)}`;
}

export function redirectToLogin() {
  if (typeof window === "undefined" || redirectingToLogin) return;
  redirectingToLogin = true;
  const target = `${window.location.pathname}${window.location.search}${window.location.hash}` || "/";
  window.location.replace(signInUrl(target));
}

async function parseBody(response) {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

function messageFromBody(body) {
  const detail = body?.detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail)) {
    const fields = Array.isArray(detail.fields) ? detail.fields : [];
    const baseMsg =
      detail.message ||
      body?.error?.message ||
      "Some required information is missing.";
    if (fields.length) {
      return `${baseMsg}: ${fields.join(", ")}`;
    }
    return baseMsg;
  }
  return (
    body?.error?.message ||
    (typeof detail === "string" ? detail : null) ||
    (typeof body?.message === "string" ? body.message : null) ||
    "Something went wrong. Please try again."
  );
}

async function send(method, path, body, { skipAuthRedirect = false } = {}) {
  const opts = { method, headers: {}, credentials: "include" };
  if (body instanceof FormData) {
    opts.body = body;
  } else if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch(base() + path, opts);
  } catch {
    throw new Error("The application server cannot be reached. Check your connection and try again.");
  }
  if (!response.ok) {
    const parsed = await parseBody(response);
    const err = new Error(messageFromBody(parsed));
    err.status = response.status;
    err.body = parsed;
    if (response.status === 401 && !skipAuthRedirect) {
      redirectToLogin();
    }
    throw err;
  }
  return response;
}

const inflightGets = new Map();
const statsCache = new Map();
const STATS_CACHE_TTL_MS = 2500;

export async function apiJson(method, path, body, options) {
  const upperMethod = String(method || "GET").toUpperCase();
  if (upperMethod !== "GET") {
    statsCache.clear();
  } else if (path.startsWith("/api/v1/cases/stats")) {
    const cached = statsCache.get(path);
    if (cached && Date.now() - cached.ts < STATS_CACHE_TTL_MS) {
      return cached.data;
    }
    if (inflightGets.has(path)) {
      return inflightGets.get(path);
    }
    const p = send(upperMethod, path, body, options)
      .then(async (response) => {
        const data = response.status === 204 ? null : await response.json();
        statsCache.set(path, { ts: Date.now(), data });
        return data;
      })
      .finally(() => {
        inflightGets.delete(path);
      });
    inflightGets.set(path, p);
    return p;
  }
  const response = await send(upperMethod, path, body, options);
  if (response.status === 204) return null;
  return response.json();
}

export async function apiBlob(path, options) {
  const response = await send("GET", path, undefined, options);
  return response.blob();
}

export function casePath(caseId) {
  return `/api/v1/cases/${encodeURIComponent(caseId)}`;
}

export function fetchNotifications({ unreadOnly = false, limit = 20 } = {}) {
  const params = new URLSearchParams({ limit: String(limit) });
  if (unreadOnly) params.set("unread_only", "true");
  return apiJson("GET", `/api/v1/notifications?${params}`);
}

export function fetchNotificationUnreadCount() {
  return apiJson("GET", "/api/v1/notifications/unread-count");
}

export function markNotificationRead(noteId) {
  return apiJson("POST", `/api/v1/notifications/${encodeURIComponent(noteId)}/read`);
}

export function markAllNotificationsRead() {
  return apiJson("POST", "/api/v1/notifications/read-all");
}

/** Resolve current Keycloak/Gateway session. Returns null when unauthenticated (401). */
export async function fetchSession() {
  try {
    const me = await apiJson("GET", "/auth/me", undefined, { skipAuthRedirect: true });
    return {
      source: "gateway",
      authMode: me.authMode || "keycloak",
      userId: me.userId || "",
      name: me.name || me.userId || "Signed in",
      email: me.email || null,
      roles: Array.isArray(me.roles) ? me.roles : me.role ? [me.role] : [],
      role: me.role || (me.roles && me.roles[0]) || "",
      roleLabel: me.roleLabel || me.role || "",
    };
  } catch (err) {
    if (err?.status === 401) {
      return null;
    }
    throw err;
  }
}
