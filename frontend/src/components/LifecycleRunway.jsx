import React, { useMemo } from "react";
import { formatDocumentType } from "../constants/statuses";

function StageIcon({ kind }) {
  switch (kind) {
    case "capture":
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
          <polyline points="14 2 14 8 20 8"></polyline>
          <path d="M12 18v-6"></path>
          <path d="m9 15 3-3 3 3"></path>
        </svg>
      );
    case "validation":
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 2a4 4 0 0 0-4 4v2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8a2 2 0 0 0-2-2h-2V6a4 4 0 0 0-4-4Z"></path>
          <circle cx="9" cy="13" r="1"></circle>
          <circle cx="15" cy="13" r="1"></circle>
          <path d="M9 17h6"></path>
        </svg>
      );
    case "matching":
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <rect x="9" y="3" width="6" height="4" rx="1"></rect>
          <path d="M12 7v4"></path>
          <path d="M6 11h12"></path>
          <path d="M6 11v4"></path>
          <path d="M12 11v4"></path>
          <path d="M18 11v4"></path>
          <circle cx="6" cy="18" r="2"></circle>
          <circle cx="12" cy="18" r="2"></circle>
          <circle cx="18" cy="18" r="2"></circle>
        </svg>
      );
    default:
      return (
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">
          <rect x="2" y="3" width="20" height="14" rx="2"></rect>
          <line x1="8" y1="21" x2="16" y2="21"></line>
          <line x1="12" y1="17" x2="12" y2="21"></line>
          <path d="M12 7v6"></path>
          <path d="M14.5 8.5a2 2 0 0 0-2-1.5h-1a1.5 1.5 0 0 0 0 3h1a1.5 1.5 0 0 1 0 3h-1a2 2 0 0 1-2-1.5"></path>
        </svg>
      );
  }
}

function StepStateGlyph({ state }) {
  if (state === "done") return <span className="ref-wf-check done" aria-hidden="true">✓</span>;
  if (state === "attention") return <span className="ref-wf-check attention" aria-hidden="true">!</span>;
  if (state === "failed") return <span className="ref-wf-check failed" aria-hidden="true">✕</span>;
  if (state === "working") return <span className="ref-wf-check working" aria-hidden="true">●</span>;
  return <span className="ref-wf-check pending" aria-hidden="true">○</span>;
}

const PHASES = [
  {
    num: 1,
    key: "capture",
    title: "Capture & Intake",
    subtitle: "Invoice ingested & read",
    system: "Document AI",
    icon: "capture",
    steps: [
      { idx: 0, label: "Received" },
      { idx: 1, label: "Classified" },
      { idx: 2, label: "Extracted" },
    ],
  },
  {
    num: 2,
    key: "validation",
    title: "Validation & Rules",
    subtitle: "Policy & quality gates",
    system: "Compliance Rules",
    icon: "validation",
    steps: [
      { idx: 3, label: "Rules Validated" },
      { idx: 4, label: "First Approval" },
    ],
  },
  {
    num: 3,
    key: "matching",
    title: "SAP Match & Review",
    subtitle: "PO, GL & exceptions",
    system: "SAP & Approver",
    icon: "matching",
    steps: [
      { idx: 5, label: "PO Matched" },
      { idx: 6, label: "Coded" },
      { idx: 7, label: "SES / Exception" },
      { idx: 8, label: "3-Way / Approval" },
    ],
  },
  {
    num: 4,
    key: "posting",
    title: "Post & Archive",
    subtitle: "ERP posting & audit",
    system: "ERP Financial System",
    icon: "posting",
    steps: [
      { idx: 9, label: "MIRO Posted" },
      { idx: 10, label: "Vendor Reconciled" },
      { idx: 11, label: "Payment Posted" },
      { idx: 12, label: "Paid & Archived" },
    ],
  },
];

function computeActiveStepIndex(status, isProcessing, awaitingFirstApproval) {
  // The first approval comes before the PO checks, whatever the case status says.
  if (awaitingFirstApproval) return 4;
  if (status === "POSTED") return 12;
  if (status === "POSTING" || status === "APPROVED") return 9;
  if (status === "READY_FOR_APPROVAL" || status === "PENDING_APPROVAL") return 8;
  if (status === "NEEDS_REVIEW" || status === "RETURNED") return 7;
  if (status === "REJECTED" || status === "PROCESSING_ERROR") return 3;
  if (isProcessing) return 2;
  return 0;
}

