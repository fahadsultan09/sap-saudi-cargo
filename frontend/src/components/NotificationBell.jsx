import React, { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  fetchNotifications,
  fetchNotificationUnreadCount,
  markAllNotificationsRead,
  markNotificationRead,
} from "../lib/api";
import { STATS_REFRESH_MS } from "../lib/constants";
import { formatDateTime } from "../lib/pipeline";

export default function NotificationBell() {
  const navigate = useNavigate();
  const wrapRef = useRef(null);
  const [open, setOpen] = useState(false);
  const [unread, setUnread] = useState(0);
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(false);

  const refreshCount = useCallback(async () => {
    if (document.visibilityState === "hidden") return;
    try {
      const data = await fetchNotificationUnreadCount();
      setUnread(Number(data?.unread) || 0);
    } catch {
      // Keep last known count
    }
  }, []);

  const loadInbox = useCallback(async () => {
    setLoading(true);
    try {
      const data = await fetchNotifications({ limit: 20 });
      setItems(Array.isArray(data?.items) ? data.items : []);
      setUnread(Number(data?.unread) || 0);
    } catch {
      setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    refreshCount();
    const timer = setInterval(refreshCount, STATS_REFRESH_MS);
    const onVis = () => {
      if (document.visibilityState === "visible") refreshCount();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [refreshCount]);

  useEffect(() => {
    function onDocClick(e) {
      if (wrapRef.current && !wrapRef.current.contains(e.target)) {
        setOpen(false);
      }
    }
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, []);

  async function toggleOpen() {
    const next = !open;
    setOpen(next);
    if (next) await loadInbox();
  }

  async function openNote(note) {
    if (note?.unread && note.id) {
      try {
        const res = await markNotificationRead(note.id);
        setUnread(Number(res?.unread) || 0);
        setItems((prev) =>
          prev.map((n) => (n.id === note.id ? { ...n, unread: false, read_at: new Date().toISOString() } : n))
        );
      } catch {
        // Still navigate
      }
    }
    setOpen(false);
    if (note?.case_id) {
      navigate(`/cases/${note.case_id}?back=/approvals&backLabel=${encodeURIComponent("Back to Review & Exceptions")}`);
    } else {
      navigate("/approvals?filter=assigned_to_me");
    }
  }

  async function clearAll() {
    try {
      await markAllNotificationsRead();
      setUnread(0);
      setItems((prev) => prev.map((n) => ({ ...n, unread: false, read_at: n.read_at || new Date().toISOString() })));
    } catch {
      // ignore
    }
  }

  return (
    <div className="ref-notify-wrap" ref={wrapRef}>
      <button
        type="button"
        className="ref-notify-btn"
        aria-label={unread > 0 ? `${unread} unread notifications` : "Notifications"}
        aria-expanded={open}
        title={unread > 0 ? `${unread} pending for you` : "Notifications"}
        onClick={toggleOpen}
      >
        <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9"></path>
          <path d="M13.73 21a2 2 0 0 1-3.46 0"></path>
        </svg>
        {unread > 0 && <span className="ref-notify-dot" aria-hidden="true" />}
      </button>

      {open && (
        <div className="ref-notify-panel" role="dialog" aria-label="Notifications">
          <div className="ref-notify-panel-head">
            <strong>Notifications</strong>
            <div className="ref-notify-panel-actions">
              {unread > 0 && (
                <button type="button" className="ref-notify-link" onClick={clearAll}>
                  Mark all read
                </button>
              )}
              <button
                type="button"
                className="ref-notify-link"
                onClick={() => {
                  setOpen(false);
                  navigate("/approvals?filter=assigned_to_me");
                }}
              >
                Assigned to me
              </button>
            </div>
          </div>

          <div className="ref-notify-panel-body">
            {loading && items.length === 0 && (
              <div className="ref-notify-empty">Loading…</div>
            )}
            {!loading && items.length === 0 && (
              <div className="ref-notify-empty">No notifications yet.</div>
            )}
            {items.map((note) => (
              <button
                key={note.id}
                type="button"
                className={`ref-notify-item${note.unread ? " unread" : ""}`}
                onClick={() => openNote(note)}
              >
                <div className="ref-notify-item-main">
                  <strong>{note.title || "Update"}</strong>
                  {note.body && <span>{note.body}</span>}
                </div>
                <div className="ref-notify-item-meta">
                  {formatDateTime(note.created_at)}
                </div>
              </button>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
