import { ACTIONABLE_STATUSES } from "../../constants/statuses";
import { caseBase, caseDetailPath, getCaseColumns } from "./caseBase";

const detailPath = caseDetailPath({ backPath: "/approvals", backLabel: "Back to Review & Exceptions" });

export default {
  ...caseBase,
  key: "review_queue",
  title: "Review & Exceptions",
  subtitle:
    "Invoices requiring processor verification, field correction, or independent approval before SAP posting.",
  itemLabel: "Cases",
  searchPlaceholder: "Search exceptions by invoice, supplier or PO",
  defaultStatusFilter: "all",
  hideStatusToggle: true,
  params: { status: ACTIONABLE_STATUSES.join(",") },
  statsParams: {},
  columns: getCaseColumns({ documentLabel: "INVOICE", detailPath, includeReason: true }),
};
