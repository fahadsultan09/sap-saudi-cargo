import React, { useState } from "react";

export default function DecisionModal({
  title,
  label,
  placeholder,
  submitText = "Submit",
  minLength = 0,
  busy = false,
  onSubmit,
  onCancel,
}) {
  const [text, setText] = useState("");
  const ready = !busy && text.trim().length >= minLength;

  return (
    <div className="ref-modal-overlay" role="dialog" aria-modal="true" onClick={onCancel}>
      <div className="ref-modal-box ref-modal-compact" onClick={(e) => e.stopPropagation()}>
        <div className="ref-modal-header">
          <h3 className="ref-modal-title">{title}</h3>
          <button
            type="button"
            className="ref-modal-close-btn"
            onClick={onCancel}
            aria-label="Close"
            disabled={busy}
          >
            ✕
          </button>
        </div>
        <div className="ref-modal-body">
          {label && <p className="ref-modal-label">{label}</p>}
          <textarea
            className="ref-modal-textarea"
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={placeholder}
            rows={4}
            autoFocus
          />
          {minLength > 0 && text.trim().length < minLength && (
            <div className="ref-modal-hint">
              Please enter at least {minLength} characters.
            </div>
          )}
          <div className="ref-modal-footer-actions">
            <button type="button" className="ref-btn-edit" onClick={onCancel} disabled={busy}>
              Cancel
            </button>
            <button
              type="button"
              className="ref-btn-approve"
              disabled={!ready}
              onClick={() => onSubmit?.(text.trim())}
            >
              {busy ? "Submitting..." : submitText}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
