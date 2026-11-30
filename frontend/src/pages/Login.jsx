import React, { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { config } from "../lib/config";

export default function Login({ onSignIn, showToast }) {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const returnTo = searchParams.get("returnTo") || "/";

  const [selectedUser, setSelectedUser] = useState("faizan");
  const [email, setEmail] = useState("faizan@nfoods.com");
  const [password, setPassword] = useState("••••••••••••");
  const [isLoading, setIsLoading] = useState(false);

  const handleRoleSelect = (user) => {
    setSelectedUser(user.id);
    setEmail(`${user.id}@nfoods.com`);
  };

  const handleSubmit = (e) => {
    e.preventDefault();
    setIsLoading(true);
    setTimeout(() => {
      onSignIn(selectedUser);
      showToast?.(`Welcome back, ${selectedUser === "faizan" ? "Processor (Faizan)" : "Approver (Sara)"}!`);
      navigate(returnTo, { replace: true });
      setIsLoading(false);
    }, 400);
  };

  const handleSsoSignIn = () => {
    setIsLoading(true);
    setTimeout(() => {
      onSignIn("faizan");
      showToast?.("Authenticated via SAP S/4HANA Enterprise SSO");
      navigate(returnTo, { replace: true });
      setIsLoading(false);
    }, 500);
  };

  return (
    <div className="ref-login-page">
      <div className="ref-login-bg-glow"></div>
      
      <div className="ref-login-card">
        {/* Brand Header */}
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

        {/* Quick Role Selection Cards */}
        <div className="ref-login-section-title">Select Simulated AP Role</div>
        <div className="ref-login-roles-grid">
          {config.users.map((u) => {
            const isSelected = selectedUser === u.id;
            return (
              <div
                key={u.id}
                className={`ref-login-role-card ${isSelected ? "selected" : ""}`}
                onClick={() => handleRoleSelect(u)}
              >
                <div className="ref-login-role-top">
                  <div className="ref-login-role-avatar">
                    {u.id === "faizan" ? "FP" : "SM"}
                  </div>
                  <div className="ref-login-role-radio">
                    {isSelected && <div className="ref-login-radio-inner"></div>}
                  </div>
                </div>
                <div className="ref-login-role-name">{u.name} ({u.id.toUpperCase()})</div>
                <div className="ref-login-role-title">{u.roleLabel}</div>
                <div className="ref-login-role-desc">
                  {u.id === "faizan"
                    ? "Intake, OCR extraction, invoice editing & routing"
                    : "Managerial sign-off, tolerance approvals & SAP MIRO"}
                </div>
              </div>
            );
          })}
        </div>

        {/* Credentials Form */}
        <form onSubmit={handleSubmit} className="ref-login-form">
          <div className="ref-login-input-group">
            <label className="ref-login-label">Corporate Email / SAP User ID</label>
            <input
              type="text"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="ref-login-input"
              placeholder="user@nfoods.com"
              required
            />
          </div>

          <div className="ref-login-input-group">
            <label className="ref-login-label">Password</label>
            <input
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="ref-login-input"
              placeholder="••••••••••••"
              required
            />
          </div>

          <button
            type="submit"
            className="ref-login-submit-btn"
            disabled={isLoading}
          >
            {isLoading ? (
              <span>Authenticating...</span>
            ) : (
              <>
                <span>Sign In to AP Runway</span>
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <polyline points="9 18 15 12 9 6"></polyline>
                </svg>
              </>
            )}
          </button>
        </form>

        <div className="ref-login-divider">
          <span>OR CONTINUE WITH</span>
        </div>

        {/* SSO Button */}
        <button
          type="button"
          className="ref-login-sso-btn"
          onClick={handleSsoSignIn}
          disabled={isLoading}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
            <rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect>
            <path d="M7 11V7a5 5 0 0 1 10 0v4"></path>
          </svg>
          <span>Sign In with National Foods SAP SSO</span>
        </button>

        {/* Compliance Footer */}
        <div className="ref-login-footer">
          <div className="ref-login-footer-badges">
            <span>🛡️ 256-Bit Encrypted</span>
            <span>·</span>
            <span>⚡ SAP S/4HANA Certified</span>
            <span>·</span>
            <span>📋 Audit Trail Enabled</span>
          </div>
          <p>© {new Date().getFullYear()} National Foods Limited. All rights reserved.</p>
        </div>
      </div>
    </div>
  );
}
