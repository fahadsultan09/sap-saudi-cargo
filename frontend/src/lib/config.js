import { APPROVER_ROLES, PROCESSOR_ROLES, ROLES } from "../constants/statuses.js";

export const config = {
  // Always use the same origin (Gateway in prod, Vite proxy in dev).
  apiBaseUrl: "",
};

function roleList(session) {
  if (!session) return [];
  if (Array.isArray(session.roles) && session.roles.length) {
    return session.roles.map((r) => String(r).toUpperCase());
  }
  if (session.role) {
    return [String(session.role).toUpperCase()];
  }
  return [];
}

export function canProcess(session) {
  return roleList(session).some((r) => PROCESSOR_ROLES.has(r));
}

export function canApprove(session) {
  return roleList(session).some((r) => APPROVER_ROLES.has(r));
}

export function canAdmin(session) {
  return roleList(session).includes(ROLES.ADMIN);
}
