export const ROLES = {
  AP_PROCESSOR: "AP_PROCESSOR",
  AP_APPROVER: "AP_APPROVER",
  FINANCE_MANAGER: "FINANCE_MANAGER",
  ADMIN: "ADMIN",
};

export const PROCESSOR_ROLES = new Set([ROLES.AP_PROCESSOR, ROLES.ADMIN]);
export const APPROVER_ROLES = new Set([ROLES.AP_APPROVER, ROLES.FINANCE_MANAGER]);

export const PROCESSING_STATUSES = ["RECEIVED", "PROCESSING"];
export const ACTIONABLE_STATUSES = [
  "NEEDS_REVIEW",
  "RETURNED",
  "PROCESSING_ERROR",
  "READY_FOR_APPROVAL",
  "PENDING_APPROVAL",
];
export const EDITABLE_STATUSES = ["NEEDS_REVIEW", "RETURNED", "PROCESSING_ERROR"];
export const APPROVABLE_STATUSES = ["READY_FOR_APPROVAL", "PENDING_APPROVAL"];
export const RETURN_REJECT_STATUSES = [
  "NEEDS_REVIEW",
  "RETURNED",
  "READY_FOR_APPROVAL",
  "PENDING_APPROVAL",
];
export const CLEARED_STATUSES = ["APPROVED", "POSTING", "POSTED", "POSTING_ERROR"];

export const STATUS_META = {
  RECEIVED: { label: "Received", variant: "info", tone: "working" },
  PROCESSING: { label: "Processing", variant: "info", tone: "working" },
  NEEDS_REVIEW: { label: "Needs Review", variant: "warning", tone: "review" },
  READY_FOR_APPROVAL: { label: "Ready for Approval", variant: "info", tone: "review" },
  PENDING_APPROVAL: { label: "Pending Approval", variant: "info", tone: "review" },
  PROCESSING_ERROR: { label: "Processing Error", variant: "danger", tone: "review" },
  RETURNED: { label: "Returned", variant: "warning", tone: "review" },
  APPROVED: { label: "Approved", variant: "success", tone: "approved" },
  REJECTED: { label: "Rejected", variant: "danger", tone: "rejected" },
  POSTING: { label: "Posting", variant: "info", tone: "approved" },
  POSTED: { label: "Posted", variant: "success", tone: "approved" },
  POSTING_ERROR: { label: "Posting Error", variant: "danger", tone: "approved" },
};

export const OUTCOME_META = {
  PASS: { label: "Pass", badge: "pass" },
  MATCH: { label: "Match", badge: "pass" },
  PASSED: { label: "Pass", badge: "pass" },
  SUCCESS: { label: "Success", badge: "pass" },
  WARNING: { label: "Warning", badge: "warning" },
  CHECK: { label: "Attention", badge: "warning" },
  WAITING: { label: "Waiting", badge: "warning" },
  SKIPPED: { label: "Skipped", badge: "warning" },
  MISSING_EVIDENCE: { label: "Missing Evidence", badge: "warning" },
  UNKNOWN: { label: "Not Verified", badge: "warning" },
  NOT_CHECKED: { label: "Not Checked", badge: "warning" },
  NOT_FOUND: { label: "Not Found", badge: "warning" },
  NOT_ON_INVOICE: { label: "Not On Invoice", badge: "warning" },
  NOT_RUN: { label: "Not Run", badge: "not_implemented" },
  NOT_IMPLEMENTED: { label: "Not Configured", badge: "not_implemented" },
  NOT_APPLICABLE: { label: "Not Applicable", badge: "pass" },
  FAIL: { label: "Fail", badge: "fail" },
  MISMATCH: { label: "Mismatch", badge: "fail" },
  FAILED: { label: "Fail", badge: "fail" },
  ERROR: { label: "Error", badge: "fail" },
  SUSPECTED_DUPLICATE: { label: "Suspected Duplicate", badge: "warning" },
  NOT_COMPARED: { label: "Not Compared", badge: "warning" },
  INCOMPLETE: { label: "Incomplete", badge: "warning" },
};

export const RULE_LABELS = {
  OVERALL_CONFIDENCE: "Overall Extraction Confidence",
  LINE_ITEMS_PRESENT: "Line Items Extracted",
  REQUIRED_FIELDS_PRESENT: "Required Fields Complete",
  BUSINESS_DUPLICATE: "Duplicate Invoice Check",
};

export const FIELD_LABELS = {
  invoice_number: "Invoice Number",
  invoice_date: "Invoice Date",
  supplier_name: "Supplier Name",
  supplier_id: "Supplier ID",
  company_code: "Company Code",
  company_name: "Company Name",
  currency: "Currency",
  total_amount: "Total Amount",
  net_amount: "Net Amount",
  tax_amount: "Tax Amount",
  po_number: "PO Number",
  department: "Department",
  uom: "Unit of Measure",
  unit_of_measure: "Unit of Measure",
};

