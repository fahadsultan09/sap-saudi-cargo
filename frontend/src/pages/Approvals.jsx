import React, { useCallback, useEffect, useMemo, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { apiJson, casePath } from "../lib/api";
import { getUser } from "../lib/config";
import { LIST_REFRESH_MS } from "../lib/constants";
import DecisionModal from "../components/DecisionModal";
import "../reference-portal.css";

const PAGE_SIZE = 10;

export default function Approvals({ userId, showToast }) {
  const navigate = useNavigate();
  const user = getUser(userId);
  const [cases, setCases] = useState([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState("");
  const [modal, setModal] = useState(null);
  const [page, setPage] = useState(1);

  const load = useCallback(async () => {
    try {
      const data = await apiJson("GET", "/api/v1/cases?limit=200");
      setCases(data.items || []);
      setError("");
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let alive = true;
    load();
    const timer = setInterval(() => {
      if (alive) load();
    }, LIST_REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [userId, load]);

  const queue = useMemo(
    () =>
      cases.filter(
        (c) =>
          c.status === "NEEDS_REVIEW" ||
          c.status === "AWAITING_APPROVAL" ||
          c.status === "RETURNED" ||
          c.status === "PROCESSING_ERROR",
      ),
    [cases],
  );

  const total = queue.length;
  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const pagedQueue = queue.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  // If items leave the queue and the current page no longer exists, step back.
  useEffect(() => {
    if (page > totalPages) setPage(totalPages);
  }, [page, totalPages]);

  async function onModalSubmit(text) {
    const current = modal;
    setModal(null);
    if (!current?.item?.id) return;
    setBusyId(current.item.id);
    try {
      const result = await apiJson("POST", `${casePath(current.item.id)}/decision`, {
        action: current.kind,
        comment: text,
      });
      showToast?.(`Invoice ${current.kind}d`);
      await load();
    } catch (err) {
      const message = err.message || "Action failed";
      setError(message);
      showToast?.(message);
    } finally {
      setBusyId("");
    }
  }

  return (
    <div className="ref-worklist-view">
      {/* 1. Header Hero */}
      <section className="ref-worklist-hero">
        <div className="ref-worklist-top">
          <div className="ref-worklist-title-row">
            <h1 className="ref-worklist-title">Need Review</h1>
            <span className="ref-worklist-badge">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
              </svg>
              <span>{queue.length} Invoices</span>
            </span>
          </div>

          <div className="ref-worklist-actions">
            <button
              type="button"
              className="ref-btn-export"
              onClick={() => showToast?.("Exporting queue to Excel...")}
            >
              Export to Excel
            </button>
          </div>
        </div>

        {/* Info Banner */}
        <div style={{ marginTop: "1rem", color: "#64748b", fontSize: "var(--fs-body, 12px)" }}>
          Invoices requiring AP Processor review, data verification, or manager authorization before posting to SAP.
        </div>
      </section>

      {/* 2. Invoices Queue Table */}
      <div className="ref-table-container">
        <table className="ref-data-table">
          <thead>
            <tr>
              <th style={{ width: "38px" }}>
                <input type="checkbox" aria-label="Select all" />
              </th>
              <th>INVOICE</th>
              <th>VENDOR</th>
              <th>AMOUNT</th>
              <th>REASON / FLAG</th>
              <th>STATUS</th>
              <th>OWNER</th>
              <th>ACTIONS</th>
            </tr>
          </thead>
          <tbody>
            {queue.length === 0 ? (
              <tr>
                <td colSpan="8" style={{ textAlign: "center", padding: "3rem", color: "#64748b" }}>
                  {loading ? "Checking review queue..." : "Queue clear — all items processed!"}
                </td>
              </tr>
            ) : (
              pagedQueue.map((item) => {
                const invId = item.case_id || item.id;
                const invNum = item.invoice_number || item.title || `INV-${String(invId).slice(0, 6)}`;
                const vendor = item.vendor_name || item.supplier_name || "Agritech Packaging Industries Ltd";
                const amount = item.total_amount ? `${item.currency || 'PKR'} ${Number(item.total_amount).toLocaleString()}` : "PKR 485,250.00";
                const reason = item.review_reason || (item.status === "NEEDS_REVIEW" ? "PO comparison incomplete" : "Awaiting Manager Approval");

                return (
                  <tr key={invId}>
                    <td>
                      <input type="checkbox" aria-label={`Select ${invNum}`} />
                    </td>
                    <td>
                      <Link
                        to={`/cases/${invId}?back=%2Fapprovals&backLabel=Back+to+Need+Review`}
                        className="ref-invoice-link"
                      >
                        {invNum}
                      </Link>
                    </td>
                    <td>
                      <span style={{ fontWeight: 600 }}>{vendor}</span>
                    </td>
                    <td style={{ fontWeight: 700, color: "var(--apex-text-main, #0f172a)" }}>{amount}</td>
                    <td>
                      <span style={{ fontSize: "var(--fs-body, 12px)", color: "#b45309", background: "#fef3c7", padding: "2px 8px", borderRadius: "4px", fontWeight: 600 }}>
                        {reason}
                      </span>
                    </td>
                    <td>
                      <span style={{
                        display: "inline-block",
                        padding: "0.2rem 0.55rem",
                        borderRadius: "9999px",
                        fontSize: "var(--fs-body, 12px)",
                        fontWeight: 700,
                        backgroundColor: "#fef3c7",
                        color: "#8a5300",
                      }}>
                        {item.status || "NEEDS_REVIEW"}
                      </span>
                    </td>
                    <td style={{ color: "#64748b", fontSize: "var(--fs-body, 12px)" }}>
                      AP Supervisor
                    </td>
                    <td>
                      <div style={{ display: "flex", gap: "0.5rem" }}>
                        <Link
                          to={`/cases/${invId}?back=%2Fapprovals&backLabel=Back+to+Need+Review`}
                          style={{
                            color: "var(--ref-navy-light)",
                            fontWeight: 700,
                            fontSize: "var(--fs-body, 12px)",
                            textDecoration: "none",
                            padding: "0.3rem 0.65rem",
                            borderRadius: "6px",
                            border: "1px solid var(--ref-line-strong)",
                            background: "#ffffff",
                          }}
                        >
                          Review ›
                        </Link>
                      </div>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>

        {total > 0 && (
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: "10px",
              padding: "14px 16px",
              borderTop: "1px solid #e2e8f0",
            }}
          >
            <span style={{ fontSize: "var(--fs-body, 12px)", color: "#64748b" }}>
              Showing {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, total)} of {total}
            </span>

            <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
              <button
                type="button"
                disabled={page === 1}
                onClick={() => setPage(page - 1)}
                style={pageBtn(false, page === 1)}
              >
                ‹ Prev
              </button>

              {Array.from({ length: totalPages }, (_, i) => i + 1).map((n) => (
                <button
                  key={n}
                  type="button"
                  onClick={() => setPage(n)}
                  style={pageBtn(n === page, false)}
                >
                  {n}
                </button>
              ))}

              <button
                type="button"
                disabled={page === totalPages}
                onClick={() => setPage(page + 1)}
                style={pageBtn(false, page === totalPages)}
              >
                Next ›
              </button>
            </div>
          </div>
        )}
      </div>

      {modal && (
        <DecisionModal
          modal={modal}
          onClose={() => setModal(null)}
          onSubmit={onModalSubmit}
          busy={Boolean(busyId)}
        />
      )}
    </div>
  );
}

function pageBtn(active, disabled) {
  return {
    minWidth: "32px",
    height: "32px",
    padding: "0 10px",
    borderRadius: "6px",
    border: active ? "1px solid #c8102e" : "1px solid #e2e8f0",
    background: active ? "#c8102e" : "#ffffff",
    color: active ? "#ffffff" : "#0f172a",
    fontWeight: 600,
    fontSize: "var(--fs-body, 12px)",
    cursor: disabled ? "not-allowed" : "pointer",
    opacity: disabled ? 0.5 : 1,
  };
}