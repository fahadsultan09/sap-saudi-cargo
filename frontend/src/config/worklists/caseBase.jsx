import React from "react";
import { humanizeCode, humanizeSummaryText } from "../../constants/statuses";
import StatusBadge from "../../components/ui/StatusBadge";
import { Link } from "react-router-dom";

const READING_STATUSES = new Set(["RECEIVED", "PROCESSING"]);


export function caseToRow(item) {
  const id = item.case_id || item.id;
  const reading = READING_STATUSES.has(item.status);
  const failed = item.status === "PROCESSING_ERROR";
  // While the agents run, show "Reading…". After a failure, show a dash. Otherwise the field is missing from the invoice.
  const missing = reading ? "Reading…" : failed ? "—" : "Not on invoice";
  const hasAmount = item.total_amount != null && item.total_amount !== "";

  return {
    id,
    invoiceNo: item.invoice_number || item.file_name || `#${String(id).slice(0, 6)}`,
    vendor: item.supplier_name || missing,
    amount: hasAmount
      ? `${item.currency || ""} ${Number(item.total_amount).toLocaleString("en-US", {
          minimumFractionDigits: 2,
          maximumFractionDigits: 2,
        })}`.trim()
      : missing,
    po: item.po_number || "—",
    source: item.source ? humanizeCode(item.source) : item.file_name ? "Upload" : "Mailbox",
    station: item.company_code || "—",
    reason: item.review_reason ? humanizeSummaryText(item.review_reason) : "—",
    status: item.status,
  };
}
    // reason:
    //   item.review_reason ||
    //   (item.status === "RECEIVED" ? "Queued" : reading ? "Reading invoice" : "—"),

export const caseBase = {
  endpoint: "/api/v1/cases",
  pageSize: 25,
  toRow: caseToRow,
  hiddenColumns: ["station", "po"],
};

export function caseDetailPath({ backPath, backLabel }) {
  return (row) => `/cases/${row.id}?${new URLSearchParams({ back: backPath, backLabel })}`;
}

export function getCaseColumns({ documentLabel, detailPath, includeReason = false }) {
  const cols = [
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
      header: "SUPPLIER",
      render: (r) => <span className="ref-cell-strong">{r.vendor}</span>,
    },
    {
      key: "amount",
      header: "AMOUNT",
      render: (r) => <span className="ref-cell-amount">{r.amount}</span>,
    },
    {
      key: "source",
      header: "SOURCE",
      render: (r) => <span className="ref-source-tag">{r.source}</span>,
    },
    {
      key: "station",
      header: "COMPANY CODE",
      render: (r) => <span className="ref-cell-muted">{r.station}</span>,
    },
    {
      key: "po",
      header: "PO NUMBER",
      render: (r) => <span className="ref-cell-po">{r.po}</span>,
    },
  ];

  if (includeReason) {
    cols.push({
      key: "reason",
      header: "REVIEW REASON",
      render: (r) => (
        <span className="ref-reason-tag" title={r.reason !== "—" ? r.reason : undefined}>
          {r.reason}
        </span>
      ),
    });
  }

  cols.push(
    { key: "status", header: "STATUS", render: (r) => <StatusBadge status={r.status} /> },
    {
      key: "action",
      header: "ACTION",
      render: (r) => (
        <Link
          to={detailPath(r)}
          title="Review case"
          aria-label={`Open ${r.invoiceNo}`}
          className="ref-eye-link"
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z" />
            <circle cx="12" cy="12" r="3" />
          </svg>
        </Link>
      ),
    }
  );

  return cols;
}
