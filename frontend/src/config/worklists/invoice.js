import { getCaseColumns } from "../../fields/caseColumns";
import { caseBase, caseSummaryCards, casePath } from "./caseBase";

const detailPath = casePath({ backPath: "/worklist", backLabel: "Back to Invoices" });

export default {
    ...caseBase,
    key: "invoice",
    title: "Invoices Queue",
    itemLabel: "Invoices",
    searchPlaceholder: "Search invoice no., vendor or PO",
    exportMessage: "Exporting invoices list to Excel...",
    // fixed filters for this list, sent on every request
    params: { document_type: "invoice" },
    columns: getCaseColumns({ documentLabel: "INVOICE", detailPath }),
    summaryCards: caseSummaryCards(),
};