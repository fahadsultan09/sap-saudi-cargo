import React, { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import { canApprove, config, saveUserId } from "../lib/config";
import { apiJson, signOutUrl } from "../lib/api";
import "../reference-portal.css";
import AssistantDrawer from "../components/AssistantDrawer";
import AssistantWidget from "./AssistantWidget";

export const ROLES = {
  APPROVER: "APPROVER",
  PROCESSOR: "PROCESSOR",
};

export const APPROVER_VISIBLE_STATUSES = new Set([
  "NEEDS_REVIEW",
  "RETURNED",
  "PENDING_APPROVAL",
  "APPROVED",
  "REJECTED",
  "POSTING",
  "POSTED",
  "POSTING_ERROR",
]);

export const PROCESSOR_VISIBLE_STATUSES = new Set([
  "NEEDS_REVIEW",
  "RETURNED",
  "PROCESSING_ERROR",
  "APPROVED",
  "REJECTED",
  "POSTING",
  "POSTED",
  "POSTING_ERROR",
]);

export const ROLE_VISIBLE_STATUSES = {
  [ROLES.APPROVER]: APPROVER_VISIBLE_STATUSES,
  [ROLES.PROCESSOR]: PROCESSOR_VISIBLE_STATUSES,
};

export const STATUS_META = {
  NEEDS_REVIEW: { label: "Needs Review", variant: "warning" },
  RETURNED: { label: "Returned", variant: "warning" },
  PENDING_APPROVAL: { label: "Pending Approval", variant: "info" },
  PROCESSING_ERROR: { label: "Processing Error", variant: "danger" },
  APPROVED: { label: "Approved", variant: "success" },
  REJECTED: { label: "Rejected", variant: "danger" },
  POSTING: { label: "Posting", variant: "info" },
  POSTED: { label: "Posted", variant: "success" },
  POSTING_ERROR: { label: "Posting Error", variant: "danger" },
};

export function getVisibleStatuses(role) {
  const set = ROLE_VISIBLE_STATUSES[role];
  return set ? Array.from(set) : [];
}

export function canViewStatus(role, status) {
  const set = ROLE_VISIBLE_STATUSES[role];
  return set ? set.has(status) : false;
}

function normalizeRole(rawRole, fallbackApprover) {
  const upper = String(rawRole || "").toUpperCase();
  if (upper === ROLES.APPROVER) return ROLES.APPROVER;
  if (upper === ROLES.PROCESSOR) return ROLES.PROCESSOR;
  return fallbackApprover ? ROLES.APPROVER : ROLES.PROCESSOR;
}

export default function Shell({ userId, onUserChange, onSignOut, toast, session, localUser }) {
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [roleDropdownOpen, setRoleDropdownOpen] = useState(false);
  const [reviewCount, setReviewCount] = useState(5);
  const location = useLocation();
  const navigate = useNavigate();
  const searchInputRef = useRef(null);

  // Header search state
  const searchBoxRef = useRef(null);
  const searchReqId = useRef(0);
  const casesCache = useRef({ items: [], loadedAt: 0, loading: null });
  const [searchText, setSearchText] = useState("");
  const [searchResults, setSearchResults] = useState([]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchLoading, setSearchLoading] = useState(false);
  const [assistantOpen, setAssistantOpen] = useState(false);

  const user = localUser;
  const activeRole = normalizeRole(
    session?.role || user?.role,
    typeof canApprove === "function" ? canApprove(user || session) : false
  );
  const visibleStatuses = getVisibleStatuses(activeRole);

  function handleSignOut() {
    setRoleDropdownOpen(false);
    if (onSignOut) {
      onSignOut();
    } else {
      saveUserId("");
      window.location.href = signOutUrl();
    }
  }

  // Clear cached cases when role or user changes
  useEffect(() => {
    casesCache.current = { items: [], loadedAt: 0, loading: null };
    setSearchResults([]);
  }, [userId, activeRole]);

  useEffect(() => {
    function handleKeyDown(e) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        searchInputRef.current?.focus();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, []);

  // Pages through /api/v1/cases (max 200 per call) and caps at 2000 cases.
  async function loadAllCases() {
    const all = [];
    for (let offset = 0; offset < 2000; offset += 200) {
      const data = await apiJson("GET", `/api/v1/cases?limit=200&offset=${offset}`);
      const items = data?.items || [];
      all.push(...items);
      if (items.length < 200 || all.length >= (data?.total ?? 0)) break;
    }
    return all;
  }

  // Reuses the cache for 60 seconds. Concurrent calls share one request.
  function getCases() {
    const cache = casesCache.current;
    if (Date.now() - cache.loadedAt < 60000) return Promise.resolve(cache.items);
    if (!cache.loading) {
      cache.loading = loadAllCases()
        .then((items) => {
          cache.items = items;
          cache.loadedAt = Date.now();
          return items;
        })
        .finally(() => {
          cache.loading = null;
        });
    }
    return cache.loading;
  }

  // Partial, case-insensitive match on PO, invoice number, supplier name and supplier id.
  // Exact PO or invoice hits first, then starts-with, then contains.
  function filterCases(items, text, role) {
    const t = text.toLowerCase();
    const ranked = [];
    for (const c of items) {
      if (!canViewStatus(role, c.status)) continue;

      const po = String(c.po_number || "").toLowerCase();
      const inv = String(c.invoice_number || "").toLowerCase();
      const name = String(c.supplier_name || "").toLowerCase();
      const sid = String(c.supplier_id || "").toLowerCase();

      let rank = null;
      if (po === t || inv === t) rank = 0;
      else if (po.startsWith(t) || inv.startsWith(t) || name.startsWith(t)) rank = 1;
      else if (po.includes(t) || inv.includes(t) || name.includes(t) || sid.includes(t)) rank = 2;

      if (rank !== null) ranked.push({ rank, item: { ...c, case_id: c.id } });
    }
    ranked.sort(
      (a, b) =>
        a.rank - b.rank ||
        String(b.item.created_at).localeCompare(String(a.item.created_at))
    );
    return ranked.slice(0, 8).map((r) => r.item);
  }

  useEffect(() => {
    const text = searchText.trim();
    if (text.length < 2) {
      setSearchResults([]);
      setSearchLoading(false);
      return;
    }
    const reqId = ++searchReqId.current;
    setSearchLoading(true);
    getCases()
      .then((items) => {
        if (reqId !== searchReqId.current) return; // a newer search started
        setSearchResults(filterCases(items, text, activeRole));
      })
      .catch(() => {
        if (reqId === searchReqId.current) setSearchResults([]);
      })
      .finally(() => {
        if (reqId === searchReqId.current) setSearchLoading(false);
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchText, activeRole]);

  // Close the dropdown when clicking outside the search box.
  useEffect(() => {
    function onDocClick(e) {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target)) {
        setSearchOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  function openCase(item) {
    setSearchOpen(false);
    setSearchText("");
    setSearchResults([]);
    navigate(`/cases/${item.case_id}`); // change this to match your router
  }

  function handleSearchKeyDown(e) {
    if (e.key === "Escape") {
      setSearchOpen(false);
      e.currentTarget.blur();
    } else if (e.key === "Enter" && searchResults.length > 0) {
      openCase(searchResults[0]);
    }
  }

  const displayName = session?.name || user?.name || "Faizan Saleem";
  const roleLabel =
    (session?.role &&
      config.users.find((u) => u.role === session.role)?.roleLabel) ||
    user?.roleLabel ||
    session?.role ||
    "Processor";

  useEffect(() => {
    let alive = true;
    async function loadPendingCount() {
      try {
        const data = await apiJson("GET", "/api/v1/cases?limit=200");
        if (alive && data?.items) {
          const actionStatuses =
            activeRole === ROLES.APPROVER
              ? new Set(["NEEDS_REVIEW", "RETURNED", "PENDING_APPROVAL"])
              : new Set(["NEEDS_REVIEW", "RETURNED", "PROCESSING_ERROR"]);

          const pending = data.items.filter(
            (c) =>
              canViewStatus(activeRole, c.status) &&
              actionStatuses.has(c.status)
          );
          setReviewCount(pending.length);
        }
      } catch (err) {
        // gracefully keep default
      }
    }
    loadPendingCount();
    return () => { alive = false; };
  }, [userId, activeRole]);

  return (
    <div className="ref-shell">
      {/* 1. Shell Header */}
      <header className="ref-header">
        <div className="ref-header-left">
          <button
            type="button"
            className="ref-hamburger-btn"
            onClick={() => setSidebarOpen(!sidebarOpen)}
            aria-label="Toggle Navigation"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
              <line x1="3" y1="12" x2="21" y2="12"></line>
              <line x1="3" y1="6" x2="21" y2="6"></line>
              <line x1="3" y1="18" x2="21" y2="18"></line>
            </svg>
          </button>

          <NavLink to="/" className="ref-brand">
            <img
              src="/national-foods-logo.svg"
              alt="National Foods Limited"
              className="ref-brand-logo-img"
            />
            <div className="ref-brand-text">
              <span className="ref-brand-title">
                National Foods
                <span className="ref-nfl-badge">AP PORTAL</span>
              </span>
              <span className="ref-brand-sub">AUTONOMOUS INVOICE INTELLIGENCE</span>
            </div>
          </NavLink>
        </div>

        <div className="ref-header-center">
          <div className="ref-search-wrap" ref={searchBoxRef}>
            <div className="ref-search-capsule">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" style={{ opacity: 0.65 }}>
                <circle cx="11" cy="11" r="8"></circle>
                <line x1="21" y1="21" x2="16.65" y2="16.65"></line>
              </svg>
              <input
                type="text"
                ref={searchInputRef}
                className="ref-search-input"
                placeholder="Search invoices, PO numbers, suppliers, or ledger accounts..."
                value={searchText}
                onChange={(e) => {
                  setSearchText(e.target.value);
                  setSearchOpen(true);
                }}
                onFocus={() => {
                  setSearchOpen(true);
                  getCases().catch(() => { }); // warm the cache
                }}
                onKeyDown={handleSearchKeyDown}
              />
            </div>

            {searchOpen && searchText.trim().length >= 2 && (
              <div className="ref-search-dropdown">
                {searchLoading && searchResults.length === 0 && (
                  <div className="ref-search-empty">Searching...</div>
                )}
                {!searchLoading && searchResults.length === 0 && (
                  <div className="ref-search-empty">No matching invoices</div>
                )}
                {searchResults.map((item) => (
                  <button
                    key={item.case_id}
                    type="button"
                    className="ref-search-item"
                    onMouseDown={(e) => e.preventDefault()}
                    onClick={() => openCase(item)}
                  >
                    <div className="ref-search-item-main">
                      <strong>{item.invoice_number || "No invoice number"}</strong>
                      <span>{item.supplier_name || "Unknown supplier"}</span>
                    </div>
                    <div className="ref-search-item-meta">
                      {item.po_number && <span>PO {item.po_number}</span>}
                      {item.total_amount && (
                        <span>{item.currency} {item.total_amount}</span>
                      )}
                      <span className="ref-search-status">
                        {STATUS_META[item.status]?.label || item.status}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="ref-header-right">
          <button type="button" className="ref-notify-btn" aria-label="Notifications" title="Live Agent Alerts">
            <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"></path>
              <path d="M13.73 21a2 2 0 0 1-3.46 0"></path>
            </svg>
            <span className="ref-notify-dot"></span>
          </button>

          <div className="ref-user-menu" style={{ position: "relative" }}>
            <div
              className="ref-role-pill"
              onClick={() => setRoleDropdownOpen(!roleDropdownOpen)}
              title="Click to switch role"
            >
              <span className="ref-role-dot"></span>
              <span>{roleLabel}</span>
              <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" style={{ opacity: 0.7 }}>
                <polyline points="6 9 12 15 18 9"></polyline>
              </svg>
            </div>

            {roleDropdownOpen && (
              <div className="ref-role-popover">
                <div className="ref-user-popover-info">
                  <div className="ref-user-popover-name">{displayName}</div>
                  <div className="ref-user-popover-sub">National Foods · AP Finance</div>
                  <span className="ref-user-popover-badge">{roleLabel}</span>
                </div>
                <div className="ref-role-popover-header">Switch Simulated Role</div>
                {config.users.map((u) => (
                  <button
                    key={u.id}
                    type="button"
                    className={`ref-role-option ${u.id === user?.id ? "active" : ""}`}
                    onClick={() => {
                      onUserChange(u.id);
                      setRoleDropdownOpen(false);
                    }}
                  >
                    <span>{u.roleLabel} ({u.name})</span>
                    {u.id === user?.id && <span>✓</span>}
                  </button>
                ))}
                <div className="ref-role-popover-divider"></div>
                <button
                  type="button"
                  className="ref-signout-btn"
                  onClick={handleSignOut}
                >
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"></path>
                    <polyline points="16 17 21 12 16 7"></polyline>
                    <line x1="21" y1="12" x2="9" y2="12"></line>
                  </svg>
                  <span>Sign Out</span>
                </button>
              </div>
            )}
          </div>

          <div
            className="ref-avatar"
            onClick={() => setRoleDropdownOpen(!roleDropdownOpen)}
            style={{ cursor: "pointer" }}
            title={`Signed in as: ${displayName} (Click for menu)`}
          >
            {displayName.slice(0, 2).toUpperCase()}
          </div>
        </div>
      </header>

      {/* 2. Shell Body */}
      <div className="ref-body">
        {sidebarOpen && (
          <aside className="ref-sidebar">
            <div className="ref-nav-group-title">AI RUNWAY</div>
            <ul className="ref-nav-list">
              <li>
                <NavLink
                  to="/"
                  end
                  className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}
                >
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <rect x="3" y="3" width="7" height="7"></rect>
                    <rect x="14" y="3" width="7" height="7"></rect>
                    <rect x="14" y="14" width="7" height="7"></rect>
                    <rect x="3" y="14" width="7" height="7"></rect>
                  </svg>
                  <span>Dashboard</span>
                </NavLink>
              </li>
              <li>
                <NavLink
                  to="/intake"
                  className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}
                >
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
                    <polyline points="17 8 12 3 7 8"></polyline>
                    <line x1="12" y1="3" x2="12" y2="15"></line>
                  </svg>
                  <span>Upload Invoices</span>
                  <span className="ref-nav-badge-pill">NFL AI</span>
                </NavLink>
              </li>
            </ul>

            <div className="ref-nav-group-title">INVOICE MANAGEMENT</div>
            <ul className="ref-nav-list">
              <li>
                <NavLink
                  to="/worklist"
                  className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}
                >
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                    <polyline points="14 2 14 8 20 8"></polyline>
                    <line x1="16" y1="13" x2="8" y2="13"></line>
                    <line x1="16" y1="17" x2="8" y2="17"></line>
                    <polyline points="10 9 9 9 8 9"></polyline>
                  </svg>
                  <span>Invoices</span>
                </NavLink>
              </li>
              <li>
                <NavLink
                  to="/credit-notes"
                  className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}
                >
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                    <polyline points="14 2 14 8 20 8"></polyline>
                    <line x1="8" y1="15" x2="16" y2="15"></line>
                  </svg>
                  <span>Credit Notes</span>
                </NavLink>
              </li>
            </ul>

            <div className="ref-nav-group-title">GOVERNANCE & AUDIT</div>
            <ul className="ref-nav-list">
              <li>
                <NavLink
                  to="/approvals"
                  className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}
                >
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path>
                    <polyline points="9 12 11 14 15 10"></polyline>
                  </svg>
                  <span>Review & Exceptions</span>
                  <span className="ref-nav-count-badge">{reviewCount}</span>
                </NavLink>
              </li>
            </ul>

            {/* Sidebar Bottom: SAP S/4HANA Sync Card */}
            {/* <div className="ref-sidebar-footer">
              <div className="ref-sync-card">
                <div className="ref-sync-head">
                  <span className="ref-sync-dot"></span>
                  <span className="ref-sync-title">SAP S/4HANA · LIVE</span>
                </div>
                <div className="ref-sync-detail">NFL Automated Supply Chain</div>
                <div className="ref-sync-progress-track">
                  <div className="ref-sync-progress-fill" style={{ width: "98.4%" }}></div>
                </div>
                <div className="ref-sync-stat">
                  <span>3-Way PO Match</span>
                  <strong>98.4%</strong>
                </div>
              </div>
            </div> */}
          </aside>
        )}

        <main className="ref-main-content">
          <Outlet context={{ activeRole, visibleStatuses, canViewStatus }} />
        </main>
      </div>

      {toast && (
        <div style={{
          position: "fixed",
          bottom: "24px",
          right: "24px",
          background: "rgba(15, 23, 42, 0.95)",
          color: "#ffffff",
          padding: "12px 20px",
          borderRadius: "10px",
          border: "1px solid rgba(255, 255, 255, 0.15)",
          boxShadow: "0 12px 32px rgba(0,0,0,0.35)",
          backdropFilter: "blur(12px)",
          fontSize: "0.9rem",
          fontWeight: 600,
          zIndex: 9999
        }}>
          {toast}
        </div>
      )}
      <AssistantWidget position="bottom-left" />
    </div>
  );
}