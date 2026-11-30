import React, { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiJson } from "../lib/api";
import { getUser } from "../lib/config";
import { LIST_REFRESH_MS } from "../lib/constants";
import "../reference-portal.css";
import "../styles/Home.css";

const AGENTS = [
  { key: "CLASSIFIER", number: "01", label: "Classifier", description: "Document identification", icon: "◈" },
  { key: "SCANNER", number: "02", label: "Scanner", description: "OCR & data extraction", icon: "▤" },
  { key: "FINANCE_RULES", number: "03", label: "Finance Rules", description: "Tax & confidence triage", icon: "∑" },
  { key: "VERIFIER", number: "04", label: "Verifier", description: "Supplier & PO matching", icon: "✓" },
  { key: "SOURCE_CHECK", number: "05", label: "Source Check", description: "SAP EKKO & audit check", icon: "⌘" },
  { key: "RECONCILER", number: "06", label: "Reconciler", description: "Three-way reconciliation", icon: "⇄" },
];

const ACTIONABLE_STATUSES = ["NEEDS_REVIEW", "AWAITING_APPROVAL", "RETURNED"];
const CLEARED_STATUSES = ["APPROVED", "CLEARED", "AUTO_APPROVED"];

function formatAmount(amount, currency) {
  if (amount == null || amount === "") return "—";
  const num = Number(amount);
  const formatted = Number.isFinite(num)
    ? num.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })
    : amount;
  return currency ? `${currency} ${formatted}` : formatted;
}

function formatConfidence(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "Not scored";
  return `${Math.round(value * 100)}%`;
}

function getExceptionReason(item) {
  return (
    item.validation?.triage_review_reason ||
    item.review_reason ||
    "Manual review required"
  );
}

