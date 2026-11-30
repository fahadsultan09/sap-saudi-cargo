// Pure functions. Easy to unit test.

const CLOSED = ["APPROVED", "REJECTED", "CLEARED"];
const NEEDS_ATTENTION = ["NEEDS_REVIEW", "AWAITING_APPROVAL", "RETURNED"];

export function isCreditNote(c) {
    const docType = String(c.document_type || c.invoice_type || "").toLowerCase();
    return docType.includes("credit");
}

export function filterByKind(cases, isCredit) {
    return cases.filter((c) => (isCredit ? isCreditNote(c) : !isCreditNote(c)));
}

export function matchesSearch(c, query) {
    const q = query.toLowerCase().trim();
    if (!q) return true;
    return [c.invoice_number, c.vendor_name, c.supplier_name, c.po_number, c.case_id].some(
        (v) => v && String(v).toLowerCase().includes(q)
    );
}

export function matchesStatus(c, statusFilter) {
    const closed = CLOSED.includes(c.status);
    return statusFilter === "open" ? !closed : closed;
}

export function countNeedsAttention(cases) {
    return cases.filter((c) => NEEDS_ATTENTION.includes(c.status)).length;
}

// One place that turns a raw API case into what the table shows.
// The fallback strings below are demo values from the old Desk.jsx.
// Remove them once the API always returns these fields.
export function toRow(item) {
    const id = item.case_id || item.id;
    return {
        id,
        invoiceNo: item.invoice_number || item.title || `INV-${String(id).slice(0, 6)}`,
        vendor: item.vendor_name || item.supplier_name || "Agritech Packaging Industries Ltd",
        amount: item.total_amount
            ? `${item.currency || "PKR"} ${Number(item.total_amount).toLocaleString()}`
            : "PKR 485,250.00",
        po: item.po_number || "4200011755",
        source: item.file_name ? "Upload" : "Email",
        station: item.company_code === "1000" ? "KHI · Port Qasim Plant" : "NBD · Nooriabad Unit",
        department: item.department || "Operations",
        court: item.status === "APPROVED" ? "Finance" : "AP",
        status: item.status,
    };
}