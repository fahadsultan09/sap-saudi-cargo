import { caseBase, caseDetailPath, getCaseColumns } from "./caseBase";

const detailPath = caseDetailPath({ backPath: "/credit-notes", backLabel: "Back to Credit Notes" });

export default {
  ...caseBase,
  key: "credit_note",
  title: "Credit Notes Queue",
  itemLabel: "Credit notes",
  searchPlaceholder: "Search credit note no., supplier or PO",
  params: { document_type: "credit_note" },
  columns: getCaseColumns({ documentLabel: "CREDIT NOTE", detailPath }),
};