export const AGENT_DISPLAY = {
  CLASSIFIER: {
    label: "Classifier Agent",
    role: "Document AI Classification & Intake Quality",
  },
  SCANNER: {
    label: "Extraction & OCR Engine",
    role: "SAP Layout Reader & Tabular Line Extraction",
  },
  // FINANCE_RULES: {
  //   label: "Finance Compliance Rules",
  //   role: "Tax, Math, Completeness & Policy Gates",
  // },
  VERIFIER: {
    label: "SAP Master Data & PO Verifier",
    role: "SAP OData PO Matching, SES Audit & Duplicate Checks",
  },
  SOURCE_CHECK: {
    label: "ERP Source Audit",
    role: "SAP Master & PO Cross-Verification",
  },
  RECONCILER: {
    label: "Reconciliation & Action Desk",
    role: "Variance Investigation & Resolution Advisory",
  },
  PLUMB: {
    label: "SAP Posting Integration",
    role: "Direct SAP Posting Status",
  },
};

export function humanizeCode(key) {
  if (!key) return "";
  const raw = String(key).trim();
  const upper = raw.toUpperCase();
  if (STATUS_META[upper]) return STATUS_META[upper].label;
  if (OUTCOME_META[upper]) return OUTCOME_META[upper].label;
  if (RULE_LABELS[upper]) return RULE_LABELS[upper];
  if (FIELD_LABELS[raw.toLowerCase()]) return FIELD_LABELS[raw.toLowerCase()];
  const text = raw.replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim().toLowerCase();
  return text
    .replace(/\b\w/g, (ch) => ch.toUpperCase())
    .replace(/\b(Po|Sap|Gr|Gl|Ses|Miro|Vat|Id)\b/g, (m) => m.toUpperCase());
}

export function formatStatus(status) {
  if (!status) return "Unknown";
  const upper = String(status).trim().toUpperCase();
  return STATUS_META[upper]?.label || humanizeCode(upper);
}

export function statusVariant(status) {
  const upper = String(status || "").trim().toUpperCase();
  return STATUS_META[upper]?.variant || "warning";
}

export function formatRuleTitle(ruleId) {
  if (!ruleId) return "Compliance Check";
  const raw = String(ruleId).trim();
  if (RULE_LABELS[raw]) return RULE_LABELS[raw];
  const prefixMatch = raw.match(/^(REQUIRED_FIELD|FIELD_CONFIDENCE|CONDITIONAL_FIELD):(.+)$/);
  if (prefixMatch) {
    const [, prefix, field] = prefixMatch;
    const fieldName = FIELD_LABELS[field.toLowerCase()] || humanizeCode(field);
    if (prefix === "REQUIRED_FIELD") return `${fieldName} Present`;
    if (prefix === "FIELD_CONFIDENCE") return `${fieldName} Confidence`;
    return `${fieldName} Policy`;
  }
  return humanizeCode(raw);
}

export function formatOutcome(outcome) {
  const upper = String(outcome || "UNKNOWN").trim().toUpperCase();
  return OUTCOME_META[upper] || { label: humanizeCode(upper), badge: "warning" };
}

export function formatDocumentType(docType) {
  if (!docType) return "Invoice";
  return humanizeCode(docType);
}

const SUMMARY_ENUM_TOKENS = {
  UNKNOWN: "Not Verified",
  NEEDS_INVESTIGATION: "Needs Investigation",
  PO_NUMBER_MISSING: "Missing PO Number",
  INSUFFICIENT_INPUT: "Insufficient Input",
  SERVICE: "Service",
  GOODS: "Goods",
  BUSINESS_DUPLICATE: "Duplicate Invoice Check",
  NOT_IMPLEMENTED: "Not Configured",
  ...Object.fromEntries(Object.entries(STATUS_META).map(([k, v]) => [k, v.label])),
  ...Object.fromEntries(Object.entries(OUTCOME_META).map(([k, v]) => [k, v.label])),
};

/** Replace leaked snake_case field keys and UPPER_SNAKE enum codes inside backend prose with readable labels. */
export function humanizeSummaryText(text) {
  if (!text) return "";
  let out = String(text);
  out = out.replace(/\b[a-z]+(?:_[a-z]+)+\b/g, (token) => FIELD_LABELS[token] || humanizeCode(token));
  out = out.replace(/\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b|\b(?:UNKNOWN|SERVICE|GOODS)\b/g, (token) => {
    return SUMMARY_ENUM_TOKENS[token] || humanizeCode(token);
  });
  return out;
}
