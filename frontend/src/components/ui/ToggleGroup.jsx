import React from "react";

// options: [{ value, label }]
export default function ToggleGroup({ options, value, onChange, outlined = false }) {
  return (
    <div
      className="ref-toggle-group"
      style={outlined ? { background: "#ffffff", border: "1px solid var(--ref-line)" } : undefined}
    >
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            className={`ref-toggle-btn ${active ? "active" : ""}`}
            style={outlined ? { color: active ? "var(--apex-brand)" : "#64748b" } : undefined}
            onClick={() => onChange(o.value)}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}
