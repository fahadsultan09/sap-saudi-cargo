import React from "react";

export default function DecisionSuccess({
  title,
  eyebrow = "Completed",
  message,
  postingNote,
  primaryLabel = "Open Invoices Queue",
  onPrimary,
  secondaryLabel = "Stay on Case",
  onSecondary,
}) {
  return (
    <div
      className="ref-modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-labelledby="decision-success-title"
      onClick={onSecondary}
    >
      <div className="ref-modal-box ref-modal-compact ref-success-modal" onClick={(e) => e.stopPropagation()}>
        <div className="ref-modal-body ref-success-modal-body">
          <div className="ref-success-badge" aria-hidden="true">
            ✓
          </div>
          <span className="ref-hero-eyebrow">{eyebrow}</span>
          <h3 id="decision-success-title" className="ref-success-title">{title}</h3>
          {postingNote && <p className="ref-success-note">{postingNote}</p>}
          {message && <p className="ref-success-msg">{message}</p>}
          <div className="ref-modal-footer-actions ref-success-actions">
            {onSecondary && (
              <button type="button" className="ref-btn-edit" onClick={onSecondary}>
                {secondaryLabel}
              </button>
            )}
            {onPrimary && (
              <button type="button" className="ref-btn-approve" onClick={onPrimary}>
                {primaryLabel}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
