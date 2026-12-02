import { caseBase, caseDetailPath, getCaseColumns } from "./caseBase";

const detailPath = caseDetailPath({ backPath: "/worklist", backLabel: "Back to Invoices" });

export default {
  ...caseBase,
  key: "invoice",
  title: "Invoices Queue",
  itemLabel: "Invoices",
  searchPlaceholder: "Search invoice no., supplier or PO",
  params: { document_type: "invoice" },
  columns: getCaseColumns({ documentLabel: "INVOICE", detailPath }),
};
