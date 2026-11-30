import React from "react";

export default function FilterCard({ icon, title, value, unit, sub, arrow = "⌄", onClick }) {
  return (
    <div className="ref-filter-card" style={onClick ? { cursor: "pointer" } : undefined} onClick={onClick}>
      <div className="ref-filter-card-header">
        <div style={{ display: "flex", alignItems: "center", gap: "0.35rem" }}>
          <span>{icon} {title}</span>
        </div>
        <span>{arrow}</span>
      </div>
      <div className="ref-filter-card-val">
        {value} <span>{unit}</span>
      </div>
      <p className="ref-filter-card-sub">{sub}</p>
    </div>
  );
}
