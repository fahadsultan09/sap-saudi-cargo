import React, { useCallback, useEffect, useState } from "react";
import { Navigate, Route, Routes, useParams } from "react-router-dom";
import Shell from "./components/Shell";
import Home from "./pages/Home";
import Process from "./pages/Process";
import Review from "./pages/Review";
import Desk from "./pages/Desk";
import Admin from "./pages/Admin";
import { fetchSession, redirectToLogin, signInUrl } from "./lib/api";
import { applyBrandingToDocument, fetchClientConfig, getDefaultClientConfig } from "./lib/clientConfig";
import { APP_COPY } from "./locales/en";
import NationalLoader from "./loader/NationalLoader";

function CaseRedirect() {
  const { caseId } = useParams();
  return <Navigate to={`/cases/${caseId}`} replace />;
}

function SsoRedirect() {
  useEffect(() => {
    redirectToLogin();
  }, []);
  return (
    <div className="ref-sso-status-page">
      <div className="ref-sso-status-card">
        <h1>{APP_COPY.auth.redirectingTitle}</h1>
        <p>{APP_COPY.auth.redirectingSubtitle}</p>
      </div>
    </div>
  );
}

export default function App() {
  const [toast, setToast] = useState("");
  const [session, setSession] = useState(null);
  const [clientConfig, setClientConfig] = useState(getDefaultClientConfig);
  const [authState, setAuthState] = useState("checking"); // checking | authenticated | redirecting | error
  const [authError, setAuthError] = useState("");

  const showToast = useCallback((message) => {
    setToast(message);
    window.clearTimeout(showToast._t);
    showToast._t = window.setTimeout(() => setToast(""), 3200);
  }, []);

  const boot = useCallback(async () => {
    setAuthState("checking");
    setAuthError("");
    const [cfgResult, sessionResult] = await Promise.allSettled([
      fetchClientConfig(),
      fetchSession(),
    ]);

    if (cfgResult.status === "fulfilled" && cfgResult.value) {
      setClientConfig(cfgResult.value);
      applyBrandingToDocument(cfgResult.value);
    }

    if (sessionResult.status === "fulfilled") {
      const me = sessionResult.value;
      if (me && me.userId) {
        setSession(me);
        setAuthState("authenticated");
        return;
      }
      setAuthState("redirecting");
      redirectToLogin();
      return;
    }

    setAuthError(sessionResult.reason?.message || APP_COPY.auth.unavailableSubtitle);
    setAuthState("error");
  }, []);

  useEffect(() => {
    boot();
  }, [boot]);

  if (authState === "checking" || authState === "redirecting") {
    return (
      <>
        <NationalLoader ready={false} clientConfig={clientConfig} />
        <div className="ref-sso-status-page">
          <div className="ref-sso-status-card">
            <h1>{APP_COPY.auth.redirectingTitle}</h1>
            <p>{APP_COPY.auth.redirectingSubtitle}</p>
          </div>
        </div>
      </>
    );
  }

  if (authState === "error") {
    return (
      <div className="ref-sso-status-page">
        <div className="ref-sso-status-card">
          <h1>{APP_COPY.auth.unavailableTitle}</h1>
          <p>{authError || APP_COPY.auth.unavailableSubtitle}</p>
          <div className="ref-sso-status-actions">
            <button type="button" className="ref-btn-approve" onClick={boot}>
              {APP_COPY.common.retry}
            </button>
            <a className="ref-btn-edit" href={signInUrl("/")}>
              {APP_COPY.auth.signInAction}
            </a>
          </div>
        </div>
      </div>
    );
  }

  return (
    <>
      <NationalLoader ready={true} clientConfig={clientConfig} />
      <Routes>
        <Route path="/login" element={<SsoRedirect />} />
        <Route
          element={
            <Shell
              toast={toast}
              session={session}
              clientConfig={clientConfig}
            />
          }
        >
          <Route index element={<Home session={session} clientConfig={clientConfig} showToast={showToast} />} />
          <Route path="home" element={<Home session={session} clientConfig={clientConfig} showToast={showToast} />} />

          {/* Worklists */}
          <Route path="worklist" element={<Desk session={session} showToast={showToast} kind="invoice" />} />
          <Route path="desk" element={<Desk session={session} showToast={showToast} kind="invoice" />} />
          <Route path="credit-notes" element={<Desk session={session} showToast={showToast} kind="credit_note" />} />

          {/* Review & Exceptions Queue (shared Worklist engine) */}
          <Route path="approvals" element={<Desk session={session} showToast={showToast} kind="review_queue" />} />
          <Route path="need-review" element={<Desk session={session} showToast={showToast} kind="review_queue" />} />

          {/* Case Review Detail */}
          <Route
            path="cases/:caseId"
            element={<Review session={session} clientConfig={clientConfig} showToast={showToast} />}
          />
          <Route
            path="review/:caseId"
            element={<Review session={session} clientConfig={clientConfig} showToast={showToast} />}
          />

          {/* Process / Intake */}
          <Route path="intake" element={<Process showToast={showToast} />} />
          <Route path="process" element={<Navigate to="/intake" replace />} />
          <Route path="process/:caseId" element={<CaseRedirect />} />
          <Route path="process/new" element={<Process showToast={showToast} />} />
          <Route path="upload" element={<Navigate to="/intake" replace />} />

          {/* Admin branding (ADMIN role) */}
          <Route
            path="admin"
            element={
              <Admin
                session={session}
                clientConfig={clientConfig}
                setClientConfig={setClientConfig}
                showToast={showToast}
              />
            }
          />

          {/* Catch-all redirect */}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </>
  );
}
