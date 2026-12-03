import assert from "node:assert/strict";
import test from "node:test";
import {
  formatDocumentType,
  formatOutcome,
  formatRuleTitle,
  formatStatus,
  humanizeCode,
  humanizeSummaryText,
  STATUS_META,
  statusVariant,
} from "../src/constants/statuses.js";
import { APP_COPY } from "../src/locales/en.js";

test("all backend statuses format to readable labels without underscores", () => {
  for (const [code, meta] of Object.entries(STATUS_META)) {
    const label = formatStatus(code);
    assert.equal(label, meta.label);
    assert.ok(!label.includes("_"), `Unexpected underscore in label for ${code}: ${label}`);
    assert.ok(["success", "warning", "danger", "info", "neutral"].includes(statusVariant(code)));
  }
});

test("unknown codes and field rules humanize cleanly", () => {
  assert.equal(humanizeCode("purchase_order_missing"), "Purchase Order Missing");
  assert.equal(formatRuleTitle("REQUIRED_FIELD:invoice_number"), "Invoice Number Present");
  assert.equal(formatRuleTitle("FIELD_CONFIDENCE:po_number"), "PO Number Confidence");
  assert.equal(formatRuleTitle("BUSINESS_DUPLICATE"), "Duplicate Invoice Check");
  assert.equal(formatDocumentType("credit_note"), "Credit Note");
  assert.deepEqual(formatOutcome("NOT_IMPLEMENTED"), { label: "Not Configured", badge: "not_implemented" });
  assert.deepEqual(formatOutcome("MISSING_EVIDENCE"), { label: "Missing Evidence", badge: "warning" });
  assert.deepEqual(formatOutcome("NOT_RUN"), { label: "Not Run", badge: "not_implemented" });
  assert.deepEqual(formatOutcome("NOT_ON_INVOICE"), { label: "Not On Invoice", badge: "warning" });
  assert.deepEqual(formatOutcome("SUCCESS"), { label: "Success", badge: "pass" });
  assert.equal(
    humanizeSummaryText("Investigation status: NEEDS_INVESTIGATION. Missing PO_NUMBER_MISSING for invoice_number, supplier_name and PO matching returned UNKNOWN."),
    "Investigation status: Needs Investigation. Missing Missing PO Number for Invoice Number, Supplier Name and PO matching returned Not Verified."
  );
  assert.equal(humanizeSummaryText("Required field for invoice type SERVICE"), "Required field for invoice type Service");
});

test("centralized English copy dictionary provides required sections", () => {
  assert.ok(APP_COPY.common.signOut);
  assert.ok(APP_COPY.auth.redirectingTitle);
  assert.ok(APP_COPY.nav.items.dashboard);
  assert.ok(APP_COPY.process.pageTitle);
  assert.ok(APP_COPY.review.auditTitle);
});
