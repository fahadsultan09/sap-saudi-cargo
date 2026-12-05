import { humanizeCode } from "../constants/statuses.js";
import {
  AGENT_ACTIONS,
  APPROVED,
  DECIDABLE,
  EDITABLE,
  FIELDS,
  NEEDS_ATTENTION,
  NOW_LABELS,
  PROCESS_STEPS,
  PROCESSING,
  REVIEW_REASONS,
  STATUS_PLAIN,
} from "./constants.js";

const AGENT_ALIASES = {
  TOWER: "CLASSIFIER",
  LENS: "SCANNER",
  CLASSIFIER: "CLASSIFIER",
  SCANNER: "SCANNER",
  // FINANCE_RULES: "FINANCE_RULES",
  VERIFIER: "VERIFIER",
  SOURCE_CHECK: "SOURCE_CHECK",
  RECONCILER: "RECONCILER",
  PLUMB: "PLUMB",
};

function normalizeAgent(name) {
  const upper = String(name || "").toUpperCase();
  return AGENT_ALIASES[upper] || upper;
}

function agentIndex(agent) {
  const norm = normalizeAgent(agent);
  // const order = ["CLASSIFIER", "SCANNER", "FINANCE_RULES", "VERIFIER", "SOURCE_CHECK", "RECONCILER", "PLUMB"];
  const order = ["CLASSIFIER", "SCANNER", "VERIFIER", "SOURCE_CHECK", "RECONCILER", "PLUMB"];
  const i = order.indexOf(norm);
  return i < 0 ? order.length : i;
}

function traceState(status) {
  const s = String(status || "").toLowerCase();
  if (["completed", "skipped", "done"].includes(s)) return "done";
  if (["failed", "error"].includes(s)) return "failed";
  if (["running", "in_progress", "processing"].includes(s)) return "running";
  return "pending";
}

function inferRunningAgent(byAgent, processing) {
  if (!processing) return null;
  for (const agent of ["CLASSIFIER", "SCANNER", "VERIFIER"]) {
    const step = byAgent[agent] || byAgent[agent === "CLASSIFIER" ? "TOWER" : agent === "SCANNER" ? "LENS" : ""];
    if (!step) return agent;
    const state = traceState(step.status);
    if (state === "running" || state === "failed" || state !== "done") return agent;
  }
  return "FINANCE_RULES";
}

export function buildPipeline(caseRow) {
  const validation = caseRow?.validation || {};
  const trace = validation.agent_trace || [];
  const byAgent = {};
  trace.forEach((step) => {
    const norm = normalizeAgent(step.agent);
    byAgent[step.agent] = step;
    byAgent[norm] = step;
  });

  const status = caseRow?.status;
  const processing = PROCESSING.includes(status);
  const error = status === "PROCESSING_ERROR";
  const needsHuman = NEEDS_ATTENTION.includes(status);
  const approved = APPROVED.includes(status);
  const rejected = status === "REJECTED";
  const pastAgents = needsHuman || approved || rejected || error;
  const runningAgent = inferRunningAgent(byAgent, processing);

  return PROCESS_STEPS.map((def) => {
    const known = def.agent ? byAgent[def.agent] : null;
    // A pending entry is only a default: while processing, the running animation decides.
    const oTrace = processing && known?.status === "pending" ? null : known;
    const actions = AGENT_ACTIONS[def.key] || [def.plain];
    let state = "pending";
    let description = def.plain;
    let outcome = def.outcome || `${def.plain} — done`;

    if (def.key === "receive") {
      state = "done";
      outcome = caseRow?.file_name
        ? `Received “${caseRow.file_name}”`
        : def.outcome;
      description = outcome;
    } else if (def.key === "decide") {
      if (approved) {
        state = "done";
        outcome = "Approved";
        description = outcome;
      } else if (rejected) {
        state = "failed";
        outcome = "Rejected";
        description = outcome;
      } else if (needsHuman) {
        state = "awaiting";
        description = actions[0] || "Handing off to you…";
        outcome = def.outcome;
      } else if (error) {
        state = "pending";
        description = "Fix details, then decide";
      }
    } else if (oTrace) {
      state = traceState(oTrace.status);
      if (oTrace.summary) {
        outcome = oTrace.summary;
        description = oTrace.summary;
      } else if (state === "done") {
        description = outcome;
      }
    } else if (pastAgents && !error) {
      state = "done";
      description = outcome;
    } else if (error) {
      if (!trace.length && (def.agent === "CLASSIFIER" || def.agent === "TOWER")) {
        state = "failed";
        description = "Automatic reading stopped";
        outcome = description;
      } else if (runningAgent === def.agent) {
        state = "failed";
      } else if (agentIndex(def.agent) < agentIndex(runningAgent)) {
        state = "done";
        description = outcome;
      }
    } else if (processing && def.agent && def.agent === runningAgent) {
      state = "running";
    } else if (processing && def.agent && agentIndex(def.agent) < agentIndex(runningAgent)) {
      state = "done";
      description = outcome;
    } else if (processing && status === "RECEIVED" && (def.agent === "CLASSIFIER" || def.agent === "TOWER")) {
      state = "running";
    }

    let nowLabel = "";
    if (state === "running") {
      nowLabel = actions[0] || NOW_LABELS[def.key] || def.title;
      if (!oTrace?.summary) description = nowLabel;
    } else if (state === "awaiting") {
      nowLabel = NOW_LABELS[def.key] || actions[0] || "Ready for you…";
    }

    return {
      key: def.key,
      title: def.title,
      description,
      outcome,
      actions,
      nowLabel,
      state,
      agent: def.agent || "",
      codename: def.codename || "",
      role: def.role || "",
      glyph: def.glyph || "●",
      // Advanced detail only — never shown on main theater
      detailMeta: oTrace?.duration_ms != null ? `${oTrace.duration_ms} ms` : "",
      detailAgent: def.agent || "",
      detailSummary: oTrace?.summary || "",
      detailStatus: oTrace?.status || "",
    };
  });
}

