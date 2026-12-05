import React, { useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiJson } from "../lib/api";
import { ACTIONABLE_STATUSES, formatStatus } from "../constants/statuses";
import { formatAmount } from "../lib/pipeline";
import { POLL_MS, STATS_REFRESH_MS } from "../lib/constants";
import { APP_COPY } from "../locales/en";
import "../reference-portal.css";
import "../styles/Home.css";

const AGENTS = [
  { key: "CLASSIFIER", number: "01", label: "Classifier", description: "Document identification", icon: "◈" },
  { key: "SCANNER", number: "02", label: "Scanner", description: "OCR & data extraction", icon: "▤" },
  // { key: "FINANCE_RULES", number: "03", label: "Finance Rules", description: "Tax & confidence triage", icon: "∑" },
  { key: "VERIFIER", number: "04", label: "Verifier", description: "Supplier & PO matching", icon: "✓" },
  { key: "SOURCE_CHECK", number: "05", label: "Source Check", description: "SAP master & audit check", icon: "⌘" },
  { key: "RECONCILER", number: "06", label: "Reconciler", description: "Three-way reconciliation", icon: "⇄" },
];

function formatConfidence(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "Not scored";
  return `${Math.round(value * 100)}%`;
}

function getExceptionReason(item) {
  return (
    item.validation?.triage_review_reason ||
    item.review_reason ||
    formatStatus(item.status)
  );
}

function getConfidence(item) {
  const value = item.validation?.confidence;
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function getInitials(name) {
  return String(name || "User")
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase())
    .join("");
}

