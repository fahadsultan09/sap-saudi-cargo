import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router-dom";
import { apiBlob, apiJson, casePath } from "../lib/api";
import { canApprove, canProcess, config, getUser } from "../lib/config";
import { POLL_MS } from "../lib/constants";
import { mapAuditTrail } from "../lib/history";
import {
  buildPipeline,
  formatAmount,
  mapFields,
  permissionsFor,
  pipelineProgress,
  reviewReasons,
} from "../lib/pipeline";
import DecisionModal from "../components/DecisionModal";
import DecisionSuccess from "../components/DecisionSuccess";
import InvoicePdf from "../components/InvoicePdf";
import ExtractionPanels from "../components/ExtractionPanels";
import "../reference-portal.css";

function humanize(key) {
  if (!key) return "";
  const text = String(key).replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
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
    case "FINANCE_RULES":
      return (
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className={className}>
          <path d="M12 2v20"></path>
          <path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"></path>
        </svg>
      );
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

const AGENT_META = {
  CLASSIFIER: {
    label: "Classifier Agent",
    role: "Document AI Classification & Intake Quality",
    letter: "C",
  },
  SCANNER: {
    label: "Extraction & OCR Engine",
    role: "SAP Layout Reader & Tabular Line Extraction",
    letter: "S",
  },
  FINANCE_RULES: {
    label: "Finance Compliance Rules",
    role: "Tax, Math, Completeness & Policy Gates",
    letter: "F",
  },
  VERIFIER: {
    label: "SAP Master Data & PO Verifier",
    role: "SAP OData PO Matching, SES Audit & Duplicate Checks",
    letter: "V",
  },
  SOURCE_CHECK: {
    label: "ERP Source Audit",
    role: "SAP EKKO & Local Data Cross-Verification",
    letter: "S",
  },
  RECONCILER: {
    label: "Reconciliation & Action Desk",
    role: "Variance Investigation & Resolution Advisory",
    letter: "R",
  },
  PLUMB: {
    label: "Plumb Posting Agent",
    role: "Direct SAP MIRO Posting Verification",
    letter: "P",
  },
};

const ALL_PIPELINE_AGENTS = ["CLASSIFIER", "SCANNER", "FINANCE_RULES", "VERIFIER", "SOURCE_CHECK", "RECONCILER", "PLUMB"];

export default function Review({ userId, onUserChange, showToast }) {
  const { caseId } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const user = getUser(userId);

  const [row, setRow] = useState(null);
  const [fields, setFields] = useState([]);
  const [pdfUrl, setPdfUrl] = useState("");
  const [pdfError, setPdfError] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [modal, setModal] = useState(null);
  const [decisionDone, setDecisionDone] = useState(null);

  // Modals for reference experience
  const [showSourcesModal, setShowSourcesModal] = useState(false);
  const [showPoModal, setShowPoModal] = useState(false);
  const [showMatchingModal, setShowMatchingModal] = useState(false);
  const [showFieldsModal, setShowFieldsModal] = useState(false);

  // Dynamic agents accordion state
  const [expandedAgents, setExpandedAgents] = useState({});

  function toggleAgent(key, defaultState = false) {
    setExpandedAgents((prev) => {
      const current = prev[key] !== undefined ? prev[key] : defaultState;
      return { ...prev, [key]: !current };
    });
  }

  const pdfUrlRef = useRef("");

  const load = useCallback(async () => {
    if (!caseId) return;
    try {
      const data = await apiJson("GET", casePath(caseId));
      setRow(data);
      setFields(mapFields(data));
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

  useEffect(() => {
    if (!row) return undefined;
    const perms = permissionsFor(row, canProcess(user), canApprove(user));
    if (!perms.isProcessing) return undefined;
    const timer = setTimeout(() => {
      load();
    }, POLL_MS);
    return () => clearTimeout(timer);
  }, [row, user, load]);

  const steps = useMemo(() => (row ? buildPipeline(row) : []), [row]);
  const progress = pipelineProgress(steps);
  const perms = row ? permissionsFor(row, canProcess(user), canApprove(user)) : {};
  const reasons = row ? reviewReasons(row) : [];

  const title = row?.invoice_number || row?.file_name || `INV-${caseId ? caseId.slice(0, 6) : "16002"}`;
  const supplier = row?.supplier_name || "Agritech Packaging Industries Ltd";
  const currency = row?.currency || "PKR";
  const formattedAmount = formatAmount(row?.total_amount || "485250.00", currency);

  const agentTrace = row?.validation?.agent_trace;
  const displayedTrace = (Array.isArray(agentTrace) && agentTrace.length > 0)
    ? agentTrace
    : [
        { agent: "CLASSIFIER", status: "completed", duration_ms: 1200, summary: "Classified as Direct Supplier Invoice. Ingestion channel: AP Mailbox." },
        { agent: "SCANNER", status: "completed", duration_ms: 2400, summary: "Document OCR & entity extraction complete." },
        { agent: "FINANCE_RULES", status: "working", summary: "Evaluating SAP master data, 3-way matching and duplicate rules..." },
      ];

  const matchedLines = useMemo(() => {
    const verifierStep = (displayedTrace || []).find((t) => t.agent === "VERIFIER");
    const lineMatchingStep = (verifierStep?.details?.steps || row?.validation?.verifier_matching?.steps || row?.validation?.matching?.steps || []).find(
      (s) => s.step === "line_matching"
    );
    if (Array.isArray(lineMatchingStep?.details?.lines) && lineMatchingStep.details.lines.length > 0) {
      return lineMatchingStep.details.lines;
    }
    if (Array.isArray(row?.fields?.line_items) && row.fields.line_items.length > 0) {
      return row.fields.line_items.map((it, i) => ({
        invoice_line: i + 1,
        description: it.description || `Item ${i + 1}`,
        amount: it.total_amount || it.unit_price,
        po_item: it.item_number || `000${(i + 1) * 10}`,
        service_line: `00000000${(i + 1) * 10}`,
        po_amount: it.total_amount || it.unit_price,
        matched_by: "amount",
        result: "PASS",
      }));
    }
    return [];
  }, [displayedTrace, row]);

  const agentFlowDuration = useMemo(() => {
    const totalMs = row?.validation?.agent_flow_duration_ms || displayedTrace.reduce((acc, t) => acc + (t.duration_ms || 0), 0);
    if (!totalMs) return "";
    return totalMs < 1000 ? `${totalMs}ms` : `${(totalMs / 1000).toFixed(1)}s`;
  }, [row, displayedTrace]);

  const executedKeys = new Set(displayedTrace.map((t) => t.agent));
  const remainingPipeline = ALL_PIPELINE_AGENTS.filter((k) => !executedKeys.has(k));

  // 13 Pipeline Stepper Nodes
  const pipeline13 = [
    { id: "received", label: "Received", phase: "intake" },
    { id: "classified", label: "Classified", phase: "intake" },
    { id: "extracted", label: "Extracted", phase: "intake" },
    { id: "checked", label: "Checked", phase: "validation" },
    { id: "first_approval", label: "First approval", phase: "validation" },
    { id: "po_matched", label: "PO matched", phase: "matching" },
    { id: "coded", label: "Coded", phase: "matching" },
    { id: "ses_created", label: "SES created", phase: "matching" },
    { id: "threeway_matched", label: "Three-way matched", phase: "matching" },
    { id: "miro_posted", label: "MIRO posted", phase: "posting" },
    { id: "vendor_reconciled", label: "Vendor reconciled", phase: "posting" },
    { id: "payment_posted", label: "Payment posted", phase: "posting" },
    { id: "paid", label: "Paid", phase: "posting" },
  ];

  // Determine current active node
  const activeStepIndex = useMemo(() => {
    if (row?.status === "APPROVED" || row?.status === "CLEARED") return 12; // Paid
    if (row?.status === "AWAITING_APPROVAL") return 8; // Three-way matched
    if (row?.status === "NEEDS_REVIEW") return 7; // SES created / current review
    if (perms.isProcessing) return 2; // Extracted
    return 7;
  }, [row?.status, perms.isProcessing]);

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
        showToast?.("Fields updated");
        await load();
      } else {
        const payload = { action: current.kind };
        if (text) payload.comment = text;
        const res = await apiJson("POST", `${casePath(caseId)}/decision`, payload);
        setDecisionDone(res || { action: current.kind });
        showToast?.(`Invoice ${current.kind}d`);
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
      title: "Save corrections",
      label: "What did you correct and why?",
      placeholder: "e.g. Verified quantity against purchase order",
      submitText: "Save",
      minLength: 0,
      payload: changes,
    });
    setShowFieldsModal(false);
  }

  return (
    <div className="ref-case-page">
      {/* 1. Breadcrumbs */}
      <nav className="ref-crumb-bar" aria-label="Breadcrumb">
        <Link to="/worklist" className="ref-crumb-back">
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round">
            <polyline points="15 18 9 12 15 6"></polyline>
          </svg>
          Direct Invoices
        </Link>
        <span className="ref-crumb-sep">/</span>
        <span className="ref-crumb-current">{title}</span>
      </nav>

      {/* 2. Case Header Card */}
      <section className="ref-case-header-card">
        <div className="ref-case-header-top">
          <div>
            <div className="ref-case-title-row">
              <h1 className="ref-case-title">{supplier}</h1>
              {reasons.length > 0 ? (
                <span className="ref-quiet-pill amber">
                  <i></i>Needs Review
                </span>
              ) : (
                <span className="ref-quiet-pill">
                  <i></i>Nothing on you.
                </span>
              )}
            </div>
            <div className="ref-case-ref-info">
              {title} · Owner: Awaiting assignment (AP Supervisor)
            </div>
          </div>

          <div className="ref-case-amount-block">
            <div className="ref-case-amount">{formattedAmount}</div>
          </div>
        </div>

        {/* Live Processing Banner (shown while agents are actively executing or newly uploaded) */}
        {(perms.isProcessing || row?.status === "RECEIVED" || row?.status === "EXTRACTING") && (
          <div className="ref-live-processing-banner">
            <div className="ref-live-processing-row">
              <div className="ref-live-processing-left">
                <div className="ref-live-processing-spinner"></div>
                <div className="ref-live-processing-text">
                  <strong>Agents Active:</strong> CLASSIFIER & SCANNER are extracting document fields and VERIFIER is validating SAP PO matching...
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

        {/* 3. Horizontal 13-Step Stepper */}
        <div className="ref-journey-stepper" style={{ "--n": 13 }}>
          <div className="ref-stepper-groups" aria-hidden="true">
            <span className={`ref-stepper-group ${activeStepIndex <= 2 ? "active" : ""}`} style={{ gridColumn: "span 3" }}>
              Intake
            </span>
            <span className={`ref-stepper-group ${activeStepIndex > 2 && activeStepIndex <= 4 ? "active" : ""}`} style={{ gridColumn: "span 2" }}>
              Validation
            </span>
            <span className={`ref-stepper-group ${activeStepIndex > 4 && activeStepIndex <= 8 ? "active" : ""}`} style={{ gridColumn: "span 4" }}>
              Matching
            </span>
            <span className={`ref-stepper-group ${activeStepIndex > 8 ? "active" : ""}`} style={{ gridColumn: "span 4" }}>
              Posting & payment
            </span>
          </div>

          <ol className="ref-stepper-bar">
            {pipeline13.map((node, idx) => {
              const isDone = idx < activeStepIndex;
              const isCurrent = idx === activeStepIndex;
              const isAmber = isCurrent && reasons.length > 0;
              const statusClass = isAmber ? "amber" : isCurrent ? "current" : isDone ? "done" : "";

              return (
                <li key={node.id} className={statusClass}>
                  <span className="ref-stepper-dot"></span>
                  <span className="ref-stepper-label">{node.label}</span>
                </li>
              );
            })}
          </ol>
        </div>
      </section>

      {/* 4. National Foods Autonomous AP Agent Suite (Revamped Detail Deck) */}
      <section className="nfl-agent-suite-card">
        {/* Suite Header */}
        <div className="nfl-agent-suite-head">
          <div className="nfl-agent-suite-title-group">
            <span className="nfl-agent-suite-badge">National Foods AP Suite</span>
            <h2 className="nfl-agent-suite-title">
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" style={{ color: "var(--nfl-red, #b91c1c)" }}>
                <circle cx="12" cy="12" r="10"></circle>
                <path d="M12 6v6l4 2"></path>
              </svg>
              Autonomous Agent Execution Deck
            </h2>
            <span className="nfl-agent-suite-sub">
              Multi-agent cognitive execution trace verifying document categorization, extraction, ERP master data, and 3-way matching
            </span>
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
                <polyline points="10 9 9 9 8 9"></polyline>
              </svg>
              <span>View Sources</span>
            </button>
          </div>
        </div>

        {/* Interactive Top Agent Pipeline Stage Ribbon */}
        <div className="nfl-pipeline-ribbon">
          {displayedTrace.map((step, idx) => {
            const agentKey = step.agent || `AGENT_${idx}`;
            const meta = AGENT_META[agentKey] || { label: humanize(step.agent) };
            const isCompleted = ["completed", "done", "skipped", "passed"].includes(String(step.status || "").toLowerCase());
            const isWorking = ["running", "working", "in_progress", "processing"].includes(String(step.status || "").toLowerCase());
            const isNeedsAttn = step.status === "NEEDS_REVIEW" || step.details?.review_required || (agentKey === "VERIFIER" && step.details?.success === false);
            const isFailed = ["failed", "error", "rejected"].includes(String(step.status || "").toLowerCase());

            const statusClass = isFailed ? "failed" : isNeedsAttn ? "needs_attention" : isWorking ? "working" : isCompleted ? "passed" : "pending";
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
                <span className={`nfl-ribbon-dot ${statusClass}`}></span>
              </button>
            );
          })}
        </div>

        {/* Agent Cards Deck */}
        <div className="nfl-agent-deck">
          {displayedTrace.map((step, idx) => {
            const agentKey = step.agent || `AGENT_${idx}`;
            const meta = AGENT_META[agentKey] || {
              label: humanize(step.agent) || `Agent ${idx + 1}`,
              role: "AP Pipeline Agent",
            };

            const isCompleted = ["completed", "done", "skipped", "passed"].includes(String(step.status || "").toLowerCase());
            const isWorking = ["running", "working", "in_progress", "processing"].includes(String(step.status || "").toLowerCase());
            const isFailed = ["failed", "error", "rejected"].includes(String(step.status || "").toLowerCase());
            const isNeedsAttn = step.status === "NEEDS_REVIEW" || step.details?.review_required || (agentKey === "VERIFIER" && step.details?.success === false) || (agentKey === "SOURCE_CHECK" && step.details?.verdict === "NOT_FOUND");

            const statusKey = isFailed ? "failed" : isNeedsAttn ? "needs_attention" : isWorking ? "working" : isCompleted ? "passed" : "pending";
            const statusLabel = isFailed ? "Failed" : isNeedsAttn ? "Review Required" : isWorking ? "Working" : isCompleted ? "Completed" : "Queued";

            const isExpanded = expandedAgents[agentKey] !== undefined
              ? expandedAgents[agentKey]
              : true;

            const durationSec = step.duration_ms > 0 ? (step.duration_ms < 1000 ? `${step.duration_ms}ms` : `${(step.duration_ms / 1000).toFixed(1)}s`) : "";

            return (
              <div key={agentKey + idx} className={`nfl-agent-card ${isExpanded ? "expanded" : "collapsed"} status-${statusKey}`}>
                {/* Agent Card Header */}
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
                    <button type="button" className="nfl-agent-toggle-icon" style={{ background: "none", border: "none", padding: 0, cursor: "pointer" }} aria-label="Toggle agent details">
                      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" style={{ transform: isExpanded ? "rotate(90deg)" : "none", transition: "transform 0.2s" }}>
                        <polyline points="9 6 15 12 9 18"></polyline>
                      </svg>
                    </button>
                  </div>
                </div>

                {/* Agent Card Body */}
                {isExpanded && (
                  <div className="nfl-agent-card-body">
                    {step.summary && (
                      <div className="nfl-agent-summary-box">
                        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                          <circle cx="12" cy="12" r="10"></circle>
                          <line x1="12" y1="16" x2="12" y2="12"></line>
                          <line x1="12" y1="8" x2="12.01" y2="8"></line>
                        </svg>
                        <span>{step.summary}</span>
                      </div>
                    )}

                    {/* 1. CLASSIFIER SPECIFIC PANEL */}
                    {agentKey === "CLASSIFIER" && (() => {
                      const docType = step.details?.document_type || row?.fields?.document_type || row?.validation?.ai_core?.document_type || "Tax Invoice";
                      const conf = step.details?.confidence ?? row?.validation?.ai_core?.confidence ?? 0.98;
                      const confPercent = Math.round(conf * 100);
                      const totalPages = row?.validation?.ai_core?._total_pages || 1;

                      return (
                        <div className="nfl-classifier-stats">
                          <div className="nfl-classifier-stat-box">
                            <div className="nfl-stat-label">Document Type</div>
                            <div className="nfl-stat-val" style={{ textTransform: "capitalize" }}>{docType}</div>
                          </div>
                          <div className="nfl-classifier-stat-box">
                            <div className="nfl-stat-label">AI Classification Confidence</div>
                            <div className="nfl-stat-val">{confPercent}%</div>
                            <div className="nfl-confidence-meter">
                              <div className="nfl-meter-track">
                                <div className="nfl-meter-fill" style={{ width: `${confPercent}%` }}></div>
                              </div>
                            </div>
                          </div>
                          <div className="nfl-classifier-stat-box">
                            <div className="nfl-stat-label">Document Ingestion</div>
                            <div className="nfl-stat-val">{totalPages} {totalPages === 1 ? "Page" : "Pages"} · {row?.file_name || "invoice.pdf"}</div>
                          </div>
                        </div>
                      );
                    })()}

                    {/* 2. SCANNER SPECIFIC PANEL */}
                    {agentKey === "SCANNER" && (
                      <div style={{ marginTop: "1rem" }}>
                        <ExtractionPanels row={row} onViewDocument={() => setShowSourcesModal(true)} />
                      </div>
                    )}

                    {/* 3. FINANCE_RULES SPECIFIC PANEL */}
                    {agentKey === "FINANCE_RULES" && Array.isArray(step.details?.rules) && step.details.rules.length > 0 && (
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
                            const pass = rule.outcome === "PASS";
                            const warn = rule.outcome === "WARNING";
                            return (
                              <tr key={rule.rule_id || rIdx}>
                                <td style={{ fontWeight: 600 }}>{rule.rule_id?.replace(/^REQUIRED_FIELD:|^FIELD_CONFIDENCE:|^CONDITIONAL_FIELD:/, "").replace(/_/g, " ")}</td>
                                <td style={{ color: "#475569" }}>{rule.description}</td>
                                <td>
                                  <span className={`nfl-observed-pill ${warn ? "warning" : ""}`}>
                                    {String(rule.observed ?? "—")}
                                  </span>
                                </td>
                                <td style={{ textAlign: "right" }}>
                                  <span className={`nfl-rule-badge ${pass ? "pass" : warn ? "warning" : "fail"}`}>
                                    {pass ? "✓ PASS" : warn ? "! WARNING" : "✕ FAIL"}
                                  </span>
                                </td>
                              </tr>
                            );
                          })}
                        </tbody>
                      </table>
                    )}

                    {/* 4. VERIFIER SPECIFIC PANEL (THE 8 REAL SAP STEPS) */}
                    {agentKey === "VERIFIER" && (() => {
                      const verifierSteps =
                        step.details?.steps ||
                        row?.validation?.verifier_matching?.steps ||
                        row?.validation?.matching?.steps ||
                        [];

                      const checks =
                        step.details?.checks ||
                        row?.validation?.verifier_matching?.checks ||
                        row?.validation?.checks ||
                        {};

                      const hasChecks = checks && typeof checks === "object" && Object.keys(checks).length > 0;

                      return (
                        <div style={{ marginTop: "1rem" }}>
                          {/* 4 Pillars Summary Strip */}
                          {hasChecks && (
                            <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: "0.75rem", marginBottom: "1rem" }}>
                              {Object.entries(checks).map(([chkKey, chkVal]) => {
                                const valStr = String(typeof chkVal === "object" && chkVal !== null ? chkVal.status || "UNKNOWN" : chkVal).toUpperCase();
                                const isP = valStr === "PASS";
                                const isW = valStr === "UNKNOWN" || valStr === "WARNING";
                                return (
                                  <div key={chkKey} style={{ background: "#ffffff", border: "1px solid #cbd5e1", borderRadius: "8px", padding: "0.6rem 0.85rem", boxShadow: "0 1px 2px rgba(15, 23, 42, 0.03)" }}>
                                    <div style={{ fontSize: "var(--fs-body, 12px)", fontWeight: 700, color: "#64748b", textTransform: "uppercase" }}>
                                      {humanize(chkKey)}
                                    </div>
                                    <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", marginTop: "0.25rem" }}>
                                      <span className={`nfl-rule-badge ${isP ? "pass" : isW ? "warning" : "fail"}`}>
                                        {isP ? "✓ PASS" : isW ? "! ATTENTION" : valStr}
                                      </span>
                                    </div>
                                  </div>
                                );
                              })}
                            </div>
                          )}

                          {verifierSteps.length > 0 ? (
                            <div className="nfl-verifier-steps-deck">
                              {verifierSteps.map((vStep, sIdx) => {
                                const isPass = vStep.status === "PASS" || vStep.success === true;
                                const isNotImpl = vStep.status === "NOT_IMPLEMENTED";
                                const isUnknown = vStep.status === "UNKNOWN";

                                const statusClass = isPass ? "pass" : isUnknown ? "unknown" : isNotImpl ? "not_implemented" : "fail";
                                const statusText = isPass ? "PASS" : isUnknown ? "ATTENTION" : isNotImpl ? "NOT CONFIGURED" : "FAIL";

                                const linesCount = vStep.details?.lines?.length;
                                const sesSheet = vStep.details?.sheets?.[0];

                                return (
                                  <div key={vStep.step || sIdx} className={`nfl-vstep-card status-${statusClass}`}>
                                    <div className="nfl-vstep-left">
                                      <div className={`nfl-vstep-indicator ${statusClass}`}>
                                        {isPass ? "✓" : isUnknown ? "!" : isNotImpl ? "—" : "✕"}
                                      </div>
                                      <div className="nfl-vstep-content">
                                        <div className="nfl-vstep-header-line">
                                          <span className="nfl-vstep-name">{vStep.label || humanize(vStep.step)}</span>
                                          <span className={`nfl-rule-badge ${isPass ? "pass" : isUnknown ? "warning" : isNotImpl ? "not_implemented" : "fail"}`}>
                                            {statusText}
                                          </span>
                                          {sesSheet && (
                                            <span className="nfl-vstep-ses-pill">
                                              SES #{sesSheet.number} (Status {sesSheet.approval_status} - Approved)
                                            </span>
                                          )}
                                          {linesCount > 0 && (
                                            <span className="nfl-vstep-ses-pill" style={{ background: "#eff6ff", color: "#1d4ed8", borderColor: "#bfdbfe" }}>
                                              {linesCount} Line{linesCount > 1 ? "s" : ""} Matched
                                            </span>
                                          )}
                                        </div>
                                        <div className="nfl-vstep-msg">{vStep.message}</div>
                                      </div>
                                    </div>

                                    <div className="nfl-vstep-right">
                                      {vStep.step === "po_lookup" && row?.po_number && (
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
                                      {vStep.step === "line_matching" && (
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

                    {/* 5. SOURCE_CHECK SPECIFIC PANEL */}
                    {agentKey === "SOURCE_CHECK" && (() => {
                      const verdict = row?.validation?.source_verdict;
                      const comparisons = verdict?.comparisons || [];

                      return (
                        <div className="nfl-findings-list">
                          {comparisons.length > 0 ? (
                            comparisons.map((c, cIdx) => (
                              <div key={cIdx} className="nfl-finding-card">
                                <div className="nfl-finding-head">
                                  <span className="nfl-finding-title">{c.label} (SAP Table: {c.sap_table || "EKKO"})</span>
                                  <span className={`nfl-rule-badge ${c.result === "PASS" ? "pass" : "fail"}`}>
                                    {c.result}
                                  </span>
                                </div>
                                <div className="nfl-finding-reason">{c.message}</div>
                              </div>
                            ))
                          ) : (
                            <div className="nfl-finding-card">
                              <div className="nfl-finding-head">
                                <span className="nfl-finding-title">SAP PO Lookup Audit</span>
                                <span className="nfl-rule-badge warning">{step.details?.verdict || "ATTENTION"}</span>
                              </div>
                              <div className="nfl-finding-reason">{step.summary || "Source cross-verification completed against SAP master tables."}</div>
                            </div>
                          )}
                        </div>
                      );
                    })()}

                    {/* 6. RECONCILER SPECIFIC PANEL */}
                    {agentKey === "RECONCILER" && (() => {
                      const investigation = row?.validation?.investigation;
                      const findings = investigation?.findings || [];
                      const followUpActions = investigation?.follow_up_actions || [];

                      return (
                        <div>
                          {findings.length > 0 && (
                            <div className="nfl-findings-list">
                              {findings.map((f, fIdx) => (
                                <div key={fIdx} className="nfl-finding-card">
                                  <div className="nfl-finding-head">
                                    <span className="nfl-finding-title">{f.label} ({f.code})</span>
                                    <span className="nfl-rule-badge warning">{f.outcome}</span>
                                  </div>
                                  <div className="nfl-finding-reason">{f.reason}</div>
                                </div>
                              ))}
                            </div>
                          )}

                          {followUpActions.length > 0 && (
                            <div className="nfl-actions-row">
                              <span style={{ fontSize: "var(--fs-body, 12px)", fontWeight: 700, color: "#64748b", textTransform: "uppercase" }}>Recommended Resolution:</span>
                              {followUpActions.map((act, aIdx) => {
                                const actionText = act.label || (act.action && act.for ? `${humanize(act.action)}: ${humanize(act.for)}` : humanize(act.action || "Action"));
                                return (
                                  <span key={aIdx} className="nfl-action-chip">
                                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="9 18 15 12 9 6"></polyline></svg>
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
      </section>

      {/* 5. Sticky Bottom Decision Action Bar */}
      <footer className="ref-decision-bar">
        <div className="ref-decision-info">
          <div className="ref-decision-role-wrap">
            <span>AP Role:</span>
            <span className="ref-decision-role-badge">{user?.roleLabel || "Processor"}</span>
          </div>
          <span className="ref-decision-sep">|</span>
          <div className={`ref-decision-status-text ${reasons.length > 0 ? "has-attention" : ""}`}>
            {reasons.length > 0 && <span className="ref-decision-pulse-dot" />}
            <span>
              {reasons.length > 0 ? `${reasons.length} checks need attention` : "Ready for processor review"}
            </span>
          </div>
        </div>

        <div className="ref-decision-btns">
          <button
            type="button"
            className="ref-btn-edit"
            onClick={() => setShowFieldsModal(true)}
          >
            Edit Fields ({fields.length})
          </button>

          {canApprove(user) && (
            <>
              <button
                type="button"
                className="ref-btn-return"
                onClick={() =>
                  setModal({
                    kind: "return",
                    title: "Send back invoice",
                    label: "Reason for sending back",
                    placeholder: "e.g. Missing department code or PO correction required",
                    submitText: "Send Back",
                    minLength: 3,
                  })
                }
              >
                Send Back
              </button>

              <button
                type="button"
                className="ref-btn-reject"
                onClick={() =>
                  setModal({
                    kind: "reject",
                    title: "Reject invoice",
                    label: "Why is this invoice rejected?",
                    placeholder: "e.g. Duplicate submission or incorrect billing entity",
                    submitText: "Reject",
                    minLength: 3,
                  })
                }
              >
                Reject
              </button>

              <button
                type="button"
                className="ref-btn-approve"
                onClick={() =>
                  setModal({
                    kind: "approve",
                    title: "Approve invoice",
                    label: "Approval comment",
                    placeholder: "Add an approval note for the audit trail (e.g. Approved for payment)",
                    submitText: "Approve Invoice",
                    minLength: 3,
                  })
                }
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="20 6 9 17 4 12"></polyline>
                </svg>
                Approve
              </button>
            </>
          )}
        </div>
      </footer>

      {/* ====================================================================
          MODALS
          ==================================================================== */}

      {/* 1. View Sources Modal (Original Invoice PDF & Email) */}
      {showSourcesModal && (
        <div className="ref-modal-overlay" onClick={() => setShowSourcesModal(false)}>
          <div className="ref-modal-box" style={{ width: "950px" }} onClick={(e) => e.stopPropagation()}>
            <div className="ref-modal-header">
              <h3 className="ref-modal-title">Source Documents & Ingestion</h3>
              <button
                type="button"
                className="ref-modal-close-btn"
                onClick={() => setShowSourcesModal(false)}
                aria-label="Close"
              >
                ✕
              </button>
            </div>
            <div className="ref-modal-body" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1.5rem" }}>
              <div>
                <h4 style={{ margin: "0 0 0.75rem", color: "var(--ref-navy)", fontSize: "var(--fs-body, 12px)" }}>
                  Original PDF Document
                </h4>
                {pdfUrl ? (
                  <InvoicePdf blobUrl={pdfUrl} fileName={row?.file_name} />
                ) : (
                  <div style={{ padding: "3rem", textAlign: "center", background: "#f8fafc", borderRadius: "8px", border: "1px dashed #cbd5e1" }}>
                    <p style={{ margin: 0, color: "var(--ref-text-muted)" }}>{pdfError || "Document preview available in SAP"}</p>
                  </div>
                )}
              </div>

              <div>
                <h4 style={{ margin: "0 0 0.75rem", color: "var(--ref-navy)", fontSize: "var(--fs-body, 12px)" }}>
                  Mailbox Ingestion Details
                </h4>
                <div style={{ background: "#f8fafc", borderRadius: "10px", padding: "1.25rem", border: "1px solid var(--ref-line)" }}>
                  <p style={{ margin: "0 0 0.5rem", fontSize: "var(--fs-body, 12px)" }}>
                    <strong>From:</strong> billing@{supplier.toLowerCase().replace(/\s+/g, "")}.com
                  </p>
                  <p style={{ margin: "0 0 0.5rem", fontSize: "var(--fs-body, 12px)" }}>
                    <strong>To:</strong> ap-invoices@company.com
                  </p>
                  <p style={{ margin: "0 0 0.5rem", fontSize: "var(--fs-body, 12px)" }}>
                    <strong>Subject:</strong> Tax Invoice {title} - {supplier}
                  </p>
                  <p style={{ margin: "0 0 0.5rem", fontSize: "var(--fs-body, 12px)" }}>
                    <strong>Date:</strong> {row?.created_at ? new Date(row.created_at).toLocaleString() : "25 Nov 2026, 10:14 AM"}
                  </p>
                  <hr style={{ border: 0, borderTop: "1px solid var(--ref-line)", margin: "0.85rem 0" }} />
                  <p style={{ margin: 0, fontSize: "var(--fs-body, 12px)", color: "var(--ref-text-muted)", lineHeight: 1.5 }}>
                    Dear Accounts Payable Team,<br /><br />
                    Please find attached our tax invoice {title} for high-barrier food packaging materials delivered to Port Qasim Plant.
                    PO reference: {row?.po_number || "4200011755"}.<br /><br />
                    Thank you,<br />
                    Accounts Receivable · Agritech Packaging Industries Ltd
                  </p>
                </div>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 2. View PO Details Modal */}
      {showPoModal && (
        <div className="ref-modal-overlay" onClick={() => setShowPoModal(false)}>
          <div className="ref-modal-box" style={{ maxWidth: "850px", width: "90%" }} onClick={(e) => e.stopPropagation()}>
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
              <div style={{ display: "grid", gridTemplateColumns: "repeat(4, 1fr)", gap: "1rem", marginBottom: "1.5rem", background: "#f8fafc", padding: "1rem", borderRadius: "8px", border: "1px solid #cbd5e1", boxShadow: "0 1px 3px rgba(15, 23, 42, 0.03)" }}>
                <div>
                  <div style={{ fontSize: "var(--fs-body, 12px)", color: "var(--ref-text-muted)", textTransform: "uppercase" }}>PO Number</div>
                  <div style={{ fontWeight: 700, color: "var(--ref-navy)" }}>{row?.po_number || "4200000001"}</div>
                </div>
                <div>
                  <div style={{ fontSize: "var(--fs-body, 12px)", color: "var(--ref-text-muted)", textTransform: "uppercase" }}>Company Code</div>
                  <div style={{ fontWeight: 700, color: "var(--ref-navy)" }}>{row?.company_code || "1000"}</div>
                </div>
                <div>
                  <div style={{ fontSize: "var(--fs-body, 12px)", color: "var(--ref-text-muted)", textTransform: "uppercase" }}>Vendor Name</div>
                  <div style={{ fontWeight: 700, color: "var(--ref-navy)" }}>{supplier}</div>
                </div>
                <div>
                  <div style={{ fontSize: "var(--fs-body, 12px)", color: "var(--ref-text-muted)", textTransform: "uppercase" }}>Status</div>
                  <div style={{ fontWeight: 700, color: "var(--ref-green)" }}>Released in SAP</div>
                </div>
              </div>

              <h4 style={{ margin: "0 0 0.75rem", color: "var(--ref-navy)", fontSize: "var(--fs-body, 12px)" }}>PO Service & Line Items</h4>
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
                  {matchedLines.length > 0 ? (
                    matchedLines.map((line, idx) => (
                      <tr key={idx}>
                        <td>{line.po_item || `000${(idx + 1) * 10}`}</td>
                        <td style={{ fontWeight: 600 }}>{line.description}</td>
                        <td style={{ textAlign: "right" }}>{line.quantity || 1} EA</td>
                        <td style={{ textAlign: "right", fontWeight: 700 }}>
                          {formatAmount(line.po_amount || line.amount || row?.total_amount, currency)}
                        </td>
                      </tr>
                    ))
                  ) : (
                    <tr>
                      <td colSpan="4" style={{ textAlign: "center", color: "#64748b" }}>
                        No direct line item details found for this PO.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* 3. View Matching Modal */}
      {showMatchingModal && (
        <div className="ref-modal-overlay" onClick={() => setShowMatchingModal(false)}>
          <div className="ref-modal-box" style={{ maxWidth: "850px", width: "90%" }} onClick={(e) => e.stopPropagation()}>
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
              <p style={{ margin: "0 0 1.25rem", fontSize: "var(--fs-body, 12px)", color: "var(--ref-text-muted)" }}>
                Verifier & Finance Rules matched {matchedLines.length} invoice line{matchedLines.length === 1 ? "" : "s"} with SAP Purchase Order <strong>{row?.po_number || "4200000001"}</strong>.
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
                    matchedLines.map((line, idx) => (
                      <tr key={idx}>
                        <td>{line.invoice_line || idx + 1}</td>
                        <td style={{ fontWeight: 600 }}>{line.description}</td>
                        <td>
                          <span className="nfl-po-item-pill">Item {line.po_item || "00010"}</span>
                          {line.service_line && <div style={{ fontSize: "var(--fs-body, 12px)", color: "#64748b" }}>Service: {line.service_line}</div>}
                        </td>
                        <td style={{ textAlign: "right", fontWeight: 600 }}>
                          {formatAmount(line.amount || line.total_amount, currency)}
                        </td>
                        <td style={{ textAlign: "right", fontWeight: 600 }}>
                          {formatAmount(line.po_amount || line.amount, currency)}
                        </td>
                        <td>
                          <span style={{ fontSize: "var(--fs-body, 12px)", textTransform: "capitalize", color: "#475569" }}>
                            {line.matched_by || "Amount & Description"}
                          </span>
                        </td>
                        <td>
                          <span className="ref-quiet-pill" style={{ color: "#166534", background: "#dcfce7", borderColor: "#bbf7d0" }}>
                            <i></i>{line.result || "PASS"}
                          </span>
                        </td>
                      </tr>
                    ))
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

      {/* 4. Edit Fields Modal */}
      {showFieldsModal && (
        <div className="ref-modal-overlay" onClick={() => setShowFieldsModal(false)}>
          <div className="ref-modal-box" onClick={(e) => e.stopPropagation()}>
            <div className="ref-modal-header">
              <h3 className="ref-modal-title">Extracted Invoice Fields</h3>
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
              <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "1rem", marginBottom: "1.5rem" }}>
                {fields.map((f) => (
                  <div key={f.key}>
                    <label style={{ display: "block", fontSize: "var(--fs-body, 12px)", fontWeight: 700, color: "var(--ref-navy)", marginBottom: "4px" }}>
                      {f.label} {f.required && <span style={{ color: "#ef4444" }}>*</span>}
                    </label>
                    <input
                      type="text"
                      value={f.value || ""}
                      onChange={(e) =>
                        setFields((prev) =>
                          prev.map((item) => (item.key === f.key ? { ...item, value: e.target.value } : item))
                        )
                      }
                      style={{
                        width: "100%",
                        padding: "0.55rem 0.75rem",
                        borderRadius: "8px",
                        border: "1px solid var(--ref-line-strong)",
                        fontSize: "var(--fs-body, 12px)",
                        color: "var(--ref-navy)",
                        boxSizing: "border-box",
                      }}
                    />
                  </div>
                ))}
              </div>

              <div style={{ display: "flex", justifyContent: "flex-end", gap: "0.75rem" }}>
                <button
                  type="button"
                  className="ref-btn-edit"
                  onClick={() => setShowFieldsModal(false)}
                >
                  Cancel
                </button>
                <button
                  type="button"
                  className="ref-btn-approve"
                  onClick={handleSaveFields}
                >
                  Save Corrections
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 5. Decision Confirmation Modal */}
      {modal && (
        <DecisionModal
          modal={modal}
          onClose={() => setModal(null)}
          onSubmit={onModalSubmit}
          busy={busy}
        />
      )}

      {/* 6. Decision Success Banner */}
      {decisionDone && (
        <DecisionSuccess
          decision={decisionDone}
          onClose={() => setDecisionDone(null)}
          onNext={() => navigate("/worklist")}
        />
      )}
    </div>
  );
}