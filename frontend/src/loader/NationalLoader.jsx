import { useEffect, useState } from "react";
import "./NationalLoader.css";

/**
 * Minimal full-screen splash loader.
 * Pass ready={true} once session & config have resolved.
 */
export default function NationalLoader({ ready = true, minTime = 900, clientConfig }) {
  const [progress, setProgress] = useState(0);
  const [minDone, setMinDone] = useState(false);
  const [phase, setPhase] = useState("loading"); // loading -> fading -> gone

  useEffect(() => {
    const t = setTimeout(() => setMinDone(true), minTime);
    return () => clearTimeout(t);
  }, [minTime]);

  useEffect(() => {
    if (ready && minDone) return;
    const t = setInterval(() => {
      setProgress((p) => p + (90 - p) * 0.14);
    }, 160);
    return () => clearInterval(t);
  }, [ready, minDone]);

  useEffect(() => {
    if (!(ready && minDone)) return;
    setProgress(100);
    const t1 = setTimeout(() => setPhase("fading"), 280);
    const t2 = setTimeout(() => setPhase("gone"), 750);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
    };
  }, [ready, minDone]);

  if (phase === "gone") return null;

  const logoSrc = clientConfig?.branding?.logo || "/national-foods-logo.svg";
  const altText = clientConfig?.name || "National Foods Limited";

  return (
    <div
      className={`nf-loader${phase === "fading" ? " nf-done" : ""}`}
      role="status"
      aria-live="polite"
      aria-label="Loading"
    >
      <div className="nf-logo-wrap">
        <img src={logoSrc} alt={altText} />
      </div>

      <div className="nf-bar">
        <i style={{ width: `${progress}%` }} />
      </div>
    </div>
  );
}
