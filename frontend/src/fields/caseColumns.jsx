import React from "react";
import { Link } from "react-router-dom";
import StatusBadge from "../components/ui/StatusBadge";

// Columns for any "case" document (invoice, credit note, ...).
// documentLabel: header of the first column
// detailPath:    (row) => url of the detail page
// Show or hide columns from the config with hiddenColumns, not here.
export function getCaseColumns({ documentLabel, detailPath }) {
  const small = { color: "#475569", fontSize: "var(--fs-body, 12px)" };

  return [
    {
      key: "invoiceNo",
      header: documentLabel,
      render: (r) => (
        <Link to={detailPath(r)} className="ref-invoice-link">
          {r.invoiceNo}
        </Link>
      ),
    },
    {
      key: "vendor",
      header: "VENDOR",
      render: (r) => (
        <>
          <span style={{ fontWeight: 600 }}>{r.vendor}</span>
          <span className="ref-notes-badge">Notes</span>
        </>
      ),
    },
    {
      key: "amount",
      header: "AMOUNT",
      render: (r) => <span style={{ fontWeight: 700, color: "var(--apex-navy, #0f172a)" }}>{r.amount}</span>,
    },
    {
      key: "source",
      header: "SOURCE",
      render: (r) => (
        <span style={{ fontSize: "var(--fs-body, 12px)", color: "#475569", background: "#f1f5f9", padding: "2px 6px", borderRadius: 4 }}>
          {r.source}
        </span>
      ),
    },
    { key: "station", header: "STATION · REGION", render: (r) => <span style={small}>{r.station}</span> },
    { key: "department", header: "DEPARTMENT", render: (r) => <span style={small}>{r.department}</span> },
    {
      key: "po",
      header: "PO NUMBER",
      render: (r) => <span style={{ color: "var(--nfl-red, #c8102e)", fontWeight: 600, fontSize: "var(--fs-body, 12px)" }}>{r.po}</span>,
    },
    { key: "status", header: "STATUS", render: (r) => <StatusBadge status={r.status} /> },
    {
      key: "court",
      header: "WHOSE COURT",
      render: (r) => (
        <span style={{ fontSize: "var(--fs-body, 12px)", fontWeight: 600, color: r.court === "AP" ? "var(--nfl-green, #15803d)" : "#64748b" }}>
          {r.court}
        </span>
      ),
    },
    {
      key: "action",
      header: "ACTION",
      render: (r) => (
        <Link
          to={detailPath(r)}
          title="Open"
          aria-label={`Open ${r.invoiceNo}`}
          style={{ color: "#0f172a", display: "inline-flex", alignItems: "center", textDecoration: "none" }}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" />
            <circle cx="12" cy="12" r="3" />
          </svg>
        </Link>
      ),
    },
  ];
}