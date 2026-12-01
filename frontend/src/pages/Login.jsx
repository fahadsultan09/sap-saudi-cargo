import React from "react";
import { useSearchParams } from "react-router-dom";
import { signInUrl } from "../lib/api";

export default function Login() {
  const [searchParams] = useSearchParams();
  const requested = searchParams.get("returnTo") || "/";
  // Only paths inside this app are allowed.
  const returnTo = requested.startsWith("/") && !requested.startsWith("//") ? requested : "/";

  // Real sign-in: the gateway sends the user to the identity provider and keeps the session.
  function handleSignIn() {
    window.location.href = signInUrl(returnTo);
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

        <div className="ref-login-form">
          <button type="button" className="ref-login-submit-btn" onClick={handleSignIn}>
            <span>Sign in</span>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="9 18 15 12 9 6"></polyline>
            </svg>
          </button>
          <p className="ref-login-subtitle" style={{ marginTop: "0.75rem", textAlign: "center" }}>
            You will be asked for your username and password. Your role comes from your account.
          </p>
        </div>

        <div className="ref-login-footer">
          <p>© {new Date().getFullYear()} National Foods Limited. All rights reserved.</p>
        </div>
      </div>
    </div>
  );
}