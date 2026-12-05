import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { apiBlob, apiJson, casePath } from "../lib/api";
import { canApprove, canProcess } from "../lib/config";
import { POLL_MS } from "../lib/constants";
import { mapAuditTrail } from "../lib/history";
import {
  buildPipeline,
  formatAmount,
  mapFields,
  normalizeAgentStep,
  permissionsFor,
  reviewReasons,
} from "../lib/pipeline";
import {
  AGENT_DISPLAY,
  FIELD_LABELS,
  formatDocumentType,
  formatOutcome,
  formatRuleTitle,
  formatStatus,
  humanizeCode,
  humanizeSummaryText,
  statusVariant,
} from "../constants/statuses";
import { APP_COPY } from "../locales/en";
import DecisionModal from "../components/DecisionModal";
import DecisionSuccess from "../components/DecisionSuccess";
import InvoicePdf from "../components/InvoicePdf";
import ExtractionPanels from "../components/ExtractionPanels";
import LifecycleRunway from "../components/LifecycleRunway";
import "../reference-portal.css";

// Steps of an agent that has not run yet.
function PendingSteps({ steps }) {
  return (
    <div className="nfl-findings-list">
      {(steps || []).map((s) => (
        <div key={s.code} className="nfl-finding-card">
          <div className="nfl-finding-head">
            <span className="nfl-finding-title">{s.label}</span>
            <span className="nfl-rule-badge">{s.status === "SKIPPED" ? "Skipped" : "Pending"}</span>
          </div>
          <div className="nfl-finding-reason">{s.reason}</div>
        </div>
      ))}
    </div>
  );
}

function AgentIcon({ agentKey, className = "" }) {
  switch (agentKey) {
    case "CLASSIFIER":
      return (
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
          <polyline points="14 2 14 8 20 8"></polyline>
          <line x1="16" y1="13" x2="8" y2="13"></line>
          <line x1="16" y1="17" x2="8" y2="17"></line>
          <polyline points="10 9 9 9 8 9"></polyline>
        </svg>
      );
    case "SCANNER":
      return (
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
          <path d="M3 7V5a2 2 0 0 1 2-2h2"></path>
          <path d="M17 3h2a2 2 0 0 1 2 2v2"></path>
          <path d="M21 17v2a2 2 0 0 1-2 2h-2"></path>
          <path d="M7 21H5a2 2 0 0 1-2-2v-2"></path>
          <line x1="7" y1="12" x2="17" y2="12"></line>
        </svg>
      );
    // case "FINANCE_RULES":
    //   return (
    //     <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
    //       <path d="M12 2v20"></path>
    //       <path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"></path>
    //     </svg>
    //   );
    case "VERIFIER":
      return (
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
          <ellipse cx="12" cy="5" rx="9" ry="3"></ellipse>
          <path d="M21 12c0 1.66-4 3-9 3s-9-1.34-9-3"></path>
          <path d="M3 5v14c0 1.66 4 3 9 3s9-1.34 9-3V5"></path>
        </svg>
      );
    case "SOURCE_CHECK":
      return (
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path>
        </svg>
      );
    case "RECONCILER":
      return (
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
          <path d="M16 3h5v5"></path>
          <path d="M4 20L21 3"></path>
          <path d="M21 16v5h-5"></path>
          <path d="M15 15l6 6"></path>
          <path d="M4 4l5 5"></path>
        </svg>
      );
    default:
      return (
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
          <circle cx="12" cy="12" r="10"></circle>
          <polyline points="12 6 12 12 14 14"></polyline>
        </svg>
      );
  }
}

