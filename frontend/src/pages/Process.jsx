import React, { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { apiJson, casePath } from "../lib/api";
import { playAgentRunway, stepsAtIndex } from "../lib/agentRunway";
import { extractionConfidence } from "../lib/confidence";
import { POLL_MS, PROCESSING, UPLOAD_WATCH_MIN_MS } from "../lib/constants";
import { buildPipeline } from "../lib/pipeline";
import { clearUploadSession, loadUploadSession, saveUploadSession } from "../lib/uploadSession";
import { APP_COPY } from "../locales/en";
import ProcessTheater from "../components/ProcessTheater";
import StageDetailSheet from "../components/StageDetailSheet";
import DetailSheet from "../components/DetailSheet";
import "../reference-portal.css";

function finalizeSteps(row) {
  const piped = buildPipeline(row);
  return piped.map((step) => {
    if (step.key === "decide") {
      return {
        ...step,
        state: "awaiting",
        description: "Handing off to you…",
        outcome: "Ready for your decision",
        nowLabel: "Ready for you…",
      };
    }
    if (step.state === "pending" || step.state === "running") {
      return {
        ...step,
        state: "done",
        description: step.outcome || step.description,
      };
    }
    return step;
  });
}

function pickDefaultStep(steps) {
  return (
    steps.find((s) => s.state === "running") ||
    steps.find((s) => s.state === "awaiting") ||
    steps.find((s) => s.state === "failed") ||
    steps[steps.length - 1] ||
    null
  );
}

export default function Process({ showToast }) {
  const { caseId } = useParams();
  const navigate = useNavigate();
  const [caseRow, setCaseRow] = useState(null);
  const [steps, setSteps] = useState([]);
  const [selectedKey, setSelectedKey] = useState(null);
  const [detailKey, setDetailKey] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [confidenceOpen, setConfidenceOpen] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [isDragOver, setIsDragOver] = useState(false);

  const fileInputRef = useRef(null);
  const pollRef = useRef(null);
  const runwayRef = useRef(null);
  const completeRef = useRef(false);

  async function handleFileSelected(file) {
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      const msg = "Only PDF invoices are supported.";
      setError(msg);
      showToast?.(msg);
      return;
    }
    setUploading(true);
    setError("");
    const form = new FormData();
    form.append("file", file);
    try {
      showToast?.(`Uploading ${file.name}…`);
      const res = await apiJson("POST", "/api/v1/cases/upload", form);
      const newId = res.case_id || res.id;
      if (newId) {
        if (res.duplicate) {
          showToast?.(`${file.name} was already uploaded — opening existing case`);
        } else {
          showToast?.(`Uploaded ${file.name} — opening live review`);
        }
        navigate(`/cases/${newId}`, { state: { fromUpload: true, fileName: file.name } });
      }
    } catch (err) {
      setError(err.message || "Upload failed");
      showToast?.(err.message || "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  const session = useMemo(() => loadUploadSession(), []);
  const fileName =
    caseRow?.file_name ||
    (session?.caseId === caseId ? session?.fileName : "") ||
    "";

  useEffect(() => {
    let alive = true;
    completeRef.current = false;
    clearTimeout(pollRef.current);
    runwayRef.current?.cancel();

    if (!caseId) {
      setLoading(false);
      return undefined;
    }

    async function boot() {
      setLoading(true);
      setError("");
      try {
        const row = await apiJson("GET", casePath(caseId));
        if (!alive) return;
        setCaseRow(row);
        const stillWorking = PROCESSING.includes(row.status);
        if (stillWorking) {
          setSteps(buildPipeline(row));
          startRunway(row.file_name || "");
          pollUntilDone();
        } else {
          const next = finalizeSteps(row);
          setSteps(next);
          persistComplete(row, next);
        }
      } catch (err) {
        if (!alive) return;
        setError(err.message || "Could not load this case");
        setSteps(stepsAtIndex(0, ""));
      } finally {
        if (alive) setLoading(false);
      }
    }

    function startRunway(name) {
      runwayRef.current?.cancel();
      const runway = playAgentRunway({
        fileName: name,
        minMs: UPLOAD_WATCH_MIN_MS,
        onFrame: (next) => {
          if (completeRef.current) return;
          setSteps((prev) => {
            const apiAhead = prev.filter((s) => s.state === "done" || s.state === "running").length;
            return apiAhead >= 3 ? prev : next;
          });
        },
      });
      runwayRef.current = runway;
    }

    function pollUntilDone() {
      clearTimeout(pollRef.current);
      pollRef.current = setTimeout(async () => {
        try {
          const row = await apiJson("GET", casePath(caseId));
          if (!alive) return;
          setCaseRow(row);
          if (PROCESSING.includes(row.status)) {
            pollUntilDone();
          } else {
            finishReady(row);
          }
        } catch {
          if (alive) pollUntilDone();
        }
      }, POLL_MS);
    }

    function persistComplete(row, finalSteps) {
      saveUploadSession({
        caseId: row.id,
        invoiceNumber: row.invoice_number,
        fileName: row.file_name,
        totalAmount: row.total_amount,
        currency: row.currency,
        status: row.status,
        vendor: row.supplier_name,
        completedAt: new Date().toISOString(),
        steps: finalSteps,
      });
    }

    function finishReady(row) {
      if (completeRef.current) return;
      completeRef.current = true;
      clearTimeout(pollRef.current);
      runwayRef.current?.cancel();
      const next = finalizeSteps(row);
      setCaseRow(row);
      setSteps(next);
      persistComplete(row, next);
      showToast?.("Processing finished — ready for review");
    }

    boot();

    return () => {
      alive = false;
      clearTimeout(pollRef.current);
      runwayRef.current?.cancel();
    };
  }, [caseId, showToast]);

  useEffect(() => {
    if (!steps.length) return;
    setSelectedKey((prev) => {
      if (prev && steps.some((s) => s.key === prev)) return prev;
      return pickDefaultStep(steps)?.key || null;
    });
  }, [steps]);

  useEffect(() => {
    if (!detailKey) return;
    if (!steps.some((s) => s.key === detailKey)) setDetailKey(null);
  }, [steps, detailKey]);

  const selectedStep = useMemo(
    () => steps.find((s) => s.key === selectedKey) || null,
    [steps, selectedKey]
  );
  const detailStep = useMemo(
    () => (detailKey ? steps.find((s) => s.key === detailKey) || null : null),
    [steps, detailKey]
  );
  const confidence = caseRow ? extractionConfidence(caseRow) : null;
  const complete =
    caseRow && !PROCESSING.includes(caseRow.status) && steps.some((s) => s.key === "decide");
  const working = caseRow && PROCESSING.includes(caseRow.status);

  const runwayTitle = working
    ? "Agents working"
    : complete
      ? "Ready for review"
      : "Agent runway";
  const runwaySubtitle = working
    ? "Tap Details on a stage for more"
    : complete
      ? "Agents finished — review now or later"
      : "AP Console process room";

  function goReview() {
    if (!caseId) return;
    navigate(`/cases/${caseId}`, { state: { fromProcess: true } });
  }

  function reviewLater() {
    clearUploadSession();
    showToast?.("Saved for later — find it in Invoices");
    navigate("/worklist");
  }

  function openStageDetails(step) {
    if (!step?.key) return;
    setSelectedKey(step.key);
    setDetailKey(step.key);
  }

  function onStepSelect(step) {
    if (!step?.key) return;
    setSelectedKey(step.key);
    if (step.key === "decide" && (complete || step.state === "awaiting")) {
      setDetailKey(step.key);
    }
  }

  const copy = APP_COPY.process;

  return (
    <div className="ref-process-page">
      <div className="ref-hero-card ref-process-hero">
        <div className="ref-process-hero-row">
          <div>
            <div className="ref-hero-eyebrow">{copy.eyebrow}</div>
            <h1 className="ref-hero-title">
              {caseId ? (fileName || caseRow?.invoice_number || "Processing Case") : copy.pageTitle}
            </h1>
            <p className="ref-hero-sub">
              {caseId
                ? `Case ID: ${caseId} · Automated Agent Runway Execution`
                : copy.pageSubtitle}
            </p>
          </div>
          {caseId && (
            <span className={`ref-status-badge ${working ? "in-progress" : complete ? "done" : "in-progress"}`}>
              {working ? "● Processing" : complete ? "✓ Ready for Review" : "● In Flight"}
            </span>
          )}
        </div>
      </div>

      {error && <div className="ref-error-banner">{error}</div>}

      {!caseId ? (
        <div>
          <div
            className={`ref-upload-dropzone ${isDragOver ? "drag-over" : ""}`}
            onClick={() => fileInputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setIsDragOver(true);
            }}
            onDragLeave={() => setIsDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setIsDragOver(false);
              const file = e.dataTransfer?.files?.[0];
              if (file) handleFileSelected(file);
            }}
          >
            <input
              ref={fileInputRef}
              type="file"
              accept=".pdf,application/pdf"
              style={{ display: "none" }}
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) handleFileSelected(file);
              }}
            />
            <div className="ref-upload-icon-box">
              <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
                <polyline points="17 8 12 3 7 8"></polyline>
                <line x1="12" y1="3" x2="12" y2="15"></line>
              </svg>
            </div>
            <div>
              <h3 className="ref-upload-title">{uploading ? copy.dropUploading : copy.dropTitle}</h3>
              <p className="ref-upload-hint">{copy.dropHint}</p>
              <span className="ref-upload-formats">{copy.dropFormats}</span>
            </div>
            <button
              type="button"
              className="ref-btn-select-file"
              disabled={uploading}
              onClick={(e) => {
                e.stopPropagation();
                fileInputRef.current?.click();
              }}
            >
              {copy.selectButton}
            </button>
          </div>

          <div className="ref-process-channels-grid">
            {copy.channels.map((ch, idx) => (
              <div key={ch.title} className="ref-process-channel-card">
                <div className="ref-process-channel-head">
                  <span className={`ref-process-channel-dot tone-${idx}`}></span>
                  <strong>{ch.title}</strong>
                </div>
                <p>{ch.body}</p>
              </div>
            ))}
          </div>
        </div>
      ) : (
        <div className="ref-process-runway-card">
          {loading && !steps.length ? (
            <div className="ref-process-loading">
              <h3>Opening process room</h3>
              <p>Loading agent runway…</p>
            </div>
          ) : (
            <div>
              <ProcessTheater
                steps={steps.length ? steps : stepsAtIndex(0, fileName || "")}
                variant="hero"
                interactive
                detailsViaHint
                onStepSelect={onStepSelect}
                onStepDetails={openStageDetails}
                title={runwayTitle}
                subtitle={
                  complete
                    ? "Agents finished — invoice is ready for verification and approval"
                    : runwaySubtitle
                }
                selectedKey={selectedStep?.key}
              />

              <div className="ref-process-footer">
                <button
                  type="button"
                  className="ref-process-confidence-btn"
                  onClick={() => setConfidenceOpen(true)}
                >
                  <div className="ref-process-confidence-label">Extraction Confidence</div>
                  <div className="ref-process-confidence-val">
                    {confidence?.overall != null ? `${confidence.overall}%` : "Pending"}
                  </div>
                </button>

                <div className="ref-process-footer-actions">
                  <button type="button" className="ref-btn-return" onClick={reviewLater}>
                    Review Later
                  </button>
                  <button
                    type="button"
                    className="ref-btn-approve"
                    onClick={goReview}
                    disabled={working}
                  >
                    {complete ? "Open Case Review ›" : "Open Review"}
                  </button>
                </div>
              </div>
            </div>
          )}
        </div>
      )}

      <StageDetailSheet step={detailStep} onClose={() => setDetailKey(null)} actions={null} />

      <DetailSheet
        open={confidenceOpen}
        onClose={() => setConfidenceOpen(false)}
        title="Extraction confidence"
        eyebrow="How we scored this"
        glyph="%"
        labelledBy="process-confidence-title"
      />
    </div>
  );
}
