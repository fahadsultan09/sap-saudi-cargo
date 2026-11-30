import { useEffect, useState } from "react";
import "./NationalLoader.css";

/**
 * Minimal full-screen splash loader.
 * Pass ready={true} once your app has finished loading.
 */
export default function NationalLoader({ ready = true, minTime = 1800 }) {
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
      setProgress((p) => p + (90 - p) * 0.12);
    }, 200);
    return () => clearInterval(t);
  }, [ready, minDone]);

  useEffect(() => {
    if (!(ready && minDone)) return;
    setProgress(100);
    const t1 = setTimeout(() => setPhase("fading"), 450);
    const t2 = setTimeout(() => setPhase("gone"), 1050);
    return () => {
      clearTimeout(t1);
      clearTimeout(t2);
    };
  }, [ready, minDone]);

  if (phase === "gone") return null;

  return (
    <div
      className={`nf-loader${phase === "fading" ? " nf-done" : ""}`}
      role="status"
      aria-live="polite"
      aria-label="Loading"
    >
      <div className="nf-logo-wrap">
        <img src="/national-foods-logo.svg" alt="National Foods, since 1970" />
      </div>

      <div className="nf-bar">
        <i style={{ width: `${progress}%` }} />
      </div>
    </div>
  );
}