import assert from "node:assert/strict";
import test from "node:test";
import { canApprove, canProcess } from "../src/lib/config.js";
import { formatAmount, permissionsFor } from "../src/lib/pipeline.js";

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