export default function Home({ session, clientConfig }) {
  const navigate = useNavigate();

  const [stats, setStats] = useState(null);
  const [exceptions, setExceptions] = useState([]);
  const [loading, setLoading] = useState(true);
  const [lastUpdated, setLastUpdated] = useState(null);

  const hasProcessing = (stats?.processing ?? 0) > 0;

  useEffect(() => {
    let alive = true;

    async function load() {
      if (document.visibilityState === "hidden") return;
      try {
        const statusParam = ACTIONABLE_STATUSES.join(",");
        const [statsData, excData] = await Promise.all([
          apiJson("GET", "/api/v1/cases/stats"),
          apiJson("GET", `/api/v1/cases?status=${encodeURIComponent(statusParam)}&limit=12`),
        ]);
        if (!alive) return;
        setStats(statsData || null);
        setExceptions(Array.isArray(excData?.items) ? excData.items : []);
        setLastUpdated(new Date());
      } catch {
        // Keep last valid state on transient error (401 redirects automatically).
      } finally {
        if (alive) setLoading(false);
      }
    }

    load();
    const intervalMs = hasProcessing ? POLL_MS * 2 : STATS_REFRESH_MS;
    const timer = setInterval(load, intervalMs);
    const onVis = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      alive = false;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [hasProcessing]);

  const topBlockers = useMemo(
    () =>
      exceptions
        .map((item) => {
          const conf = getConfidence(item);
          const priority =
            item.status === "RETURNED" || item.status === "PROCESSING_ERROR" || (conf !== null && conf < 0.75)
              ? "High"
              : "Review";
          return { ...item, _confidence: conf, _priority: priority };
        })
        .sort((a, b) => {
          const pA = a._priority === "High" ? 0 : 1;
          const pB = b._priority === "High" ? 0 : 1;
          if (pA !== pB) return pA - pB;
          return (a._confidence ?? 1) - (b._confidence ?? 1);
        })
        .slice(0, 4),
    [exceptions]
  );

  const totalCases = stats?.total ?? 0;
  const actionableCount = stats?.needs_attention ?? 0;
  const processingCount = stats?.processing ?? 0;
  const clearedCount = stats?.cleared ?? 0;
  const clearedRate = totalCases > 0 ? Math.round((clearedCount / totalCases) * 100) : 0;
  const avgConfidence = stats?.avg_confidence ?? null;
  const blockerStats = {
    missingPo: stats?.blockers?.missing_po ?? 0,
    lowConfidence: stats?.blockers?.low_confidence ?? 0,
    missingFields: stats?.blockers?.missing_fields ?? 0,
  };

  const agentCounts = {
    CLASSIFIER: totalCases,
    SCANNER: actionableCount,
    // FINANCE_RULES: blockerStats.lowConfidence + blockerStats.missingFields,
    VERIFIER: blockerStats.missingPo,
    SOURCE_CHECK: blockerStats.missingPo,
    RECONCILER: clearedCount,
  };

  const firstName = session?.name || session?.userId || "User";
  const orgName = (clientConfig?.name || "National Foods Limited").toUpperCase();
  const copy = APP_COPY.home;

  return (
    <main className="ap-control-tower">
      <header className="ap-page-header">
        <div className="ap-header-copy">
          <div className="ap-eyebrow">
            <span className="ap-live-dot" />
            {orgName}
            <span className="ap-eyebrow-divider">/</span>
            {copy.eyebrowPrefix}
          </div>
          <h1>{copy.title}</h1>
          <p>{copy.welcomePrefix}, {firstName}. {copy.subtitleSuffix}</p>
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

      <section className="ap-section">
        <div className="ap-kpi-grid">
          <button type="button" className="ap-kpi-card" onClick={() => navigate("/worklist")}>
            <div className="ap-kpi-top">
              <span className="ap-kpi-label">{copy.kpis.totalTitle}</span>
              <span className="ap-kpi-icon neutral">▤</span>
            </div>
            <strong className="ap-kpi-value">{loading ? "—" : totalCases}</strong>
            <span className="ap-kpi-footer">{copy.kpis.totalSub}</span>
          </button>

          <button type="button" className="ap-kpi-card" onClick={() => navigate("/approvals")}>
            <div className="ap-kpi-top">
              <span className="ap-kpi-label">{copy.kpis.attentionTitle}</span>
              <span className="ap-kpi-icon warning">!</span>
            </div>
            <strong className="ap-kpi-value warning-text">
              {loading ? "—" : actionableCount}
            </strong>
            <span className="ap-kpi-footer">{copy.kpis.attentionSub}</span>
          </button>

          <button type="button" className="ap-kpi-card" onClick={() => navigate("/worklist")}>
            <div className="ap-kpi-top">
              <span className="ap-kpi-label">{copy.kpis.processingTitle}</span>
              <span className="ap-kpi-icon info">◷</span>
            </div>
            <strong className="ap-kpi-value">{loading ? "—" : processingCount}</strong>
            <span className="ap-kpi-footer">{copy.kpis.processingSub}</span>
          </button>

          <button type="button" className="ap-kpi-card" onClick={() => navigate("/worklist?filter=cleared")}>
            <div className="ap-kpi-top">
              <span className="ap-kpi-label">{copy.kpis.clearedTitle}</span>
              <span className="ap-kpi-icon success">✓</span>
            </div>
            <strong className="ap-kpi-value success-text">
              {loading ? "—" : clearedCount}
            </strong>
            <span className="ap-kpi-footer">{clearedRate}% straight-through</span>
          </button>
        </div>
      </section>

      <section className="ap-performance-panel">
        <div className="ap-performance-main">
          <div className="ap-performance-heading">
            <div>
              <span className="ap-panel-eyebrow">{copy.performance.eyebrow}</span>
              <h2>{copy.performance.title}</h2>
              <p>{copy.performance.subtitle}</p>
            </div>
            <div className="ap-performance-number">
              <strong>{loading ? "—" : `${clearedRate}%`}</strong>
              <span>{copy.performance.clearedRate}</span>
            </div>
          </div>

          <div className="ap-progress-track">
            <div className="ap-progress-fill" style={{ width: `${loading ? 0 : clearedRate}%` }} />
          </div>

          <div className="ap-progress-footer">
            <span>{clearedCount} cleared</span>
            <span>{totalCases} total cases</span>
          </div>
        </div>

        <div className="ap-performance-divider" />

        <div className="ap-quality-metric">
          <span className="ap-panel-eyebrow">{copy.performance.qualityEyebrow}</span>
          <strong>{loading ? "—" : formatConfidence(avgConfidence)}</strong>
          <span>{copy.performance.avgConfidence}</span>
          <p>{copy.performance.thresholdNote}</p>
        </div>
      </section>

      <section className="ap-section">
        <div className="ap-section-heading">
          <div>
            <h2>{copy.pipeline.title}</h2>
            <p>{copy.pipeline.subtitle}</p>
          </div>

          <button type="button" className="ap-text-link" onClick={() => navigate("/worklist")}>
            {copy.pipeline.openQueue}
          </button>
        </div>

        <div className="ap-agent-workflow">
          {AGENTS.map((agent, index) => {
            const count = agentCounts[agent.key] ?? 0;
            const isFlagged =
              // ["SCANNER", "FINANCE_RULES", "VERIFIER", "SOURCE_CHECK"].includes(agent.key) &&
              ["SCANNER", "VERIFIER", "SOURCE_CHECK"].includes(agent.key) &&
              count > 0;

            return (
              <React.Fragment key={agent.key}>
                <button
                  type="button"
                  className={`ap-agent-node ${isFlagged ? "has-alerts" : ""}`}
                  onClick={() => navigate("/worklist")}
                  title={`${agent.label}: ${count} cases`}
                >
                  <div className="ap-agent-node-top">
                    <span className="ap-agent-number">{agent.number}</span>
                    <span className={`ap-agent-count ${isFlagged ? "has-alerts" : ""}`}>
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

      <section className="ap-bottom-grid">
        <div className="ap-panel ap-exceptions-panel">
          <div className="ap-panel-header">
            <div>
              <span className="ap-panel-eyebrow">{copy.exceptions.eyebrow}</span>
              <h2>{copy.exceptions.title}</h2>
              <p>{copy.exceptions.subtitle}</p>
            </div>
            <span className="ap-count-badge">{actionableCount}</span>
          </div>

          <div className="ap-exception-list">
            {loading ? (
              <div className="ap-empty-state">{APP_COPY.common.loading}</div>
            ) : topBlockers.length === 0 ? (
              <div className="ap-empty-state">
                <span className="ap-empty-icon">✓</span>
                <strong>{copy.exceptions.emptyTitle}</strong>
                <p>{copy.exceptions.emptyBody}</p>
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
                      <strong>{item.invoice_number || APP_COPY.common.unnumberedInvoice}</strong>
                      <span className={`ap-priority ${item._priority === "High" ? "high" : "medium"}`}>
                        {item._priority}
                      </span>
                    </div>
                    <span className="ap-exception-supplier">
                      {item.supplier_name || APP_COPY.common.unknownSupplier}
                    </span>
                    <span className="ap-exception-reason">{getExceptionReason(item)}</span>
                  </div>

                  <div className="ap-exception-right">
                    <strong>{formatAmount(item)}</strong>
                    <span>{formatConfidence(item._confidence)}</span>
                  </div>
                </button>
              ))
            )}
          </div>

          <button
            type="button"
            className="ap-panel-footer-link"
            onClick={() => navigate("/approvals")}
          >
            {copy.exceptions.viewAll}
          </button>
        </div>

        <div className="ap-panel ap-insights-panel">
          <div className="ap-panel-header">
            <div>
              <span className="ap-panel-eyebrow">{copy.blockers.eyebrow}</span>
              <h2>{copy.blockers.title}</h2>
              <p>{copy.blockers.subtitle}</p>
            </div>
          </div>

          <div className="ap-insight-row">
            <div className="ap-insight-icon burgundy">PO</div>
            <div className="ap-insight-copy">
              <strong>{copy.blockers.missingPoTitle}</strong>
              <span>{copy.blockers.missingPoSub}</span>
            </div>
            <strong className="ap-insight-value">{loading ? "—" : blockerStats.missingPo}</strong>
          </div>

          <div className="ap-insight-row">
            <div className="ap-insight-icon blue">%</div>
            <div className="ap-insight-copy">
              <strong>{copy.blockers.lowConfTitle}</strong>
              <span>{copy.blockers.lowConfSub}</span>
            </div>
            <strong className="ap-insight-value">{loading ? "—" : blockerStats.lowConfidence}</strong>
          </div>

          <div className="ap-insight-row">
            <div className="ap-insight-icon green">▤</div>
            <div className="ap-insight-copy">
              <strong>{copy.blockers.missingFieldsTitle}</strong>
              <span>{copy.blockers.missingFieldsSub}</span>
            </div>
            <strong className="ap-insight-value">{loading ? "—" : blockerStats.missingFields}</strong>
          </div>

          <button
            type="button"
            className="ap-sap-button"
            onClick={() => navigate("/worklist")}
          >
            {copy.blockers.goToQueue}
          </button>
        </div>
      </section>
    </main>
  );
}
