// Generic, pure helpers. They only use field names handed in from a config.

// fields: array of row keys to search, e.g. ["invoiceNo", "vendor"]
export function makeSearchMatcher(fields) {
    return (row, query) => {
        const q = String(query || "").toLowerCase().trim();
        if (!q) return true;
        return fields.some((f) => {
            const v = row[f];
            return v != null && String(v).toLowerCase().includes(q);
        });
    };
}

export function matchesStatus(row, statusFilter, closedStatuses) {
    const closed = closedStatuses.includes(row.status);
    return statusFilter === "open" ? !closed : closed;
}