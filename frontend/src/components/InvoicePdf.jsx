import { useCallback, useEffect, useRef, useState } from "react";
import { getDocument, GlobalWorkerOptions } from "pdfjs-dist";
import pdfWorker from "pdfjs-dist/build/pdf.worker.min.mjs?url";

GlobalWorkerOptions.workerSrc = pdfWorker;

const MIN_ZOOM = 0.5;
const MAX_ZOOM = 2.5;
const ZOOM_STEP = 0.2;

/**
 * Interactive HiDPI PDF viewer with zoom, fit-to-width, rotation, page jump, and open/download actions.
 */
export default function InvoicePdf({ blobUrl, fileName }) {
  const viewportRef = useRef(null);
  const hostRef = useRef(null);
  const scaleRef = useRef(1.25);

  const [pdfDoc, setPdfDoc] = useState(null);
  const [status, setStatus] = useState("loading");
  const [error, setError] = useState("");
  const [pageCount, setPageCount] = useState(0);
  const [currentPage, setCurrentPage] = useState(1);
  const [zoom, setZoom] = useState(1.25);
  const [fitMode, setFitMode] = useState("width");
  const [rotation, setRotation] = useState(0);
  const [effectivePct, setEffectivePct] = useState(100);
  const [viewportTick, setViewportTick] = useState(0);

  // Re-fit cleanly when viewer width changes (e.g. toggling Metadata sidebar)
  useEffect(() => {
    const el = viewportRef.current;
    if (!el || typeof ResizeObserver === "undefined") return undefined;
    let rafId = 0;
    const obs = new ResizeObserver(() => {
      cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => setViewportTick((t) => t + 1));
    });
    obs.observe(el);
    return () => {
      cancelAnimationFrame(rafId);
      obs.disconnect();
    };
  }, []);

  // Load PDF document when blobUrl changes
  useEffect(() => {
    if (!blobUrl) {
      setPdfDoc(null);
      setStatus("empty");
      setPageCount(0);
      return undefined;
    }

    let cancelled = false;
    let loadedDoc = null;
    setStatus("loading");
    setError("");
    setPageCount(0);
    setCurrentPage(1);
    setRotation(0);
    setFitMode("width");

    (async () => {
      try {
        const loadingTask = getDocument({ url: blobUrl, withCredentials: false });
        const doc = await loadingTask.promise;
        if (cancelled) {
          doc.destroy();
          return;
        }
        loadedDoc = doc;
        setPdfDoc(doc);
        setPageCount(doc.numPages);
      } catch (err) {
        if (cancelled) return;
        setPdfDoc(null);
        setStatus("error");
        setError(err?.message || "Could not open this PDF");
      }
    })();

    return () => {
      cancelled = true;
      if (loadedDoc) loadedDoc.destroy();
      if (hostRef.current) hostRef.current.innerHTML = "";
    };
  }, [blobUrl]);

  // Render pages cleanly whenever document, zoom, fitMode, or rotation changes
  useEffect(() => {
    if (!pdfDoc) return undefined;
    let cancelled = false;
    const target = hostRef.current;
    const viewportEl = viewportRef.current;
    if (!target || !viewportEl) return undefined;

    (async () => {
      try {
        const containerWidth = Math.max((viewportEl.clientWidth || 820) - 48, 340);
        const firstPage = await pdfDoc.getPage(1);
        if (cancelled) return;
        const baseVp = firstPage.getViewport({ scale: 1, rotation });
        const scale = fitMode === "width" ? Math.min(2.4, containerWidth / baseVp.width) : zoom;
        scaleRef.current = scale;
        setEffectivePct(Math.round(scale * 100));

        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        const fragment = document.createDocumentFragment();

        for (let pageNum = 1; pageNum <= pdfDoc.numPages; pageNum += 1) {
          const page = pageNum === 1 ? firstPage : await pdfDoc.getPage(pageNum);
          if (cancelled) return;

          const vp = page.getViewport({ scale, rotation });
          const canvas = document.createElement("canvas");
          canvas.className = "pdf-page";
          canvas.dataset.page = String(pageNum);
          canvas.width = Math.floor(vp.width * dpr);
          canvas.height = Math.floor(vp.height * dpr);
          canvas.style.width = `${Math.floor(vp.width)}px`;
          canvas.style.height = `${Math.floor(vp.height)}px`;
          canvas.setAttribute("role", "img");
          canvas.setAttribute(
            "aria-label",
            `${fileName || "Invoice"} — page ${pageNum} of ${pdfDoc.numPages}`
          );

          const ctx = canvas.getContext("2d", { alpha: false });
          ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
          await page.render({ canvasContext: ctx, viewport: vp }).promise;
          if (cancelled) return;
          fragment.appendChild(canvas);
        }

        target.innerHTML = "";
        target.appendChild(fragment);
        setStatus("ready");
      } catch (err) {
        if (cancelled) return;
        setStatus("error");
        setError(err?.message || "Could not render PDF pages");
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [pdfDoc, zoom, fitMode, rotation, fileName, viewportTick]);

  const handleZoomOut = useCallback(() => {
    const base = fitMode === "width" ? scaleRef.current : zoom;
    setFitMode("custom");
    setZoom(Math.max(MIN_ZOOM, Number((base - ZOOM_STEP).toFixed(2))));
  }, [fitMode, zoom]);

  const handleZoomIn = useCallback(() => {
    const base = fitMode === "width" ? scaleRef.current : zoom;
    setFitMode("custom");
    setZoom(Math.min(MAX_ZOOM, Number((base + ZOOM_STEP).toFixed(2))));
  }, [fitMode, zoom]);

  const handleFitWidth = useCallback(() => {
    setFitMode("width");
  }, []);

  const handleResetZoom = useCallback(() => {
    setFitMode("custom");
    setZoom(1);
  }, []);

  const handleRotate = useCallback(() => {
    setRotation((r) => (r + 90) % 360);
  }, []);

  const scrollToPage = useCallback((pageNum) => {
    const clamped = Math.max(1, Math.min(pageCount, pageNum));
    setCurrentPage(clamped);
    const canvas = hostRef.current?.querySelector(`[data-page="${clamped}"]`);
    canvas?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [pageCount]);

  if (!blobUrl) {
    return (
      <div className="pdf-state">
        <p>Document unavailable</p>
        <span>Re-upload the invoice or inspect it from Invoices Queue.</span>
      </div>
    );
  }

  return (
    <div className="pdf-stage">
      <div className="pdf-toolbar" role="toolbar" aria-label="PDF viewer controls">
        <div className="pdf-toolbar-group">
          {pageCount > 1 ? (
            <>
              <button
                type="button"
                className="pdf-tool-btn"
                onClick={() => scrollToPage(currentPage - 1)}
                disabled={currentPage <= 1}
                title="Previous page"
              >
                ‹
              </button>
              <span className="pdf-page-counter">
                Page {currentPage} / {pageCount}
              </span>
              <button
                type="button"
                className="pdf-tool-btn"
                onClick={() => scrollToPage(currentPage + 1)}
                disabled={currentPage >= pageCount}
                title="Next page"
              >
                ›
              </button>
            </>
          ) : (
            <span className="pdf-page-counter">
              {pageCount === 1 ? "1 Page" : "Loading…"}
            </span>
          )}
        </div>

        <div className="pdf-toolbar-group">
          <button
            type="button"
            className="pdf-tool-btn"
            onClick={handleZoomOut}
            disabled={zoom <= MIN_ZOOM}
            title="Zoom Out"
            aria-label="Zoom out"
          >
            −
          </button>
          <span className="pdf-zoom-readout" title="Current zoom">
            {effectivePct}%
          </span>
          <button
            type="button"
            className="pdf-tool-btn"
            onClick={handleZoomIn}
            disabled={zoom >= MAX_ZOOM}
            title="Zoom In"
            aria-label="Zoom in"
          >
            +
          </button>
          <button
            type="button"
            className={`pdf-tool-btn ${fitMode === "width" ? "active" : ""}`}
            onClick={handleFitWidth}
            title="Fit document to viewer width"
          >
            Fit Width
          </button>
          <button
            type="button"
            className={`pdf-tool-btn ${fitMode === "custom" && Math.abs(zoom - 1) < 0.01 ? "active" : ""}`}
            onClick={handleResetZoom}
            title="Reset zoom to 100%"
          >
            100%
          </button>
          <button
            type="button"
            className="pdf-tool-btn"
            onClick={handleRotate}
            title="Rotate 90 degrees clockwise"
          >
            ↻ Rotate
          </button>
        </div>

        <div className="pdf-toolbar-group">
          <a
            className="pdf-tool-btn"
            href={blobUrl}
            target="_blank"
            rel="noreferrer"
            title="Open PDF in a new browser tab"
          >
            ↗ Open Tab
          </a>
          <a
            className="pdf-tool-btn pdf-tool-btn-primary"
            href={blobUrl}
            download={fileName || "invoice.pdf"}
            title="Download PDF"
          >
            ⬇ Download
          </a>
        </div>
      </div>

      <div ref={viewportRef} className="pdf-viewport">
        {status === "loading" && (
          <div className="pdf-state pdf-state--loading" aria-live="polite">
            <div className="pdf-skeleton" />
            <p>Rendering high-resolution invoice…</p>
          </div>
        )}
        {status === "error" && (
          <div className="pdf-state">
            <p>Could not display this PDF inline</p>
            <span>{error}</span>
            <a className="ref-btn-approve" href={blobUrl} target="_blank" rel="noreferrer">
              Open in New Tab
            </a>
          </div>
        )}
        <div
          ref={hostRef}
          className={`pdf-pages${status === "ready" ? " is-ready" : ""}`}
          data-pages={pageCount || undefined}
        />
      </div>
    </div>
  );
}
