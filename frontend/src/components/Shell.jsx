import React, { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { apiJson, signOutUrl } from "../lib/api";
import { canAdmin } from "../lib/config";
import { formatStatus, STATUS_META } from "../constants/statuses";
import { APP_COPY } from "../locales/en";
import { STATS_REFRESH_MS } from "../lib/constants";
import useDebounce from "../hooks/useDebounce";
import NotificationBell from "./NotificationBell";
import "../reference-portal.css";

function getInitials(name) {
  const parts = String(name || "").trim().split(/\s+/).filter(Boolean);
  if (parts.length >= 2) return `${parts[0][0]}${parts[1][0]}`.toUpperCase();
  return String(parts[0] || "US").slice(0, 2).toUpperCase();
}

export default function Shell({ toast, session, clientConfig }) {
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const [stats, setStats] = useState(null);
  const navigate = useNavigate();
  const searchInputRef = useRef(null);
  const userMenuRef = useRef(null);

  // Header search state (debounced server-side search via /api/v1/cases/search)
  const searchBoxRef = useRef(null);
  const searchReqId = useRef(0);
  const [searchText, setSearchText] = useState("");
  const [searchResults, setSearchResults] = useState([]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchLoading, setSearchLoading] = useState(false);

  const debouncedSearch = useDebounce(searchText.trim(), 250);

  function handleSignOut() {
    setUserMenuOpen(false);
    window.location.assign(signOutUrl());
  }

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

  useEffect(() => {
    function onDocClick(e) {
      if (searchBoxRef.current && !searchBoxRef.current.contains(e.target)) {
        setSearchOpen(false);
      }
      if (userMenuRef.current && !userMenuRef.current.contains(e.target)) {
        setUserMenuOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  // Debounced server-side search — never pre-loads 2000 cases into browser memory.
  useEffect(() => {
    if (debouncedSearch.length < 2) {
      setSearchResults([]);
      setSearchLoading(false);
      return;
    }
    const reqId = ++searchReqId.current;
    setSearchLoading(true);
    apiJson("GET", `/api/v1/cases/search?q=${encodeURIComponent(debouncedSearch)}&limit=8`)
      .then((data) => {
        if (reqId !== searchReqId.current) return;
        setSearchResults(data?.items || []);
      })
      .catch(() => {
        if (reqId === searchReqId.current) setSearchResults([]);
      })
      .finally(() => {
        if (reqId === searchReqId.current) setSearchLoading(false);
      });
  }, [debouncedSearch]);

  // Lightweight /stats polling (only when tab is visible; paused otherwise).
  useEffect(() => {
    let alive = true;
    async function loadStats() {
      if (document.visibilityState === "hidden") return;
      try {
        const data = await apiJson("GET", "/api/v1/cases/stats");
        if (alive && data) setStats(data);
      } catch {
        // Keep last known stats
      }
    }
    loadStats();
    const timer = setInterval(loadStats, STATS_REFRESH_MS);
    const onVis = () => {
      if (document.visibilityState === "visible") loadStats();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      alive = false;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, []);

  function openCase(item) {
    setSearchOpen(false);
    setSearchText("");
    setSearchResults([]);
    navigate(`/cases/${item.case_id || item.id}`);
  }

  function handleSearchKeyDown(e) {
    if (e.key === "Escape") {
      setSearchOpen(false);
      e.currentTarget.blur();
    } else if (e.key === "Enter" && searchResults.length > 0) {
      openCase(searchResults[0]);
    }
  }

  const branding = clientConfig?.branding || {};
  const appTitle = branding.appTitle || "National Foods";
  const appSubtitle = branding.appSubtitle || "AUTONOMOUS INVOICE INTELLIGENCE";
  const logoSrc = branding.logo || "/national-foods-logo.svg";

  const displayName = session?.name || session?.userId || "User";
  const roleLabel = session?.roleLabel || formatStatus(session?.role) || "User";
  const reviewCount = stats?.needs_attention ?? 0;
  const totalCases = stats?.total ?? 0;
  const clearedCases = stats?.cleared ?? 0;
  const clearedRate = totalCases > 0 ? Math.round((clearedCases / totalCases) * 100) : 0;

  return (
    <div className="ref-shell">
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
            <img src={logoSrc} alt={appTitle} className="ref-brand-logo-img" />
            <div className="ref-brand-text">
              <span className="ref-brand-title">
                {appTitle}
                <span className="ref-nfl-badge">AP PORTAL</span>
              </span>
              <span className="ref-brand-sub">{appSubtitle}</span>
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
                placeholder={APP_COPY.common.searchPlaceholder}
                value={searchText}
                onChange={(e) => {
                  setSearchText(e.target.value);
                  setSearchOpen(true);
                }}
                onFocus={() => setSearchOpen(true)}
                onKeyDown={handleSearchKeyDown}
              />
            </div>

            {searchOpen && searchText.trim().length >= 2 && (
              <div className="ref-search-dropdown">
                {searchLoading && searchResults.length === 0 && (
                  <div className="ref-search-empty">{APP_COPY.common.searching}</div>
                )}
                {!searchLoading && searchResults.length === 0 && (
                  <div className="ref-search-empty">{APP_COPY.common.noSearchResults}</div>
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
                      <strong>{item.invoice_number || APP_COPY.common.unnumberedInvoice}</strong>
                      <span>{item.supplier_name || APP_COPY.common.unknownSupplier}</span>
                    </div>
                    <div className="ref-search-item-meta">
                      {item.po_number && <span>PO {item.po_number}</span>}
                      {item.total_amount && (
                        <span>{item.currency} {item.total_amount}</span>
                      )}
                      <span className="ref-search-status">
                        {STATUS_META[item.status]?.label || formatStatus(item.status)}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            )}
          </div>
        </div>

        <div className="ref-header-right">
          <NotificationBell />

          <div className="ref-user-menu" ref={userMenuRef} style={{ position: "relative" }}>
            <button
              type="button"
              className="ref-role-pill"
              onClick={() => setUserMenuOpen((v) => !v)}
              title="Account & Sign Out"
            >
              <span className="ref-role-dot"></span>
              <span>{roleLabel}</span>
              <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" style={{ opacity: 0.7 }}>
                <polyline points="6 9 12 15 18 9"></polyline>
              </svg>
            </button>

            {userMenuOpen && (
              <div className="ref-role-popover">
                <div className="ref-user-popover-info">
                  <div className="ref-user-popover-name">{displayName}</div>
                  {session?.email && (
                    <div className="ref-user-popover-sub">{session.email}</div>
                  )}
                  <div className="ref-user-popover-sub">{appTitle} · AP Finance</div>
                  <span className="ref-user-popover-badge">{roleLabel}</span>
                </div>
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
                  <span>{APP_COPY.common.signOut}</span>
                </button>
              </div>
            )}
          </div>

          <button
            type="button"
            className="ref-avatar"
            onClick={() => setUserMenuOpen((v) => !v)}
            title={`Signed in as: ${displayName} (${roleLabel})`}
          >
            {getInitials(displayName)}
          </button>
        </div>
      </header>

      <div className="ref-body">
        {sidebarOpen && (
          <aside className="ref-sidebar">
            <div className="ref-nav-group-title">{APP_COPY.nav.groups.runway}</div>
            <ul className="ref-nav-list">
              <li>
                <NavLink to="/" end className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <rect x="3" y="3" width="7" height="7"></rect>
                    <rect x="14" y="3" width="7" height="7"></rect>
                    <rect x="14" y="14" width="7" height="7"></rect>
                    <rect x="3" y="14" width="7" height="7"></rect>
                  </svg>
                  <span>{APP_COPY.nav.items.dashboard}</span>
                </NavLink>
              </li>
              <li>
                <NavLink to="/intake" className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
                    <polyline points="17 8 12 3 7 8"></polyline>
                    <line x1="12" y1="3" x2="12" y2="15"></line>
                  </svg>
                  <span>{APP_COPY.nav.items.upload}</span>
                </NavLink>
              </li>
            </ul>

            <div className="ref-nav-group-title">{APP_COPY.nav.groups.management}</div>
            <ul className="ref-nav-list">
              <li>
                <NavLink to="/worklist" className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                    <polyline points="14 2 14 8 20 8"></polyline>
                    <line x1="16" y1="13" x2="8" y2="13"></line>
                    <line x1="16" y1="17" x2="8" y2="17"></line>
                  </svg>
                  <span>{APP_COPY.nav.items.invoices}</span>
                </NavLink>
              </li>
              <li>
                <NavLink to="/credit-notes" className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"></path>
                    <polyline points="14 2 14 8 20 8"></polyline>
                    <line x1="8" y1="15" x2="16" y2="15"></line>
                  </svg>
                  <span>{APP_COPY.nav.items.creditNotes}</span>
                </NavLink>
              </li>
            </ul>

            <div className="ref-nav-group-title">{APP_COPY.nav.groups.governance}</div>
            <ul className="ref-nav-list">
              <li>
                <NavLink to="/approvals" className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}>
                  <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"></path>
                    <polyline points="9 12 11 14 15 10"></polyline>
                  </svg>
                  <span>{APP_COPY.nav.items.reviewQueue}</span>
                  <span className="ref-nav-count-badge">{reviewCount}</span>
                </NavLink>
              </li>
              {canAdmin(session) && (
                <li>
                  <NavLink to="/admin" className={({ isActive }) => `ref-nav-item${isActive ? " active" : ""}`}>
                    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <circle cx="12" cy="12" r="3"></circle>
                      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"></path>
                    </svg>
                    <span>{APP_COPY.nav.items.admin}</span>
                  </NavLink>
                </li>
              )}
            </ul>

            <div className="ref-sidebar-footer">
              <div className="ref-sync-card">
                <div className="ref-sync-head">
                  <span className="ref-sync-dot"></span>
                  <span className="ref-sync-title">{APP_COPY.nav.pipelineCardTitle}</span>
                </div>
                <div className="ref-sync-detail">{APP_COPY.nav.pipelineCardSubtitle}</div>
                <div className="ref-sync-progress-track">
                  <div className="ref-sync-progress-fill" style={{ width: `${clearedRate}%` }}></div>
                </div>
                <div className="ref-sync-stat">
                  <span>{clearedCases}/{totalCases} Cleared</span>
                  <strong>{clearedRate}%</strong>
                </div>
              </div>
            </div>
          </aside>
        )}

        <main className="ref-main-content">
          <Outlet context={{ session, stats, clientConfig }} />
        </main>
      </div>

      {toast && <div className="ref-toast-banner">{toast}</div>}
    </div>
  );
}