export default function Review({ session, clientConfig, showToast }) {
  const { caseId } = useParams();
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const rawBack = searchParams.get("back") || "";
  const backPath = rawBack.startsWith("/") && !rawBack.startsWith("//") ? rawBack : "/worklist";
  const backLabel = searchParams.get("backLabel") || APP_COPY.review.backLabel;

  const [row, setRow] = useState(null);
  const [fields, setFields] = useState([]);
  const [historyItems, setHistoryItems] = useState([]);
  const [pdfUrl, setPdfUrl] = useState("");
  const [pdfError, setPdfError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [modal, setModal] = useState(null);
  const [decisionDone, setDecisionDone] = useState(null);

  const [showSourcesModal, setShowSourcesModal] = useState(false);
  const [showSourcesMeta, setShowSourcesMeta] = useState(true);
  const [showPoModal, setShowPoModal] = useState(false);
  const [showMatchingModal, setShowMatchingModal] = useState(false);
  const [showFieldsModal, setShowFieldsModal] = useState(false);
  const [expandedAgents, setExpandedAgents] = useState({});
  const [barPinned, setBarPinned] = useState(false);

  function toggleAgent(key, defaultState = false) {
    setExpandedAgents((prev) => {
      const current = prev[key] !== undefined ? prev[key] : defaultState;
      return { ...prev, [key]: !current };
    });
  }

  useEffect(() => {
    if (!showSourcesModal) return undefined;
    const onKey = (e) => {
      if (e.key === "Escape") setShowSourcesModal(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [showSourcesModal]);

  const pdfUrlRef = useRef("");

  const load = useCallback(async () => {
    if (!caseId) return null;
    try {
      const [data, histData] = await Promise.all([
        apiJson("GET", casePath(caseId)),
        apiJson("GET", `${casePath(caseId)}/history`).catch(() => null),
      ]);
      setRow(data);
      setFields(mapFields(data));
      if (histData) setHistoryItems(mapAuditTrail(histData));
      setError("");
      return data;
    } catch (err) {
      setError(err.message);
      return null;
    }
  }, [caseId]);

  useEffect(() => {
    let alive = true;

    async function boot() {
      const data = await load();
      if (!alive || !data) return;

      try {
        const blob = await apiBlob(`${casePath(caseId)}/document`);
        if (!alive) return;
        const bytes = await blob.arrayBuffer();
        if (!alive) return;
        const pdfBlob = new Blob([bytes], { type: "application/pdf" });
        if (pdfUrlRef.current) URL.revokeObjectURL(pdfUrlRef.current);
        const url = URL.createObjectURL(pdfBlob);
        pdfUrlRef.current = url;
        setPdfUrl(url);
        setPdfError("");
      } catch (err) {
        if (!alive) return;
        setPdfUrl("");
        setPdfError(err?.message || "Document unavailable");
      }
    }

    boot();

    return () => {
      alive = false;
      if (pdfUrlRef.current) {
        URL.revokeObjectURL(pdfUrlRef.current);
        pdfUrlRef.current = "";
      }
    };
  }, [caseId, load]);

  const perms = useMemo(
    () =>
      row
        ? permissionsFor(row, canProcess(session), canApprove(session), session?.userId || "")
        : {},
    [row, session]
  );

  useEffect(() => {
    if (!row || !perms.isProcessing) return undefined;
    const timer = setTimeout(() => {
      if (document.visibilityState === "visible") load();
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [row, perms.isProcessing, load]);

  useMemo(() => (row ? buildPipeline(row) : []), [row]);
  const reasons = row ? reviewReasons(row) : [];

  const poSourceNote =
    row?.fields?.po_source === "SAP" ? " (from SAP, not on the invoice)" : "";

  const title = row?.invoice_number || row?.file_name || (caseId ? `Case ${caseId.slice(0, 8)}` : "Case");
  const supplier = row?.supplier_name || APP_COPY.common.unknownSupplier;
  const currency = row?.currency || "";
  const formattedAmount = formatAmount(row);

  const displayedTrace = useMemo(() => {
    const trace = row?.validation?.agent_trace;
    return Array.isArray(trace) ? trace : [];
  }, [row?.validation?.agent_trace]);

  const matchedLines = useMemo(() => {
    const verifierStep = displayedTrace.find((t) => t.agent === "VERIFIER");
    const lineMatchingStep = (
      verifierStep?.details?.steps ||
      row?.validation?.verifier_matching?.steps ||
      row?.validation?.matching?.steps ||
      []
    ).find((s) => String(s.code || s.step || "").toLowerCase() === "line_matching");
    if (Array.isArray(lineMatchingStep?.details?.lines) && lineMatchingStep.details.lines.length > 0) {
      return lineMatchingStep.details.lines;
    }
    if (Array.isArray(row?.fields?.line_items) && row.fields.line_items.length > 0) {
      return row.fields.line_items.map((it, i) => ({
        invoice_line: i + 1,
        description: it.description || `Item ${i + 1}`,
        amount: it.total_amount ?? it.net_amount ?? it.unit_price,
        po_item: "",
        service_line: "",
        po_amount: null,
        matched_by: "Not matched to PO",
        result: "UNKNOWN",
      }));
    }
    return [];
  }, [displayedTrace, row]);

  const agentFlowDuration = useMemo(() => {
    const totalMs =
      row?.validation?.agent_flow_duration_ms ||
      displayedTrace.reduce((acc, t) => acc + (t.duration_ms || 0), 0);
    if (!totalMs) return "";
    return totalMs < 1000 ? `${totalMs}ms` : `${(totalMs / 1000).toFixed(1)}s`;
  }, [row, displayedTrace]);

  async function onModalSubmit(text) {
    const current = modal;
    setModal(null);
    setBusy(true);
    try {
      if (current.kind === "fields") {
        await apiJson("PATCH", `${casePath(caseId)}/fields`, {
          fields: current.payload,
          comment: text,
        });
        showToast?.("Fields updated and checks re-evaluated");
        await load();
      } else if (current.kind.startsWith("processor_")) {
        const action = current.kind.replace("processor_", "");
        await apiJson("POST", `${casePath(caseId)}/processor/${action}`, {
          comment: text,
        });
        showToast?.(
          action === "review"
            ? "Marked reviewed — ready for approval"
            : action === "flag"
              ? "Exception flagged for review"
              : "Extraction re-queued"
        );
        await load();
      } else {
        // Real AP Core endpoints: /approve, /return, /reject
        const res = await apiJson("POST", `${casePath(caseId)}/${current.kind}`, {
          comment: text,
        });
        const firstApproval = res?.stage === "FIRST_APPROVAL";
        setDecisionDone({
          action: current.kind,
          status: res?.status,
          title: firstApproval
            ? "First Approval Given"
            : current.kind === "approve"
              ? "Invoice Approved"
              : current.kind === "return"
                ? "Invoice Sent Back"
                : "Invoice Rejected",
          message: firstApproval
            ? "The PO checks are now running."
            : current.kind === "approve"
              ? "Decision recorded and queued for SAP posting."
              : current.kind === "return"
                ? "Invoice returned to Processor for correction."
                : "Invoice rejected and closed.",
        });
        showToast?.(
          firstApproval
            ? "First approval recorded"
            : `Invoice ${current.kind === "return" ? "sent back" : `${current.kind}d`}`
        );
        await load();
      }
    } catch (err) {
      setError(err.message || "Action failed");
      showToast?.(err.message || "Action failed");
    } finally {
      setBusy(false);
    }
  }

  function handleSaveFields() {
    const changes = {};
    fields.forEach((f) => {
      const val = String(f.value || "").trim();
      if (val !== f.original) changes[f.key] = val;
    });
    if (!Object.keys(changes).length) {
      showToast?.("No changes to save");
      return;
    }
    setModal({
      kind: "fields",
      title: "Save Corrections",
      label: "What did you correct and why?",
      placeholder: "e.g. Verified quantity and total against PDF invoice",
      submitText: "Save Corrections",
      minLength: 0,
      payload: changes,
    });
    setShowFieldsModal(false);
  }

  const suiteBadgeLabel = `${clientConfig?.branding?.appTitle || "AP"} Suite`;
  const statusLabel = formatStatus(row?.status);
  const pillTone = statusVariant(row?.status);
  const poStatusCheck = row?.validation?.verifier_matching?.match_status || row?.validation?.checks?.po;

  return (
    <div className="ref-case-page">
      <nav className="ref-crumb-bar" aria-label="Breadcrumb">
        <Link to={backPath} className="ref-crumb-back">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="15 18 9 12 15 6"></polyline>
          </svg>
          {backLabel}
        </Link>
        <span className="ref-crumb-sep">/</span>
        <span className="ref-crumb-current">{title}</span>
      </nav>

      {error && <div className="ref-error-banner">{error}</div>}

      <section className="ref-case-header-card">
        <div className="ref-case-header-top">
          <div>
            <div className="ref-case-title-row">
              <h1 className="ref-case-title">{supplier}</h1>
              <span className={`ref-quiet-pill ${pillTone === "warning" || pillTone === "danger" ? "amber" : ""}`}>
                <i></i>
                {statusLabel}
              </span>
            </div>
            <div className="ref-case-ref-info">
              {title}
              {row?.created_by ? ` · Submitted by ${row.created_by}` : ""}
              {row?.po_number ? ` · PO ${row.po_number}${poSourceNote}` : ""}
            </div>
          </div>

          <div className="ref-case-amount-block">
            <div className="ref-case-amount">{formattedAmount}</div>
          </div>
        </div>

        {perms.isProcessing && (
          <div className="ref-live-processing-banner">
            <div className="ref-live-processing-row">
              <div className="ref-live-processing-left">
                <div className="ref-live-processing-spinner"></div>
                <div className="ref-live-processing-text">
                  <strong>Agents Active:</strong> Classifier, Extraction Scanner, and SAP Verifier are evaluating this document...
                </div>
              </div>
              <span className="ref-case-agent-pill working">
                <i></i>Live Runway
              </span>
            </div>
            <div className="ref-live-progress-track">
              <div className="ref-live-progress-fill"></div>
            </div>
          </div>
        )}

        <LifecycleRunway
          row={row}
          statusLabel={statusLabel}
          agentFlowDuration={agentFlowDuration}
          reasons={reasons}
          isProcessing={perms.isProcessing}
        />
      </section>

      <section className="nfl-agent-suite-card">
        <div className="nfl-agent-suite-head">
          <div className="nfl-agent-suite-title-group">
            <span className="nfl-agent-suite-badge">{suiteBadgeLabel}</span>
            <h2 className="nfl-agent-suite-title">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" style={{ color: "var(--nfl-red, #c8102e)" }}>
                <circle cx="12" cy="12" r="10"></circle>
                <path d="M12 6v6l4 2"></path>
              </svg>
              {APP_COPY.review.suiteTitle}
            </h2>
            <span className="nfl-agent-suite-sub">{APP_COPY.review.suiteSubtitle}</span>
          </div>

          <div className="nfl-agent-suite-actions">
            {agentFlowDuration && (
              <span className="nfl-agent-suite-runtime">
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
                  <circle cx="12" cy="12" r="10"></circle>
                  <polyline points="12 6 12 12 16 14"></polyline>
                </svg>
                Total Run: {agentFlowDuration}
              </span>
            )}
            <button
              type="button"
              className="ref-source-chip-btn"
              onClick={() => setShowSourcesModal(true)}
            >
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                <polyline points="14 2 14 8 20 8"></polyline>
                <line x1="16" y1="13" x2="8" y2="13"></line>
                <line x1="16" y1="17" x2="8" y2="17"></line>
              </svg>
              <span>{APP_COPY.review.viewSources}</span>
            </button>
          </div>
        </div>

        {displayedTrace.length === 0 ? (
          <div className="nfl-agent-deck">
            <div className="nfl-agent-summary-box">
              <span>{row?.review_reason || APP_COPY.review.noAgentTrace}</span>
            </div>
          </div>
        ) : (
          <>
            <div className="nfl-pipeline-ribbon">
              {displayedTrace.map((step, idx) => {
                const norm = normalizeAgentStep(step);
                const agentKey = norm.agentKey || `AGENT_${idx}`;
                const meta = AGENT_DISPLAY[agentKey] || { label: humanizeCode(step.agent) };
                const isExpanded = expandedAgents[agentKey] !== undefined ? expandedAgents[agentKey] : true;

                return (
                  <button
                    key={agentKey + idx}
                    type="button"
                    className={`nfl-ribbon-stage ${isExpanded ? "active" : ""}`}
                    onClick={() => toggleAgent(agentKey, isExpanded)}
                  >
                    <div className="nfl-ribbon-stage-left">
                      <span className="nfl-ribbon-num">STAGE 0{idx + 1}</span>
                      <span className="nfl-ribbon-name">{meta.label}</span>
                    </div>
                    <span className={`nfl-ribbon-dot ${norm.statusKey}`}></span>
                  </button>
                );
              })}
            </div>

            <div className="nfl-agent-deck">
              {displayedTrace.map((step, idx) => {
                const norm = normalizeAgentStep(step);
                const agentKey = norm.agentKey || `AGENT_${idx}`;
                const meta = AGENT_DISPLAY[agentKey] || {
                  label: humanizeCode(step.agent) || `Agent ${idx + 1}`,
                  role: "AP Pipeline Agent",
                };

                const { statusKey, statusLabel } = norm;

                const isExpanded = expandedAgents[agentKey] !== undefined ? expandedAgents[agentKey] : true;
                const durationSec =
                  step.duration_ms > 0
                    ? step.duration_ms < 1000
                      ? `${step.duration_ms}ms`
                      : `${(step.duration_ms / 1000).toFixed(1)}s`
                    : "";

                return (
                  <div key={agentKey + idx} className={`nfl-agent-card ${isExpanded ? "expanded" : "collapsed"} status-${statusKey}`}>
                    <div
                      className="nfl-agent-card-header"
                      onClick={() => toggleAgent(agentKey, isExpanded)}
                    >
                      <div className="nfl-agent-card-left">
                        <div className={`nfl-agent-icon-box ${statusKey}`}>
                          <AgentIcon agentKey={agentKey} />
                        </div>
                        <div className="nfl-agent-card-titles">
                          <div className="nfl-agent-card-name-row">
                            <span className="nfl-agent-index-chip">AGENT 0{idx + 1}</span>
                            <h3 className="nfl-agent-card-name">{meta.label}</h3>
                          </div>
                          <div className="nfl-agent-card-role">{meta.role}</div>
                        </div>
                      </div>

                      <div className="nfl-agent-card-right">
                        {durationSec && <span className="nfl-agent-latency-chip">{durationSec}</span>}
                        <span className={`nfl-agent-status-badge ${statusKey}`}>
                          <span className={`nfl-ribbon-dot ${statusKey}`}></span>
                          {statusLabel}
                        </span>
                        <button type="button" className="nfl-agent-toggle-icon" aria-label="Toggle agent details">
                          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" style={{ transform: isExpanded ? "rotate(90deg)" : "none", transition: "transform 0.2s" }}>
                            <polyline points="9 6 15 12 9 18"></polyline>
                          </svg>
                        </button>
                      </div>
                    </div>

                    {isExpanded && (
                      <div className="nfl-agent-card-body">
                        {norm.summary && (
                          <div className="nfl-agent-summary-box">
                            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                              <circle cx="12" cy="12" r="10"></circle>
                              <line x1="12" y1="16" x2="12" y2="12"></line>
                              <line x1="12" y1="8" x2="12.01" y2="8"></line>
                            </svg>
                            <span>{humanizeSummaryText(norm.summary)}</span>
                          </div>
                        )}

                        {agentKey === "CLASSIFIER" && step.status !== "pending" && !step.details?.placeholder && (() => {
                          const docType = formatDocumentType(
                            step.details?.document_type || row?.document_type || row?.fields?.document_type || "invoice"
                          );
                          const conf = step.details?.confidence ?? row?.validation?.ai_core?.confidence;
                          const confPercent = typeof conf === "number" ? Math.round(conf * 100) : null;
                          const totalPages = row?.validation?.ai_core?._total_pages || 1;

                          return (
                            <div className="nfl-classifier-stats">
                              <div className="nfl-classifier-stat-box">
                                <div className="nfl-stat-label">Document Type</div>
                                <div className="nfl-stat-val">{docType}</div>
                              </div>
                              <div className="nfl-classifier-stat-box">
                                <div className="nfl-stat-label">AI Classification Confidence</div>
                                <div className="nfl-stat-val">{confPercent != null ? `${confPercent}%` : "Not scored"}</div>
                                {confPercent != null && (
                                  <div className="nfl-confidence-meter">
                                    <div className="nfl-meter-track">
                                      <div className="nfl-meter-fill" style={{ width: `${confPercent}%` }}></div>
                                    </div>
                                  </div>
                                )}
                              </div>
                              <div className="nfl-classifier-stat-box">
                                <div className="nfl-stat-label">Document Ingestion</div>
                                <div className="nfl-stat-val">{totalPages} {totalPages === 1 ? "Page" : "Pages"} · {row?.file_name || "Document"}</div>
                              </div>
                            </div>
                          );
                        })()}

                        {agentKey === "SCANNER" && step.status !== "pending" && !step.details?.placeholder && (
                          <div style={{ marginTop: "1rem" }}>
                            <ExtractionPanels row={row} steps={step.steps || step.details?.steps || []} onViewDocument={() => setShowSourcesModal(true)} />
                            {norm.subSteps.length > 0 && (
                              <div className="nfl-substep-strip">
                                {norm.subSteps.map((sub, sIdx) => {
                                  const out = formatOutcome(sub.status);
                                  return (
                                    <span key={sub.rawCode || sIdx} className="nfl-substep-chip" title={sub.message}>
                                      <span>{sub.label || humanizeCode(sub.rawCode)}</span>
                                      <span className={`nfl-rule-badge ${out.badge}`}>{out.label}</span>
                                    </span>
                                  );
                                })}
                              </div>
                            )}
                          </div>
                        )}

                        {/* {agentKey === "FINANCE_RULES" && Array.isArray(step.details?.rules) && step.details.rules.length > 0 && (
                          <table className="nfl-rules-table">
                            <thead>
                              <tr>
                                <th>Compliance Rule</th>
                                <th>Policy Description</th>
                                <th>Observed Value</th>
                                <th style={{ textAlign: "right" }}>Outcome</th>
                              </tr>
                            </thead>
                            <tbody>
                              {step.details.rules.map((rule, rIdx) => {
                                const out = formatOutcome(rule.outcome);
                                return (
                                  <tr key={rule.rule_id || rIdx}>
                                    <td style={{ fontWeight: 600 }}>{formatRuleTitle(rule.rule_id)}</td>
                                    <td style={{ color: "#475569" }}>{humanizeSummaryText(rule.description)}</td>
                                    <td>
                                      <span className={`nfl-observed-pill ${out.badge === "warning" ? "warning" : ""}`}>
                                        {rule.observed == null
                                          ? "—"
                                          : typeof rule.observed === "string"
                                            ? humanizeSummaryText(rule.observed)
                                            : String(rule.observed)}
                                      </span>
                                    </td>
                                    <td style={{ textAlign: "right" }}>
                                      <span className={`nfl-rule-badge ${out.badge}`}>
                                        {out.badge === "pass" ? "✓ " : out.badge === "warning" ? "! " : "✕ "}
                                        {out.label}
                                      </span>
                                    </td>
                                  </tr>
                                );
                              })}
                            </tbody>
                          </table>
                        )} */}

                        {agentKey === "VERIFIER" && (() => {
                          const legacySteps =
                            row?.validation?.verifier_matching?.steps ||
                            row?.validation?.matching?.steps ||
                            [];
                          const verifierSteps = norm.subSteps.length > 0
                            ? norm.subSteps
                            : legacySteps.map((s) => ({
                              key: String(s?.step || s?.code || "").toLowerCase(),
                              rawCode: s?.step || s?.code || "",
                              label: s?.label || "",
                              status: s?.status || s?.outcome || "UNKNOWN",
                              outcome: s?.outcome || s?.status || "UNKNOWN",
                              message: s?.message || s?.reason || "",
                              issues: Array.isArray(s?.issues) ? s.issues : [],
                              details: s?.details || s?.detail || {},
                              success: s?.success,
                            }));
                          const checks =
                            norm.checks ||
                            row?.validation?.verifier_matching?.checks ||
                            row?.validation?.checks ||
                            {};
                          const hasChecks = checks && typeof checks === "object" && Object.keys(checks).length > 0;

                          return (
                            <div style={{ marginTop: "1rem" }}>
                              {hasChecks && (
                                <div className="nfl-pillars-grid">
                                  {Object.entries(checks).map(([chkKey, chkVal]) => {
                                    const rawVal = typeof chkVal === "object" && chkVal !== null ? chkVal.status : chkVal;
                                    const out = formatOutcome(rawVal);
                                    return (
                                      <div key={chkKey} className="nfl-pillar-card">
                                        <div className="nfl-stat-label">{humanizeCode(chkKey)}</div>
                                        <span className={`nfl-rule-badge ${out.badge}`}>
                                          {out.badge === "pass" ? "✓ " : out.badge === "warning" ? "! " : "✕ "}
                                          {out.label}
                                        </span>
                                      </div>
                                    );
                                  })}
                                </div>
                              )}

                              {verifierSteps.length > 0 ? (
                                <div className="nfl-verifier-steps-deck">
                                  {verifierSteps.map((vStep, sIdx) => {
                                    const badgeSource =
                                      vStep.outcome && vStep.outcome !== "UNKNOWN" && vStep.status === "WAITING"
                                        ? vStep.outcome
                                        : vStep.status;
                                    const out = formatOutcome(badgeSource);
                                    const statusClass =
                                      vStep.status === "PASS" || vStep.status === "SUCCESS" || vStep.success === true
                                        ? "pass"
                                        : vStep.status === "NOT_IMPLEMENTED" || vStep.outcome === "NOT_RUN"
                                          ? "not_implemented"
                                          : vStep.status === "FAIL" || vStep.status === "FAILED"
                                            ? "fail"
                                            : "unknown";
                                    const linesCount = vStep.details?.lines?.length;
                                    const sesSheet = vStep.details?.sheets?.[0];
                                    const isPoStep = vStep.key === "po_lookup";
                                    const isLineStep = vStep.key === "line_matching" || vStep.key === "line_match";

                                    return (
                                      <div key={vStep.rawCode || sIdx} className={`nfl-vstep-card status-${statusClass}`}>
                                        <div className="nfl-vstep-left">
                                          <div className={`nfl-vstep-indicator ${statusClass}`}>
                                            {statusClass === "pass" ? "✓" : statusClass === "unknown" ? "!" : statusClass === "not_implemented" ? "—" : "✕"}
                                          </div>
                                          <div className="nfl-vstep-content">
                                            <div className="nfl-vstep-header-line">
                                              <span className="nfl-vstep-name">{vStep.label || humanizeCode(vStep.rawCode)}</span>
                                              <span className={`nfl-rule-badge ${out.badge}`}>
                                                {out.label}
                                              </span>
                                              {sesSheet && (
                                                <span className="nfl-vstep-ses-pill">
                                                  SES #{sesSheet.number} (Status {sesSheet.approval_status})
                                                </span>
                                              )}
                                              {linesCount > 0 && (
                                                <span className="nfl-vstep-ses-pill nfl-vstep-lines-pill">
                                                  {linesCount} Line{linesCount > 1 ? "s" : ""} Matched
                                                </span>
                                              )}
                                            </div>
                                            <div className="nfl-vstep-msg">{humanizeSummaryText(vStep.message)}</div>
                                            {vStep.issues?.length > 0 && (
                                              <div className="nfl-vstep-issues">
                                                {vStep.issues.map((iss, iIdx) => (
                                                  <div key={iss.code || iIdx} className="nfl-vstep-issue-line">
                                                    • {humanizeSummaryText(iss.message || iss.code)}
                                                  </div>
                                                ))}
                                              </div>
                                            )}
                                          </div>
                                        </div>

                                        <div className="nfl-vstep-right">
                                          {isPoStep && row?.po_number && (
                                            <button
                                              type="button"
                                              className="nfl-vstep-btn"
                                              onClick={(e) => {
                                                e.stopPropagation();
                                                setShowPoModal(true);
                                              }}
                                            >
                                              View PO in SAP ›
                                            </button>
                                          )}
                                          {isLineStep && (
                                            <button
                                              type="button"
                                              className="nfl-vstep-btn"
                                              onClick={(e) => {
                                                e.stopPropagation();
                                                setShowMatchingModal(true);
                                              }}
                                            >
                                              View Line Matching ›
                                            </button>
                                          )}
                                        </div>
                                      </div>
                                    );
                                  })}
                                </div>
                              ) : (
                                <div className="nfl-agent-summary-box">
                                  <span>No granular verification checks returned from SAP OData engine.</span>
                                </div>
                              )}
                            </div>
                          );
                        })()}

                        {(step.status === "pending" || step.details?.placeholder) && (
                          <PendingSteps steps={step.details?.steps} />
                        )}

                        {agentKey === "SOURCE_CHECK" && step.status !== "pending" && !step.details?.placeholder && (() => {
                          const verdict = row?.validation?.source_verdict;
                          const comparisons = verdict?.comparisons || [];
                          const fallbackOutcome = formatOutcome(step.details?.verdict || "UNKNOWN");

                          return (
                            <div className="nfl-findings-list">
                              {comparisons.length > 0 ? (
                                comparisons.map((c, cIdx) => {
                                  const out = formatOutcome(c.result);
                                  return (
                                    <div key={cIdx} className="nfl-finding-card">
                                      <div className="nfl-finding-head">
                                        <span className="nfl-finding-title">
                                          {c.label || humanizeCode(c.check)} {c.sap_table ? `(SAP: ${c.sap_table})` : ""}
                                        </span>
                                        <span className={`nfl-rule-badge ${out.badge}`}>
                                          {out.label}
                                        </span>
                                      </div>
                                      <div className="nfl-finding-reason">{humanizeSummaryText(c.message)}</div>
                                    </div>
                                  );
                                })
                              ) : (
                                <div className="nfl-finding-card">
                                  <div className="nfl-finding-head">
                                    <span className="nfl-finding-title">SAP Master Data Audit</span>
                                    <span className={`nfl-rule-badge ${fallbackOutcome.badge}`}>
                                      {fallbackOutcome.label}
                                    </span>
                                  </div>
                                  <div className="nfl-finding-reason">
                                    {humanizeSummaryText(step.summary) || "Source cross-verification completed against SAP master tables."}
                                  </div>
                                </div>
                              )}
                            </div>
                          );
                        })()}

                        {agentKey === "RECONCILER" && step.status !== "pending" && !step.details?.placeholder && (() => {
                          const investigation = row?.validation?.investigation;
                          const findings = investigation?.findings || [];
                          const followUpActions = investigation?.follow_up_actions || [];

                          return (
                            <div>
                              {findings.length > 0 && (
                                <div className="nfl-findings-list">
                                  {findings.map((f, fIdx) => {
                                    const out = formatOutcome(f.outcome);
                                    const fieldName = f.field ? FIELD_LABELS[f.field] || humanizeCode(f.field) : "";
                                    const baseTitle = f.label || humanizeCode(f.code);
                                    const titleText = fieldName ? `${baseTitle}: ${fieldName}` : baseTitle;
                                    const reasonText =
                                      humanizeSummaryText(f.reason) ||
                                      (fieldName ? `Required field "${fieldName}" is missing or could not be verified.` : "");
                                    return (
                                      <div key={fIdx} className="nfl-finding-card">
                                        <div className="nfl-finding-head">
                                          <span className="nfl-finding-title">{titleText}</span>
                                          <span className={`nfl-rule-badge ${out.badge}`}>
                                            {out.label}
                                          </span>
                                        </div>
                                        {reasonText && (
                                          <div className="nfl-finding-reason">{reasonText}</div>
                                        )}
                                      </div>
                                    );
                                  })}
                                </div>
                              )}

                              {followUpActions.length > 0 && (
                                <div className="nfl-actions-row">
                                  <span className="nfl-actions-label">Recommended Resolution:</span>
                                  {followUpActions.map((act, aIdx) => {
                                    const rawTarget = Array.isArray(act.for)
                                      ? act.for.map((item) => FIELD_LABELS[item] || humanizeCode(item)).join(", ")
                                      : act.for
                                        ? FIELD_LABELS[act.for] || humanizeCode(act.for)
                                        : "";
                                    const baseLabel = act.label || humanizeCode(act.action || "Review");
                                    const isDuplicateLabel =
                                      act.label &&
                                      followUpActions.filter((other) => other.label === act.label).length > 1;
                                    const isFieldTarget = typeof act.for === "string" && Boolean(FIELD_LABELS[act.for]);
                                    const shouldAppendTarget =
                                      (!act.label || isDuplicateLabel || isFieldTarget) &&
                                      rawTarget &&
                                      !baseLabel.toLowerCase().includes(rawTarget.toLowerCase());
                                    const actionText = shouldAppendTarget
                                      ? `${baseLabel}: ${rawTarget}`
                                      : baseLabel;
                                    return (
                                      <span key={aIdx} className="nfl-action-chip">
                                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                                          <polyline points="9 18 15 12 9 6"></polyline>
                                        </svg>
                                        {actionText}
                                      </span>
                                    );
                                  })}
                                </div>
                              )}
                            </div>
                          );
                        })()}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </>
        )}
      </section>

      {historyItems.length > 0 && (
        <section className="nfl-agent-suite-card nfl-history-card">
          <div className="nfl-agent-suite-head">
            <div className="nfl-agent-suite-title-group">
              <h2 className="nfl-agent-suite-title">{APP_COPY.review.auditTitle}</h2>
              <span className="nfl-agent-suite-sub">
                Immutable event timeline for uploads, extractions, field corrections, and decisions
              </span>
            </div>
          </div>
          <div className="nfl-history-list">
            {historyItems.map((evt) => (
              <div key={evt.id} className="nfl-history-row">
                <div className="nfl-history-main">
                  <strong>{evt.title}</strong>
                  <span>{evt.description}</span>
                </div>
                <span className="nfl-history-meta">{evt.meta}</span>
              </div>
            ))}
          </div>
        </section>
      )}

      <footer className={`ref-decision-bar ${barPinned ? "is-pinned" : ""}`}>
        <div className="ref-decision-info">
          <div className="ref-decision-role-wrap">
            <span>Role:</span>
            <span className="ref-decision-role-badge">
              {session?.roleLabel || formatStatus(session?.role) || "User"}
            </span>
          </div>
          <span className="ref-decision-sep">|</span>
          <div className={`ref-decision-status-text ${reasons.length > 0 ? "has-attention" : ""}`}>
            {reasons.length > 0 && <span className="ref-decision-pulse-dot" />}
            <span>
              {reasons.length > 0 ? `${reasons.length} check${reasons.length > 1 ? "s" : ""} need attention` : statusLabel}
            </span>
          </div>
        </div>

        <div className="ref-decision-btns">
          {perms.canEdit && (
            <button
              type="button"
              className="ref-btn-edit"
              disabled={busy}
              onClick={() => setShowFieldsModal(true)}
            >
              {APP_COPY.review.actions.editFields} ({fields.length})
            </button>
          )}

          {perms.canRerun && (
            <button
              type="button"
              className="ref-btn-edit"
              disabled={busy}
              onClick={() =>
                setModal({
                  kind: "processor_rerun",
                  title: "Re-run Automated Processing",
                  label: "Why are you re-running extraction and validation?",
                  placeholder: "e.g. Re-verify updated SAP PO data",
                  submitText: "Re-run Agents",
                  minLength: 0,
                })
              }
            >
              {APP_COPY.review.actions.rerun}
            </button>
          )}

          {perms.canMarkReviewed && (
            <>
              <button
                type="button"
                className="ref-btn-return"
                disabled={busy}
                onClick={() =>
                  setModal({
                    kind: "processor_flag",
                    title: "Flag Discrepancy",
                    label: "Describe the discrepancy",
                    placeholder: "e.g. Bank details or supplier VAT mismatch on PDF",
                    submitText: "Flag Issue",
                    minLength: 3,
                  })
                }
              >
                {APP_COPY.review.actions.flagIssue}
              </button>

              <button
                type="button"
                className="ref-btn-approve"
                disabled={busy || reasons.length > 0}
                title={reasons.length > 0 ? "Resolve exceptions before marking reviewed" : "Submit for independent approval"}
                onClick={() =>
                  setModal({
                    kind: "processor_review",
                    title: "Submit for Independent Approval",
                    label: "Review note (optional)",
                    placeholder: "e.g. Verified fields and line totals against PDF",
                    submitText: "Mark Reviewed",
                    minLength: 0,
                  })
                }
              >
                {APP_COPY.review.actions.markReviewed}
              </button>
            </>
          )}

          {perms.canDecide && (
            <>
              <button
                type="button"
                className="ref-btn-return"
                disabled={busy}
                onClick={() =>
                  setModal({
                    kind: "return",
                    title: "Send Back Invoice",
                    label: "Reason for sending back",
                    placeholder: "e.g. Missing PO reference or amount correction needed",
                    submitText: "Send Back",
                    minLength: 3,
                  })
                }
              >
                {APP_COPY.review.actions.sendBack}
              </button>

              <button
                type="button"
                className="ref-btn-reject"
                disabled={busy}
                onClick={() =>
                  setModal({
                    kind: "reject",
                    title: "Reject Invoice",
                    label: "Why is this invoice rejected?",
                    placeholder: "e.g. Duplicate submission or invalid vendor invoice",
                    submitText: "Reject",
                    minLength: 3,
                  })
                }
              >
                {APP_COPY.review.actions.reject}
              </button>

              {perms.canApprove && (
                <button
                  type="button"
                  className="ref-btn-approve"
                  disabled={busy}
                  onClick={() =>
                    setModal({
                      kind: "approve",
                      title: "Approve Invoice",
                      label: "Approval comment",
                      placeholder: "Add an approval note for the audit trail",
                      submitText: "Approve Invoice",
                      minLength: 0,
                    })
                  }
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                    <polyline points="20 6 9 17 4 12"></polyline>
                  </svg>
                  {APP_COPY.review.actions.approve}
                </button>
              )}
            </>
          )}

          <button
            type="button"
            className={`ref-pin-toggle-btn ${barPinned ? "active" : ""}`}
            aria-pressed={barPinned}
            title={barPinned ? "Unpin bar to keep it at the bottom of the page" : "Pin bar so it floats while scrolling"}
            onClick={() => setBarPinned((prev) => !prev)}
          >
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M12 17v5"></path>
              <path d="M9 10.76a2 2 0 0 1-1.11 1.79l-1.78.9A2 2 0 0 0 5 15.24V16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1v-.76a2 2 0 0 0-1.11-1.79l-1.78-.9A2 2 0 0 1 15 10.76V7a1 1 0 0 1 1-1 2 2 0 0 0 0-4H8a2 2 0 0 0 0 4 1 1 0 0 1 1 1z"></path>
            </svg>
            <span>{barPinned ? "Unpin" : "Pin"}</span>
          </button>
        </div>
      </footer>

      {showSourcesModal && (
        <div className="ref-modal-overlay ref-source-overlay" onClick={() => setShowSourcesModal(false)}>
          <div className="ref-source-viewer" onClick={(e) => e.stopPropagation()}>
            <div className="ref-source-viewer-header">
              <div className="ref-source-viewer-title-group">
                <h3 className="ref-modal-title">{row?.file_name || "Source Invoice Document"}</h3>
                <span className="ref-source-viewer-sub">
                  {title} · {supplier} · {formattedAmount}
                </span>
              </div>
              <div className="ref-source-viewer-actions">
                <button
                  type="button"
                  className="ref-source-chip-btn"
                  onClick={() => setShowSourcesMeta((v) => !v)}
                >
                  {showSourcesMeta ? "Hide Metadata" : "Show Metadata"}
                </button>
                <button
                  type="button"
                  className="ref-modal-close-btn"
                  onClick={() => setShowSourcesModal(false)}
                  aria-label="Close"
                >
                  ✕
                </button>
              </div>
            </div>

            <div className={`ref-source-viewer-body ${showSourcesMeta ? "with-meta" : "full-pdf"}`}>
              <div className="ref-source-pdf-pane">
                {pdfUrl ? (
                  <InvoicePdf blobUrl={pdfUrl} fileName={row?.file_name} />
                ) : (
                  <div className="ref-modal-placeholder">
                    <p>{pdfError || "Original PDF preview not available."}</p>
                  </div>
                )}
              </div>

              {showSourcesMeta && (
                <aside className="ref-source-meta-pane">
                  <h4 className="ref-modal-subhead">Ingestion Metadata</h4>
                  <div className="ref-source-meta-card">
                    <p><strong>File Name:</strong> {row?.file_name || "—"}</p>
                    <p><strong>Source Channel:</strong> {humanizeCode(row?.source || "frontend")}</p>
                    <p><strong>Submitted By:</strong> {row?.created_by || "—"}</p>
                    <p><strong>Received At:</strong> {row?.created_at ? new Date(row.created_at).toLocaleString() : "—"}</p>
                    <p><strong>PO Reference:</strong> {row?.po_number || "—"}{poSourceNote}</p>
                    {row?.sha256 && (
                      <p className="ref-source-sha"><strong>SHA-256:</strong> {row.sha256}</p>
                    )}
                  </div>
                </aside>
              )}
            </div>
          </div>
        </div>
      )}

      {showPoModal && (
        <div className="ref-modal-overlay" onClick={() => setShowPoModal(false)}>
          <div className="ref-modal-box ref-modal-medium" onClick={(e) => e.stopPropagation()}>
            <div className="ref-modal-header">
              <h3 className="ref-modal-title">SAP Purchase Order Details</h3>
              <button
                type="button"
                className="ref-modal-close-btn"
                onClick={() => setShowPoModal(false)}
                aria-label="Close"
              >
                ✕
              </button>
            </div>
            <div className="ref-modal-body">
              <div className="ref-po-summary-grid">
                <div>
                  <div className="ref-po-meta-label">PO Number</div>
                  <div className="ref-po-meta-val">{row?.po_number || "—"}{poSourceNote}</div>
                </div>
                <div>
                  <div className="ref-po-meta-label">Company Code</div>
                  <div className="ref-po-meta-val">{row?.company_code || "—"}</div>
                </div>
                <div>
                  <div className="ref-po-meta-label">Supplier</div>
                  <div className="ref-po-meta-val">{supplier}</div>
                </div>
                <div>
                  <div className="ref-po-meta-label">Verification</div>
                  <div className="ref-po-meta-val">{formatOutcome(poStatusCheck || "UNKNOWN").label}</div>
                </div>
              </div>

              <h4 className="ref-modal-subhead">PO Service & Line Items</h4>
              <table className="ref-data-table" style={{ width: "100%" }}>
                <thead>
                  <tr>
                    <th>Item</th>
                    <th>Description</th>
                    <th style={{ textAlign: "right" }}>Quantity</th>
                    <th style={{ textAlign: "right" }}>Net Amount</th>
                  </tr>
                </thead>
                <tbody>
                  {row?.po_number && matchedLines.length > 0 ? (
                    matchedLines.map((line, idx) => (
                      <tr key={idx}>
                        <td>{line.po_item || `000${(idx + 1) * 10}`}</td>
                        <td style={{ fontWeight: 600 }}>{line.description}</td>
                        <td style={{ textAlign: "right" }}>{line.quantity || 1}</td>
                        <td style={{ textAlign: "right", fontWeight: 700 }}>
                          {formatAmount(line.po_amount ?? line.amount ?? row?.total_amount, currency)}
                        </td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td colSpan="4" style={{ textAlign: "center", color: "#64748b" }}>
                        {APP_COPY.review.noPoLines}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {showMatchingModal && (
        <div className="ref-modal-overlay" onClick={() => setShowMatchingModal(false)}>
          <div className="ref-modal-box ref-modal-medium" onClick={(e) => e.stopPropagation()}>
            <div className="ref-modal-header">
              <h3 className="ref-modal-title">3-Way Line Matching & G/L Coding</h3>
              <button
                type="button"
                className="ref-modal-close-btn"
                onClick={() => setShowMatchingModal(false)}
                aria-label="Close"
              >
                ✕
              </button>
            </div>
            <div className="ref-modal-body">
              <p className="ref-matching-lead">
                Matched {matchedLines.length} invoice line{matchedLines.length === 1 ? "" : "s"} against SAP Purchase Order{" "}
                <strong>{row?.po_number || "—"}</strong>.
              </p>

              <table className="ref-data-table" style={{ width: "100%" }}>
                <thead>
                  <tr>
                    <th>Line</th>
                    <th>Invoice Description</th>
                    <th>Matched PO Item</th>
                    <th style={{ textAlign: "right" }}>Invoiced Amount</th>
                    <th style={{ textAlign: "right" }}>PO Amount</th>
                    <th>Matched By</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {matchedLines.length > 0 ? (
                    matchedLines.map((line, idx) => {
                      const out = formatOutcome(line.result || "PASS");
                      return (
                        <tr key={idx}>
                          <td>{line.invoice_line || idx + 1}</td>
                          <td style={{ fontWeight: 600 }}>{line.description}</td>
                          <td>
                            <span className="nfl-po-item-pill">
                              {line.po_item ? `Item ${line.po_item}` : "Pending"}
                            </span>
                            {line.service_line && (
                              <div style={{ fontSize: "0.75rem", color: "#64748b" }}>Service: {line.service_line}</div>
                            )}
                          </td>
                          <td style={{ textAlign: "right", fontWeight: 600 }}>
                            {formatAmount(line.amount ?? line.total_amount, currency)}
                          </td>
                          <td style={{ textAlign: "right", fontWeight: 600 }}>
                            {formatAmount(line.po_amount ?? line.amount, currency)}
                          </td>
                          <td>{humanizeCode(line.matched_by || "Amount & Description")}</td>
                          <td>
                            <span className={`nfl-rule-badge ${out.badge}`}>{out.label}</span>
                          </td>
                        </tr>
                      );
                    })
                  ) : (
                    <tr>
                      <td colSpan="7" style={{ textAlign: "center", color: "#64748b" }}>
                        No matched line items available.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {showFieldsModal && (
        <div className="ref-modal-overlay" onClick={() => setShowFieldsModal(false)}>
          <div className="ref-modal-box" onClick={(e) => e.stopPropagation()}>
            <div className="ref-modal-header">
              <h3 className="ref-modal-title">Edit Invoice Fields</h3>
              <button
                type="button"
                className="ref-modal-close-btn"
                onClick={() => setShowFieldsModal(false)}
                aria-label="Close"
              >
                ✕
              </button>
            </div>
            <div className="ref-modal-body">
              <div className="ref-fields-edit-grid">
                {fields.map((f) => (
                  <div key={f.key}>
                    <label className="ref-field-edit-label">
                      {f.label} {f.required && <span style={{ color: "#ef4444" }}>*</span>}
                    </label>
                    <input
                      type="text"
                      className="ref-field-edit-input"
                      value={f.value || ""}
                      onChange={(e) =>
                        setFields((prev) =>
                          prev.map((item) => (item.key === f.key ? { ...item, value: e.target.value } : item))
                        )
                      }
                    />
                  </div>
                ))}
              </div>

              <div className="ref-modal-footer-actions">
                <button type="button" className="ref-btn-edit" onClick={() => setShowFieldsModal(false)}>
                  {APP_COPY.common.cancel}
                </button>
                <button type="button" className="ref-btn-approve" onClick={handleSaveFields}>
                  Save Corrections
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {modal && (
        <DecisionModal
          {...modal}
          busy={busy}
          onCancel={() => setModal(null)}
          onSubmit={onModalSubmit}
        />
      )}

      {decisionDone && (
        <DecisionSuccess
          title={decisionDone.title}
          eyebrow={formatStatus(decisionDone.status)}
          message={decisionDone.message}
          primaryLabel="Back to Queue"
          onPrimary={() => navigate(backPath)}
          secondaryLabel="Stay on Case"
          onSecondary={() => setDecisionDone(null)}
        />
      )}
    </div>
  );
}
