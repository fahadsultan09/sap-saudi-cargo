import React from "react";

export default function FilterCard({ icon, title, value, unit, sub, arrow, active = false, onClick }) {
  return (
    <button
      type="button"
      className={`ref-filter-card${onClick ? " interactive" : ""}${active ? " active" : ""}`}
      onClick={onClick}
      disabled={!onClick}
    >
      <div className="ref-filter-card-header">
        <div style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
          <span>{icon} {title}</span>
        </div>
        {arrow ? <span>{arrow}</span> : null}
      </div>
      <div className="ref-filter-card-val">
        {value} {unit ? <span>{unit}</span> : null}
      </div>
      <p className="ref-filter-card-sub" title={sub}>{sub}</p>
    </button>
  );
}
