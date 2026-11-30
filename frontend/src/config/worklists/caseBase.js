// Settings that invoices and credit notes share. Another document type can reuse this
// or ignore it and write its own base.

// Lookup tables. Add rows here instead of writing if/else in code.
export const STATIONS = {
    1000: "KHI · Port Qasim Plant",
    2000: "NBD · Nooriabad Unit",
};

export const isCreditNote = (c) =>
    String(c.document_type || c.invoice_type || "").toLowerCase().includes("credit");

const dash = (v) => (v == null || v === "" ? "-" : v);

// Raw API item -> the flat row the table shows. Missing values show "-".
export function caseToRow(item) {
    const id = item.case_id || item.id;
    return {
        id,
        invoiceNo: item.invoice_number || item.title || `#${String(id).slice(0, 6)}`,
        vendor: dash(item.vendor_name || item.supplier_name),
        amount: item.total_amount
            ? `${item.currency || "PKR"} ${Number(item.total_amount).toLocaleString()}`
            : "-",
        po: dash(item.po_number),
        source: item.file_name ? "Upload" : "Email",
        station: STATIONS[item.company_code] || dash(item.company_code),
        department: dash(item.department),
        court: item.status === "APPROVED" ? "Finance" : "AP",
        status: item.status,
    };
}

export const caseBase = {
    endpoint: "/api/v1/cases",
    params: { limit: 200 },
    pageSize: 25,
    toRow: caseToRow,
    searchFields: ["invoiceNo", "vendor", "po", "id"],
    closedStatuses: ["APPROVED", "REJECTED", "CLEARED"],
    attentionStatuses: ["NEEDS_REVIEW", "AWAITING_APPROVAL", "RETURNED"],
    // column keys to hide. Remove a key to show that column.
    hiddenColumns: ["station", "department", "po", "court"],
};

// Detail page link for a case. backPath and backLabel set the "back" button on that page.
export function casePath({ backPath, backLabel }) {
    return (row) => `/cases/${row.id}?${new URLSearchParams({ back: backPath, backLabel })}`;
}

export function caseSummaryCards() {
    return [
        { id: "station", icon: "🏭", title: "By Plant / Unit", type: "distinct", field: "station", unit: (c) => (c.distinct === 1 ? "plant" : "plants") },
        { id: "department", icon: "📑", title: "By Department", type: "distinct", field: "department", unit: (c) => (c.distinct === 1 ? "department" : "departments") },
        { id: "vendor", icon: "🏢", title: "By Supplier", type: "distinct", field: "vendor", unit: (c) => (c.distinct === 1 ? "supplier" : "suppliers") },
        {
            id: "review",
            icon: "☑",
            title: "Need Review",
            type: "count",
            statuses: caseBase.attentionStatuses,
            unit: (c) => c.itemLabel.toLowerCase(),
            sub: "Active workflow items requiring attention",
            arrow: "→",
            action: "showOpen",
        },
    ];
}