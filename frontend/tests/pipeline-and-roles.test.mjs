import assert from "node:assert/strict";
import test from "node:test";
import { canApprove, canProcess } from "../src/lib/config.js";
import { formatAmount, normalizeAgentStep, permissionsFor, reviewReasons } from "../src/lib/pipeline.js";

test("role helpers derive access strictly from backend session roles", () => {
  assert.equal(canProcess(null), false);
  assert.equal(canApprove(null), false);

  const processor = { roles: ["AP_PROCESSOR"], role: "AP_PROCESSOR" };
  assert.equal(canProcess(processor), true);
  assert.equal(canApprove(processor), false);

  const financeMgr = { roles: ["FINANCE_MANAGER"], role: "FINANCE_MANAGER" };
  assert.equal(canProcess(financeMgr), false);
  assert.equal(canApprove(financeMgr), true);

  const admin = { roles: ["ADMIN"], role: "ADMIN" };
  assert.equal(canProcess(admin), true);
  assert.equal(canApprove(admin), false);
});

test("permissionsFor aligns strictly with AP Core ALLOWED_TRANSITIONS", () => {
  const needsReview = { status: "NEEDS_REVIEW" };
  const ready = { status: "READY_FOR_APPROVAL" };
  const posted = { status: "POSTED" };

  // Processor on NEEDS_REVIEW can edit, mark reviewed, and rerun — never approve.
  const procReview = permissionsFor(needsReview, true, false);
  assert.equal(procReview.canEdit, true);
  assert.equal(procReview.canMarkReviewed, true);
  assert.equal(procReview.canRerun, true);
  assert.equal(procReview.canApprove, false);

  // Approver on NEEDS_REVIEW cannot approve directly (AP Core rejects NEEDS_REVIEW -> APPROVED with 409).
  const appReview = permissionsFor(needsReview, false, true);
  assert.equal(appReview.canApprove, false);
  assert.equal(appReview.canDecide, true);

  // Approver on READY_FOR_APPROVAL can approve and decide.
  const appReady = permissionsFor(ready, false, true);
  assert.equal(appReady.canApprove, true);
  assert.equal(appReady.canDecide, true);

  // Cleared/POSTED cases lock mutations.
  const anyPosted = permissionsFor(posted, true, true);
  assert.equal(anyPosted.canEdit, false);
  assert.equal(anyPosted.canMarkReviewed, false);
  assert.equal(anyPosted.canApprove, false);
  assert.equal(anyPosted.canDecide, false);
});

test("formatAmount handles both row-object and (amount, currency) signatures", () => {
  assert.equal(formatAmount({ total_amount: 12500.5, currency: "PKR" }), "12,500.50 PKR");
  assert.equal(formatAmount(4850, "SAR"), "4,850.00 SAR");
  assert.equal(formatAmount({ total_amount: null, currency: "SAR" }), "—");
});

test("normalizeAgentStep handles both legacy details and new WAITING/steps/data schema", () => {
  const newVerifier = {
    agent: "VERIFIER",
    status: "WAITING",
    reason: "PO number missing from the invoice.",
    steps: [
      { code: "PO_LOOKUP", label: "PO lookup", status: "WAITING", outcome: "MISSING_EVIDENCE", reason: "No PO number.", needs_review: true, issues: [{ code: "PO_NUMBER_MISSING", message: "PO missing." }] },
      { code: "LINE_MATCH", label: "Line matching", status: "SKIPPED", outcome: "NOT_RUN", reason: "Needs PO." },
    ],
    data: { success: false, checks: { po: { status: "UNKNOWN" }, lines: { status: "UNKNOWN" } } },
  };
  const normNew = normalizeAgentStep(newVerifier);
  assert.equal(normNew.statusKey, "needs_attention");
  assert.equal(normNew.statusLabel, "Review Required");
  assert.equal(normNew.summary, "PO number missing from the invoice.");
  assert.equal(normNew.subSteps.length, 2);
  assert.equal(normNew.subSteps[0].key, "po_lookup");
  assert.equal(normNew.subSteps[0].issues.length, 1);
  assert.equal(normNew.checks.po.status, "UNKNOWN");

  const legacyVerifier = {
    agent: "VERIFIER",
    status: "completed",
    summary: "PO check completed.",
    details: { success: false, checks: { po: "UNKNOWN" }, steps: [{ step: "po_lookup", status: "UNKNOWN", message: "No PO" }] },
  };
  const normOld = normalizeAgentStep(legacyVerifier);
  assert.equal(normOld.statusKey, "needs_attention");
  assert.equal(normOld.subSteps[0].key, "po_lookup");
  assert.equal(normOld.checks.po, "UNKNOWN");
});

test("reviewReasons splits triage_review_reason cleanly when review_decision is absent", () => {
  const reasons = reviewReasons({
    review_reason: "No PO number.",
    validation: { triage_review_reason: "Missing fields.; No line items." },
  });
  assert.deepEqual(reasons, ["No PO number.", "Missing fields.", "No line items."]);
});