function getConfidence(item) {
  const value = item.validation?.confidence;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function getInitials(name) {
  return String(name || "Processor")
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("");
}

export default function Home({ userId }) {
  const navigate = useNavigate();
  const user = getUser(userId);

  const [cases, setCases] = useState([]);
  const [loading, setLoading] = useState(true);
  const [lastUpdated, setLastUpdated] = useState(null);

  useEffect(() => {
    let alive = true;

    async function load() {
      try {
        const data = await apiJson("GET", "/api/v1/cases?limit=200");
        if (!alive) return;
        setCases(Array.isArray(data.items) ? data.items : []);
        setLastUpdated(new Date());
      } catch {
        // Preserve previously loaded data on polling failures.
      } finally {
        if (alive) setLoading(false);
      }
    }

    load();
    const timer = setInterval(load, LIST_REFRESH_MS);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [userId]);

  const enrichedCases = useMemo(
    () =>
      cases.map((item) => {
        const conf = getConfidence(item);
        const priority =
          item.status === "RETURNED" || (conf !== null && conf < 0.75)
            ? "High"
            : "Review";
        return { ...item, _confidence: conf, _priority: priority };
      }),
    [cases]
  );

  const actionableCases = useMemo(
    () => enrichedCases.filter((item) => ACTIONABLE_STATUSES.includes(item.status)),
    [enrichedCases]
  );

  const clearedCases = useMemo(
    () => enrichedCases.filter((item) => CLEARED_STATUSES.includes(item.status)),
    [enrichedCases]
  );

  const processingCases = useMemo(
    () =>
      enrichedCases.filter(
        (item) =>
          !ACTIONABLE_STATUSES.includes(item.status) &&
          !CLEARED_STATUSES.includes(item.status)
      ),
    [enrichedCases]
  );

  const avgConfidence = useMemo(() => {
    const scores = enrichedCases
      .map((item) => item._confidence)
      .filter((val) => val !== null);
    if (!scores.length) return null;
    return scores.reduce((sum, val) => sum + val, 0) / scores.length;
  }, [enrichedCases]);

  const clearedRate =
    cases.length > 0 ? Math.round((clearedCases.length / cases.length) * 100) : 0;

  const blockerStats = useMemo(() => {
    let missingPo = 0;
    let lowConfidence = 0;
    let missingFields = 0;

    actionableCases.forEach((item) => {
      const v = item.validation || {};
      if (v.checks?.po === "UNKNOWN" || !item.po_number) missingPo += 1;
      if (item._confidence !== null && item._confidence < 0.75) lowConfidence += 1;
      if ((v.missing_fields || []).length > 0) missingFields += 1;
    });

    return { missingPo, lowConfidence, missingFields };
  }, [actionableCases]);

  // Live counts mapped directly from case validation telemetry
  const agentCounts = useMemo(
    () => ({
      CLASSIFIER: cases.length,
      SCANNER: actionableCases.length,
      FINANCE_RULES: blockerStats.lowConfidence + blockerStats.missingFields,
      VERIFIER: blockerStats.missingPo,
      SOURCE_CHECK: blockerStats.missingPo,
      RECONCILER: clearedCases.length,
    }),
    [actionableCases.length, blockerStats, cases.length, clearedCases.length]
  );

  const topBlockers = useMemo(
    () =>
      [...actionableCases]
        .sort((a, b) => {
          const pA = a._priority === "High" ? 0 : 1;
          const pB = b._priority === "High" ? 0 : 1;
          if (pA !== pB) return pA - pB;
          return (a._confidence ?? 1) - (b._confidence ?? 1);
        })
        .slice(0, 4),
    [actionableCases]
  );

  const firstName = user?.name || "Processor";

  return (
    <main className="ap-control-tower">
      {/* HEADER */}
      <header className="ap-page-header">
        <div className="ap-header-copy">
          <div className="ap-eyebrow">
            <span className="ap-live-dot" />
            NATIONAL FOODS LIMITED
            <span className="ap-eyebrow-divider">/</span>
            ACCOUNTS PAYABLE
          </div>
          <h1>Accounts Payable Operations</h1>
          <p>Welcome back, {firstName}. Here's your invoice processing overview.</p>
        </div>

        <div className="ap-header-actions">
          <div className="ap-sync-indicator">
            <span className="ap-live-dot" />
            <span>
              {lastUpdated
                ? `Synced ${lastUpdated.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`
                : loading
                ? "Syncing..."
                : "Live monitoring"}
            </span>
          </div>
          <div className="ap-user-avatar" title={firstName}>
            {getInitials(firstName)}
          </div>
        </div>
      </header>

      {/* BUSINESS PERFORMANCE */}
      <section className="ap-section">
        <div className="ap-kpi-grid">
          <button type="button" className="ap-kpi-card" onClick={() => navigate("/worklist")}>
            <div className="ap-kpi-top">
              <span className="ap-kpi-label">Total invoices</span>
              <span className="ap-kpi-icon neutral">▤</span>
            </div>
            <strong className="ap-kpi-value">{loading ? "—" : cases.length}</strong>
            <span className="ap-kpi-footer">Tracked cases</span>
          </button>

          <button type="button" className="ap-kpi-card" onClick={() => navigate("/worklist?filter=review")}>
            <div className="ap-kpi-top">
              <span className="ap-kpi-label">Needs attention</span>
              <span className="ap-kpi-icon warning">!</span>
            </div>
            <strong className="ap-kpi-value warning-text">
              {loading ? "—" : actionableCases.length}
            </strong>
            <span className="ap-kpi-footer">Requires human intervention</span>
          </button>

          <button type="button" className="ap-kpi-card" onClick={() => navigate("/worklist")}>
            <div className="ap-kpi-top">
              <span className="ap-kpi-label">Processing</span>
              <span className="ap-kpi-icon info">◷</span>
            </div>
            <strong className="ap-kpi-value">{loading ? "—" : processingCases.length}</strong>
            <span className="ap-kpi-footer">In pipeline queue</span>
          </button>

          <button type="button" className="ap-kpi-card" onClick={() => navigate("/worklist?filter=cleared")}>
            <div className="ap-kpi-top">
              <span className="ap-kpi-label">Cleared</span>
              <span className="ap-kpi-icon success">✓</span>
            </div>
            <strong className="ap-kpi-value success-text">
              {loading ? "—" : clearedCases.length}
            </strong>
            <span className="ap-kpi-footer">{clearedRate}% straight-through</span>
          </button>
        </div>
      </section>

      {/* PROCESSING PERFORMANCE */}
      <section className="ap-performance-panel">
        <div className="ap-performance-main">
          <div className="ap-performance-heading">
            <div>
              <span className="ap-panel-eyebrow">PROCESSING PERFORMANCE</span>
              <h2>Automation overview</h2>
              <p>Current invoice clearance and validation indicators.</p>
            </div>
            <div className="ap-performance-number">
              <strong>{loading ? "—" : `${clearedRate}%`}</strong>
              <span>Cleared rate</span>
            </div>
          </div>

          <div className="ap-progress-track">
            <div className="ap-progress-fill" style={{ width: `${loading ? 0 : clearedRate}%` }} />
          </div>

          <div className="ap-progress-footer">
            <span>{clearedCases.length} cleared</span>
            <span>{cases.length} total cases</span>
          </div>
        </div>

        <div className="ap-performance-divider" />

        <div className="ap-quality-metric">
          <span className="ap-panel-eyebrow">VALIDATION QUALITY</span>
          <strong>{loading ? "—" : formatConfidence(avgConfidence)}</strong>
          <span>Average OCR confidence</span>
          <p>Threshold: 75% minimum for touchless clearance.</p>
        </div>
      </section>

      {/* LIVE AGENT PIPELINE */}
      <section className="ap-section">
        <div className="ap-section-heading">
          <div>
            <h2>Autonomous agent pipeline</h2>
            <p>Live case distribution across the six validation stages</p>
          </div>

          <button type="button" className="ap-text-link" onClick={() => navigate("/worklist")}>
            Open invoice queue →
          </button>
        </div>

        <div className="ap-agent-workflow">
          {AGENTS.map((agent, index) => {
            const count = agentCounts[agent.key] ?? 0;
            const isFlagged =
              ["SCANNER", "FINANCE_RULES", "VERIFIER", "SOURCE_CHECK"].includes(agent.key) &&
              count > 0;

            return (
              <React.Fragment key={agent.key}>
                <button
                  type="button"
                  className={`ap-agent-node ${isFlagged ? "has-alerts" : ""}`}
                  onClick={() => navigate("/worklist")}
                  title={`${agent.label}: ${count} cases`}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", width: "100%", alignItems: "center" }}>
                    <span className="ap-agent-number">{agent.number}</span>
                    <span
                      style={{
                        fontSize: "0.72rem",
                        fontWeight: 800,
                        padding: "0.1rem 0.45rem",
                        borderRadius: "999px",
                        background: isFlagged ? "#fef3c7" : "#f1f5f9",
                        color: isFlagged ? "#b45309" : "#475569",
                      }}
                    >
                      {loading ? "—" : count}
                    </span>
                  </div>

                  <span className="ap-agent-symbol">{agent.icon}</span>
                  <strong>{agent.label}</strong>
                  <span className="ap-agent-description">{agent.description}</span>
                </button>

                {index !== AGENTS.length - 1 && (
                  <div className="ap-agent-connector">
                    <span />
                  </div>
                )}
              </React.Fragment>
            );
          })}
        </div>
      </section>

      {/* OPERATIONAL INTELLIGENCE */}
      <section className="ap-bottom-grid">
        {/* LEFT: PRIORITY EXCEPTIONS */}
        <div className="ap-panel ap-exceptions-panel">
          <div className="ap-panel-header">
            <div>
              <span className="ap-panel-eyebrow">HUMAN IN THE LOOP</span>
              <h2>Priority exceptions</h2>
              <p>Ranked by urgency and lowest OCR confidence</p>
            </div>
            <span className="ap-count-badge">{actionableCases.length}</span>
          </div>

          <div className="ap-exception-list">
            {loading ? (
              <div className="ap-empty-state">Loading exceptions...</div>
            ) : topBlockers.length === 0 ? (
              <div className="ap-empty-state">
                <span className="ap-empty-icon">✓</span>
                <strong>No outstanding exceptions</strong>
                <p>No invoices currently require attention.</p>
              </div>
            ) : (
              topBlockers.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  className="ap-exception-item"
                  onClick={() => navigate(`/cases/${item.id}`)}
                >
                  <div className="ap-exception-content">
                    <div className="ap-exception-title">
                      <strong>{item.invoice_number || "Unnumbered"}</strong>
                      <span
                        className={`ap-priority ${
                          item._priority === "High" ? "high" : "medium"
                        }`}
                      >
                        {item._priority}
                      </span>
                    </div>
                    <span className="ap-exception-supplier">
                      {item.supplier_name || "Unknown supplier"}
                    </span>
                    <span className="ap-exception-reason">
                      {getExceptionReason(item)}
                    </span>
                  </div>

                  <div className="ap-exception-right">
                    <strong>{formatAmount(item.total_amount, item.currency)}</strong>
                    <span>{formatConfidence(item._confidence)}</span>
                  </div>
                </button>
              ))
            )}
          </div>

          <button
            type="button"
            className="ap-panel-footer-link"
            onClick={() => navigate("/worklist?filter=review")}
          >
            View all exceptions →
          </button>
        </div>

        {/* RIGHT: ROOT-CAUSE BLOCKER BREAKDOWN */}
        <div className="ap-panel ap-insights-panel">
          <div className="ap-panel-header">
            <div>
              <span className="ap-panel-eyebrow">ROOT CAUSE ANALYSIS</span>
              <h2>Why invoices are blocked</h2>
              <p>Active triage & SAP verification blockers</p>
            </div>
          </div>

          <div className="ap-insight-row">
            <div className="ap-insight-icon burgundy">PO</div>
            <div className="ap-insight-copy">
              <strong>Missing PO number</strong>
              <span>Cannot verify against SAP EKKO</span>
            </div>
            <strong className="ap-insight-value">
              {loading ? "—" : blockerStats.missingPo}
            </strong>
          </div>

          <div className="ap-insight-row">
            <div className="ap-insight-icon blue">%</div>
            <div className="ap-insight-copy">
              <strong>Low extraction confidence</strong>
              <span>Scored below 75% triage threshold</span>
            </div>
            <strong className="ap-insight-value">
              {loading ? "—" : blockerStats.lowConfidence}
            </strong>
          </div>

          <div className="ap-insight-row">
            <div className="ap-insight-icon green">▤</div>
            <div className="ap-insight-copy">
              <strong>Missing required fields</strong>
              <span>Date, currency, or company code absent</span>
            </div>
            <strong className="ap-insight-value">
              {loading ? "—" : blockerStats.missingFields}
            </strong>
          </div>

          <button
            type="button"
            className="ap-sap-button"
            onClick={() => navigate("/worklist")}
          >
            Go to invoice queue →
          </button>
        </div>
      </section>
    </main>
  );
}