export function pipelineProgress(steps) {
  const list = steps || [];
  const done = list.filter((s) => s.state === "done").length;
  const running = list.find((s) => s.state === "running");
  const awaiting = list.find((s) => s.state === "awaiting");
  const active = running || awaiting;
  const total = Math.max(list.length, 1);
  const score = done + (running ? 0.45 : awaiting ? 0.9 : 0);
  const percent = Math.max(0, Math.min(100, Math.round((score / total) * 100)));
  let nowText = "Standing by";
  if (active) {
    nowText = active.nowLabel || active.title;
  } else if (done >= total) {
    nowText = "Ready for you";
  }
  return { percent, nowText, doneCount: done, total, runningKey: active?.key || "" };
}

export function outcomeLabel(status) {
  return STATUS_PLAIN[status] || status || "—";
}

export function formatAmount(caseRowOrAmount, explicitCurrency) {
  const isObj = caseRowOrAmount !== null && typeof caseRowOrAmount === "object";
  const raw = isObj ? caseRowOrAmount.total_amount : caseRowOrAmount;
  const currency = isObj ? caseRowOrAmount.currency : explicitCurrency;
  const n = Number(raw);
  if (raw == null || raw === "" || Number.isNaN(n)) {
    return "—";
  }
  return (
    n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }) +
    (currency ? ` ${currency}` : "")
  );
}

