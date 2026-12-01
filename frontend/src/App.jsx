import React, { useCallback, useEffect, useState } from "react";
import { Navigate, Route, Routes, useLocation, useParams } from "react-router-dom";
import Shell from "./components/Shell";
import Home from "./pages/Home";
import Process from "./pages/Process";
import Review from "./pages/Review";
import Desk from "./pages/Desk";
import Approvals from "./pages/Approvals";
import Login from "./pages/Login";
import { apiJson, fetchSession, signOutUrl } from "./lib/api";
import { getUser, setCurrentSession } from "./lib/config";
import NationalLoader from "./loader/NationalLoader";

function CaseRedirect() {
  const { caseId } = useParams();
  return <Navigate to={`/cases/${caseId}`} replace />;
}

// Sends a signed-out visitor to the login page and remembers where they wanted to go.
function ToLogin() {
  const location = useLocation();
  const returnTo = location.pathname + location.search;
  return <Navigate to={`/login?returnTo=${encodeURIComponent(returnTo)}`} replace />;
}

export default function App() {
  const [toast, setToast] = useState("");
  const [session, setSession] = useState(null);
  const [ready, setReady] = useState(false);

  // Signed in only when the gateway session says so (not a flag in localStorage).
  const authed = Boolean(session) && session.source !== "agentic";
  const userId = session?.userId || "";

  const showToast = useCallback((message) => {
    setToast(message);
    window.clearTimeout(showToast._t);
    showToast._t = window.setTimeout(() => setToast(""), 3200);
  }, []);

  const refreshSession = useCallback(async () => {
    const me = await fetchSession();
    setCurrentSession(me);
    setSession(me);
    return me;
  }, []);

  const expireSession = useCallback(() => {
    setCurrentSession(null);
    setSession(null);
  }, []);

  // Runs on every page load and refresh: a valid session cookie keeps you signed in.
  useEffect(() => {
    refreshSession()
      .catch(() => {})
      .finally(() => setReady(true));
  }, [refreshSession]);

  // Any 401 from the backend means the session ended: drop it so the login page shows.
  useEffect(() => {
    window.addEventListener("ap-session-expired", expireSession);
    return () => window.removeEventListener("ap-session-expired", expireSession);
  }, [expireSession]);

  // Keep the session in sync with the backend: check every 4 minutes and when the tab is opened again.
  useEffect(() => {
    if (!authed) return undefined;
    async function check() {
      try {
        await apiJson("GET", "/auth/me");
      } catch (err) {
        if (err?.status === 401) expireSession();
      }
    }
    const timer = window.setInterval(check, 4 * 60 * 1000);
    const onVisible = () => {
      if (document.visibilityState === "visible") check();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [authed, expireSession]);

  // The role comes from the account, so nothing can be switched in the browser.
  function onUserChange() {
    showToast("Your role comes from your account and cannot be switched here.");
  }

  function handleSignOut() {
    setCurrentSession(null);
    window.location.href = signOutUrl();
  }

  const localUser = getUser();

  if (!ready) {
    return <NationalLoader ready={ready} />;
  }

  if (!authed) {
    return (
      <>
        <NationalLoader ready={ready} />
        <Routes>
          <Route path="/login" element={<Login />} />
          <Route path="*" element={<ToLogin />} />
        </Routes>
      </>
    );
  }

  return (
    <>
      <NationalLoader ready={ready} />
      <Routes>
        <Route path="/login" element={<Navigate to="/" replace />} />
        <Route
          element={
            <Shell
              userId={userId}
              onUserChange={onUserChange}
              onSignOut={handleSignOut}
              toast={toast}
              session={session}
              localUser={localUser}
            />
          }
        >
          <Route index element={<Home userId={userId} showToast={showToast} />} />
          <Route path="home" element={<Home userId={userId} showToast={showToast} />} />

          {/* Worklist / Desk */}
          <Route path="worklist" element={<Desk userId={userId} showToast={showToast} kind="invoice" />} />
          <Route path="desk" element={<Desk userId={userId} showToast={showToast} kind="invoice" />} />
          <Route path="credit-notes" element={<Desk userId={userId} showToast={showToast} kind="credit_note" />} />

          {/* Approvals */}
          <Route path="approvals" element={<Approvals userId={userId} showToast={showToast} />} />
          <Route path="need-review" element={<Approvals userId={userId} showToast={showToast} />} />

          {/* Case Review Detail */}
          <Route
            path="cases/:caseId"
            element={
              <Review userId={userId} onUserChange={onUserChange} showToast={showToast} />
            }
          />
          <Route
            path="review/:caseId"
            element={
              <Review userId={userId} onUserChange={onUserChange} showToast={showToast} />
            }
          />

          {/* Process / Intake */}
          <Route path="intake" element={<Process showToast={showToast} />} />
          <Route path="process/:caseId" element={<CaseRedirect />} />
          <Route path="process/new" element={<Process showToast={showToast} />} />
          <Route path="upload" element={<Navigate to="/intake" replace />} />

          {/* Catch-all redirect */}
          <Route path="*" element={<Navigate to="/" replace />} />
        </Route>
      </Routes>
    </>
  );
}