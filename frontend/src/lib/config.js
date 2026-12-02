export const config = {
  // Use the same origin as the frontend/Gateway.
  apiBaseUrl: "",

  // Kept only so older imports don't break. The signed-in user now comes from the gateway session.
  users: [
    { id: "faizan", name: "Processor", role: "AP_PROCESSOR", roleLabel: "Processor" },
    { id: "sara", name: "Approver", role: "FINANCE_MANAGER", roleLabel: "Approver" },
  ],

  currentUserId: "faizan",
};

const STORAGE_KEY = "ap-console-user";
const AUTH_STATUS_KEY = "ap-auth-status";

// The signed-in user. App.jsx fills this from the gateway session (/auth/me).
let currentSession = null;

export function setCurrentSession(session) {
  currentSession = session || null;
}

export function getCurrentSession() {
  return currentSession;
}

export function isAuthenticated() {
  return Boolean(currentSession);
}

export function setAuthenticated(val) {
  try {
    if (val) {
      localStorage.removeItem(AUTH_STATUS_KEY);
    } else {
      localStorage.setItem(AUTH_STATUS_KEY, "logged_out");
    }
  } catch {
    /* ignore */
  }
}

export function loadUserId() {
  try {
    return localStorage.getItem(STORAGE_KEY) || config.currentUserId;
  } catch {
    return config.currentUserId;
  }
}

export function saveUserId(id) {
  try {
    localStorage.setItem(STORAGE_KEY, id);
  } catch {
    /* ignore */
  }
}

const PROCESS_ROLES = ["AP_PROCESSOR", "ADMIN"];
const APPROVE_ROLES = ["AP_APPROVER", "FINANCE_MANAGER"];

function rolesOf(source) {
  const list =
    Array.isArray(source?.roles) && source.roles.length
      ? source.roles
      : source?.role
        ? [source.role]
        : [];
  return list.map((r) => String(r).toUpperCase());
}

// The user comes from the real session, never from a picker.
export function getUser() {
  const roles = rolesOf(currentSession);
  const known = [...PROCESS_ROLES, ...APPROVE_ROLES];
  const role = roles.find((r) => known.includes(r)) || roles[0] || "";
  return {
    id: currentSession?.userId || "",
    name: currentSession?.name || "",
    role,
    roles,
    roleLabel: currentSession?.roleLabel || role.replace(/_/g, " "),
  };
}

export function canProcess(user = getUser()) {
  return rolesOf(user).some((r) => PROCESS_ROLES.includes(r));
}

export function canApprove(user = getUser()) {
  return rolesOf(user).some((r) => APPROVE_ROLES.includes(r));
}