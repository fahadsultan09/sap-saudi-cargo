import { useEffect, useState } from "react";
import "./NationalLoader.css";

/**
 * Full-screen loader. Pass ready={true} once your app has finished loading.
 * minTime keeps it on screen long enough to avoid a quick flash.
 */
export default function NationalLoader({ ready = true, minTime = 1800 }) {
  const [progress, setProgress] = useState(0);
  const [minDone, setMinDone] = useState(false);
  const [phase, setPhase] = useState("loading"); // loading -> fading -> gone

  // minimum display time
  useEffect(() => {
    const t = setTimeout(() => setMinDone(true), minTime);
    return () => clearTimeout(t);
  }, [minTime]);

  // creep toward 90% while waiting
  useEffect(() => {
    if (ready && minDone) return;
    const t = setInterval(() => setProgress((p) => p + (90 - p) * 0.12), 200);
    return () => clearInterval(t);
  }, [ready, minDone]);

  // finish, fade, then remove from the DOM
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
      <img src="/national-foods-logo.png" alt="National Foods, since 1970" />
      <div className="nf-bar">
        <i style={{ width: `${progress}%` }} />
      </div>
    </div>
  );
}