export function formatDate(iso) {
  if (!iso) return "";
  try {
    return new Intl.DateTimeFormat("en-GB", {
      day: "numeric",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export function mapFields(caseRow) {
  const missing = caseRow?.validation?.missing_fields || [];
  const fieldMap =
    caseRow?.validation?.field_confidences ||
    caseRow?.validation?.field_confidence ||
    caseRow?.field_confidences ||
    null;
  return FIELDS.map((f) => {
    const raw = caseRow?.[f.key] ?? caseRow?.fields?.[f.key];
    const value = raw == null ? "" : String(raw);
    let confidence = null;
    if (fieldMap && typeof fieldMap === "object" && fieldMap[f.key] != null) {
      const n = Number(fieldMap[f.key]);
      if (Number.isFinite(n)) {
        confidence = n >= 0 && n <= 1 ? Math.round(n * 100) : Math.round(n);
      }
    }
    return {
      key: f.key,
      label: f.label,
      value,
      original: value,
      required: Boolean(f.required),
      confidence,
      needsAttention: (f.required && !value) || missing.includes(f.key),
      sourceHint: missing.includes(f.key)
        ? "Marked missing by finance checks"
        : f.required
          ? "Required field from the PDF"
          : "Optional field from the PDF",
    };
  });
}

/** Longer timestamps for case detail sheets. */
export function formatDateTime(iso) {
  if (!iso) return "—";
  try {
    return new Intl.DateTimeFormat("en-GB", {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hourCycle: "h23",
    }).format(new Date(iso));
  } catch {
    return String(iso);
  }
}

export function reviewReasons(caseRow) {
  const validation = caseRow?.validation || {};
  const codes = validation.review_decision?.reason_codes || [];
  if (codes.length) {
    const texts = validation.review_decision?.reasons || [];
    return codes.map((code, i) => REVIEW_REASONS[code] || texts[i] || code);
  }

  const combined = [];
  if (validation.triage_review_reason) {
    String(validation.triage_review_reason)
      .split(";")
      .map((s) => s.trim())
      .filter(Boolean)
      .forEach((s) => combined.push(s));
  }
  const hasBlocking = Array.isArray(validation.blocking) && validation.blocking.length > 0;
  if (caseRow?.review_reason && !hasBlocking) combined.push(caseRow.review_reason);

  // Blocking codes from the validation payload, e.g. NET_AMOUNT_FAILED
  (Array.isArray(validation.blocking) ? validation.blocking : []).forEach((code) => {
    combined.push(REVIEW_REASONS[code] || humanizeCode(code));
  });

  // Checks that failed or could not be decided
  const hasPo = Boolean(caseRow?.po_number);
  Object.entries(validation.checks || {}).forEach(([name, status]) => {
    const s = String(status).toUpperCase();
    if (["po", "lines", "grn", "ses"].includes(name) && !hasPo) return;
    if (["FAIL", "FAILED", "UNKNOWN"].includes(s)) {
      combined.push(`${name.replace(/_/g, " ")} check: ${s.toLowerCase()}`);
    }
  });

  return [...new Set(combined)];
}

/**
 * Normalize an agent_trace entry across legacy (`details`, `summary`) and new (`steps`, `data`, `reason`, `WAITING`) payloads.
 */
export function normalizeAgentStep(step) {
  const agentKey = step?.agent || "";
  const rawStatus = String(step?.status || "").toLowerCase();
  const details = step?.details || {};
  const data = step?.data || {};
  const rawSubSteps = Array.isArray(step?.steps)
    ? step.steps
    : Array.isArray(details?.steps)
      ? details.steps
      : [];

  const subSteps = rawSubSteps.map((s) => ({
    key: String(s?.code || s?.step || "").toLowerCase(),
    rawCode: s?.code || s?.step || "",
    label: s?.label || "",
    status: s?.status || s?.outcome || "UNKNOWN",
    outcome: s?.outcome || s?.status || "UNKNOWN",
    message: s?.message || s?.reason || "",
    needsReview: Boolean(s?.needs_review),
    issues: Array.isArray(s?.issues) ? s.issues : [],
    details: s?.details || s?.detail || {},
    success: s?.success,
  }));

  const isFailed = ["failed", "error", "rejected"].includes(rawStatus);
  const isWorking = ["running", "working", "in_progress", "processing"].includes(rawStatus);
  const isNeedsAttn =
    !isFailed &&
    (rawStatus === "needs_review" ||
      rawStatus === "waiting" ||
      Boolean(details?.review_required) ||
      (agentKey === "VERIFIER" && (details?.success === false || data?.success === false)) ||
      (agentKey === "SOURCE_CHECK" && details?.verdict === "NOT_FOUND") ||
      subSteps.some((s) => s.needsReview));
  const isCompleted =
    !isFailed &&
    !isNeedsAttn &&
    ["completed", "done", "skipped", "passed", "success"].includes(rawStatus);

  const statusKey = isFailed
    ? "failed"
    : isNeedsAttn
      ? "needs_attention"
      : isWorking
        ? "working"
        : isCompleted
          ? "passed"
          : "pending";

  const statusLabel = isFailed
    ? "Failed"
    : isNeedsAttn
      ? "Review Required"
      : isWorking
        ? "Working"
        : isCompleted
          ? "Completed"
          : "Queued";

  const rawSummary = step?.summary || step?.reason || "";
  const summary = String(rawSummary).replace(/\.{2,}$/, ".");

  return {
    agentKey,
    statusKey,
    statusLabel,
    summary,
    details,
    data,
    subSteps,
    checks: details?.checks || data?.checks || null,
  };
}

export function permissionsFor(caseRow, canProcessRole, canApproveRole, userId = "") {
  const status = caseRow?.status;
  // Once an approver has approved or sent back, no decision buttons until it is sent for approval again.
  const awaitingDecision = ["READY_FOR_APPROVAL", "PENDING_APPROVAL"].includes(status);
  const first = caseRow?.validation?.first_approval || {};
  const firstPending = status === "PENDING_APPROVAL" && first.status === "PENDING";
  const assignedTo = String(first.assigned_to || "").trim();
  const isAssignee =
    !assignedTo ||
    !userId ||
    assignedTo.toLowerCase() === String(userId).toLowerCase();
  const canDecideFirst = !firstPending || isAssignee;
  const alreadyDecided = status === "RETURNED" || first.status === "APPROVED";
  return {
    canEdit: canProcessRole && EDITABLE.includes(status),
    canMarkReviewed: canProcessRole && ["NEEDS_REVIEW", "RETURNED"].includes(status),
    canRerun: canProcessRole && ["NEEDS_REVIEW", "RETURNED", "PROCESSING_ERROR", "READY_FOR_APPROVAL"].includes(status),
    canApprove: canApproveRole && awaitingDecision && canDecideFirst,
    canDecide: canApproveRole && canDecideFirst && (awaitingDecision || (status === "NEEDS_REVIEW" && !alreadyDecided)),
    isProcessing: PROCESSING.includes(status),
    firstApprovalAssignee: assignedTo || null,
  };
}