export default function LifecycleRunway({ row, statusLabel, agentFlowDuration, reasons = [], isProcessing }) {
  const status = row?.status;
  const awaitingFirstApproval = row?.validation?.first_approval?.status === "PENDING";
  const activeStepIndex = useMemo(
    () => computeActiveStepIndex(status, isProcessing, awaitingFirstApproval),
    [status, isProcessing, awaitingFirstApproval]
  );
  const isErrorOrRejected = status === "REJECTED" || status === "PROCESSING_ERROR";
  const hasAttention = reasons.length > 0 || status === "NEEDS_REVIEW" || status === "RETURNED";

  const docType = formatDocumentType(row?.document_type || row?.fields?.document_type || "invoice");
  const extractConf = row?.validation?.confidence;
  const classConf = row?.validation?.ai_core?.confidence;
  const aiConfRaw =
    typeof extractConf === "number" && extractConf > 0 ? extractConf : classConf;
  const aiConf = typeof aiConfRaw === "number" ? `${Math.round(aiConfRaw * 100)}%` : "Pending";
  const lineCount = Array.isArray(row?.fields?.line_items) ? row.fields.line_items.length : 0;

  return (
    <div className="ref-wf-runway">
      <div className="ref-wf-grid">
        {PHASES.map((phase, pIdx) => {
          const firstIdx = phase.steps[0].idx;
          const lastIdx = phase.steps[phase.steps.length - 1].idx;

          const allDone =
            status === "POSTED" ||
            (!isErrorOrRejected && activeStepIndex > lastIdx) ||
            (phase.key === "capture" && !isProcessing && activeStepIndex >= 3);
          const containsActive = activeStepIndex >= firstIdx && activeStepIndex <= lastIdx;

          let phaseTone = "pending";
          let phaseFooter = "Queued";

          if (isErrorOrRejected && containsActive) {
            phaseTone = "failed";
            phaseFooter = status === "REJECTED" ? "Rejected" : "Processing Error";
          } else if (allDone) {
            phaseTone = phase.key === "posting" ? "success" : "done";
            phaseFooter = phase.key === "posting" ? "✓ Posted to ERP" : "✓ Completed";
          } else if (containsActive) {
            if (isProcessing) {
              phaseTone = "working";
              phaseFooter = "Running Now";
            } else if (hasAttention) {
              phaseTone = "attention";
              phaseFooter = statusLabel || "Needs Review";
            } else {
              phaseTone = "active";
              phaseFooter = statusLabel || "In Progress";
            }
          }

          return (
            <React.Fragment key={phase.key}>
              <div className={`ref-wf-stage tone-${phaseTone}`}>
                <div className="ref-wf-stage-head">
                  <span className={`ref-wf-num tone-${phaseTone}`}>{phase.num}</span>
                  <div className="ref-wf-titles">
                    <div className="ref-wf-title">{phase.title}</div>
                    <div className="ref-wf-sub">{phase.subtitle}</div>
                  </div>
                </div>

                <div className={`ref-wf-card tone-${phaseTone}`}>
                  <div className="ref-wf-card-emblem">
                    <div className={`ref-wf-icon tone-${phaseTone}`}>
                      <StageIcon kind={phase.icon} />
                    </div>
                    <div className="ref-wf-system">{phase.system}</div>
                  </div>

                  <ul className="ref-wf-checklist">
                    {phase.steps.map((st) => {
                      let itemState = "pending";
                      if (status === "POSTED" || st.idx < activeStepIndex) {
                        itemState = "done";
                      } else if (st.idx === activeStepIndex) {
                        if (isErrorOrRejected) itemState = "failed";
                        else if (isProcessing) itemState = "working";
                        else if (hasAttention) itemState = "attention";
                        else itemState = "done";
                      }
                      return (
                        <li key={st.idx} className={`ref-wf-step ${itemState}`}>
                          <StepStateGlyph state={itemState} />
                          <span>{st.label}</span>
                        </li>
                      );
                    })}
                  </ul>

                  <div className={`ref-wf-footer-pill tone-${phaseTone}`}>{phaseFooter}</div>
                </div>
              </div>

              {pIdx < PHASES.length - 1 && (
                <div className={`ref-wf-arrow ${allDone ? "done" : ""}`} aria-hidden="true">
                  <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round">
                    <polyline points="9 6 15 12 9 18"></polyline>
                  </svg>
                </div>
              )}
            </React.Fragment>
          );
        })}
      </div>

      <div className="ref-wf-summary-bar">
        <span className="ref-wf-summary-label">CASE SNAPSHOT</span>
        <div className="ref-wf-summary-items">
          <div className="ref-wf-summary-item">
            <span className="ref-wf-summary-dot"></span>
            <span>Document: <strong>{docType}</strong></span>
          </div>
          <div className="ref-wf-summary-item">
            <span className="ref-wf-summary-dot"></span>
            <span>Confidence: <strong>{aiConf}</strong></span>
          </div>
          <div className="ref-wf-summary-item">
            <span className="ref-wf-summary-dot"></span>
            <span>Line Items: <strong>{lineCount}</strong></span>
          </div>
          <div className="ref-wf-summary-item">
            <span className="ref-wf-summary-dot"></span>
            <span>Run Time: <strong>{agentFlowDuration || (isProcessing ? "Running…" : "—")}</strong></span>
          </div>
          <div className="ref-wf-summary-item">
            <span className="ref-wf-summary-dot"></span>
            <span>Exceptions: <strong>{reasons.length > 0 ? `${reasons.length} Open` : "None"}</strong></span>
          </div>
        </div>
      </div>
    </div>
  );
}
