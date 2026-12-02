import React, { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { signIn } from "../lib/api";

export default function Login() {
  const [searchParams] = useSearchParams();
  const requested = searchParams.get("returnTo") || "/";
  // Only paths inside this app are allowed.
  const returnTo = requested.startsWith("/") && !requested.startsWith("//") ? requested : "/";

  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // One login page: the gateway checks the username and password with Keycloak and keeps the session.
  async function handleSubmit(event) {
    event.preventDefault();
    if (busy) return;
    setError("");
    setBusy(true);
    try {
      await signIn(username, password);
      window.location.replace(returnTo);
    } catch (err) {
      setError(err.message || "Sign-in failed. Please try again.");
      setBusy(false);
    }
  }

  return (
    <div className="ref-login-page">
      <div className="ref-login-bg-glow"></div>

      <div className="ref-login-card">
        <div className="ref-login-header">
          <div className="ref-login-logo-wrap">
            <img
              src="/national-foods-logo.svg"
              alt="National Foods Limited"
              className="ref-login-logo"
            />
          </div>
          <div className="ref-login-kicker">
            <span className="ref-login-live-dot"></span>
            <span>NATIONAL FOODS LIMITED · SAP S/4HANA LIVE</span>
          </div>
          <h1 className="ref-login-title">AP Autonomous Runway</h1>
          <p className="ref-login-subtitle">
            Enterprise multi-agent invoice ingestion, validation & reconciliation portal
          </p>
        </div>

        <form className="ref-login-form" onSubmit={handleSubmit}>
          <div className="ref-login-input-group">
            <label className="ref-login-label" htmlFor="login-username">Username</label>
            <input
              id="login-username"
              className="ref-login-input"
              type="text"
              autoComplete="username"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              required
              autoFocus
            />
          </div>
          <div className="ref-login-input-group">
            <label className="ref-login-label" htmlFor="login-password">Password</label>
            <input
              id="login-password"
              className="ref-login-input"
              type="password"
              autoComplete="current-password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              required
            />
          </div>
          {error && (
            <p role="alert" style={{ color: "#b91c1c", margin: "0 0 0.75rem", fontSize: "var(--fs-body, 12px)" }}>
              {error}
            </p>
          )}
          <button type="submit" className="ref-login-submit-btn" disabled={busy || !username || !password}>
            <span>{busy ? "Signing in..." : "Sign in"}</span>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="9 18 15 12 9 6"></polyline>
            </svg>
          </button>
          <p className="ref-login-subtitle" style={{ marginTop: "0.75rem", textAlign: "center" }}>
            Sign in with your account. Your role comes from your account.
          </p>
        </form>

        <div className="ref-login-footer">
          <p>© {new Date().getFullYear()} National Foods Limited. All rights reserved.</p>
        </div>
      </div>
    </div>
  );
}