import { getCaseColumns } from "../../fields/caseColumns";
import { caseBase, caseSummaryCards, casePath, isCreditNote } from "./caseBase";

// Change backPath to the real credit notes route if it is not /worklist.
const detailPath = casePath({ backPath: "/worklist", backLabel: "Back to Credit Notes" });

export default {
    ...caseBase,
    key: "credit_note",
    title: "Credit Notes Queue",
    itemLabel: "Credit notes",
    searchPlaceholder: "Search credit note no., vendor or PO",
    exportMessage: "Exporting credit notes list to Excel...",
    match: isCreditNote,
    columns: getCaseColumns({ documentLabel: "CREDIT NOTE", detailPath }),
    summaryCards: caseSummaryCards(),
};