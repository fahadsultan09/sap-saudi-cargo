import React, { useCallback, useEffect, useState } from "react";
import { Navigate, Route, Routes, useParams } from "react-router-dom";
import Shell from "./components/Shell";
import Home from "./pages/Home";
import Process from "./pages/Process";
import Review from "./pages/Review";
import Desk from "./pages/Desk";
import Approvals from "./pages/Approvals";
import Login from "./pages/Login";
import { fetchSession } from "./lib/api";
import { getUser, isAuthenticated, loadUserId, saveUserId, setAuthenticated } from "./lib/config";
import NationalLoader from "./loader/NationalLoader";

function CaseRedirect() {
  const { caseId } = useParams();
  return <Navigate to={`/cases/${caseId}`} replace />;
}

export default function App() {
  const [userId, setUserId] = useState(loadUserId);
  const [authed, setAuthed] = useState(isAuthenticated);
  const [toast, setToast] = useState("");
  const [session, setSession] = useState(null);
  const [ready, setReady] = useState(false);

  const showToast = useCallback((message) => {
    setToast(message);
    window.clearTimeout(showToast._t);
    showToast._t = window.setTimeout(() => setToast(""), 3200);
  }, []);

  const refreshSession = useCallback(async () => {
    const me = await fetchSession();
    setSession(me);
    return me;
  }, []);

  useEffect(() => {
    if (authed) {
      refreshSession()
        .catch(() => {})
        .finally(() => setReady(true));
    } else {
      setReady(true);
    }
  }, [userId, authed, refreshSession]);

  function onUserChange(id) {
    saveUserId(id);
    setUserId(id);
  }

  function handleSignIn(id) {
    saveUserId(id);
    setUserId(id);
    setAuthenticated(true);
    setAuthed(true);
  }

  function handleSignOut() {
    setAuthenticated(false);
    setAuthed(false);
    showToast("Signed out of National Foods AP Console");
  }

  const localUser = getUser(userId);

  if (!authed) {
    return (
      <>
        <NationalLoader ready={ready} />
        <Routes>
          <Route
            path="/login"
            element={<Login onSignIn={handleSignIn} showToast={showToast} />}
          />
          <Route path="*" element={<Navigate to="/login" replace />} />
        </Routes>
      </>
    );
  }

  return (
    <>
      <NationalLoader ready={ready} />
      <Routes>
        <Route
          path="/login"
          element={<Login onSignIn={handleSignIn} showToast={showToast} />}
        />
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
