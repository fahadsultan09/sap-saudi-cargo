import React from "react";

export default function DropdownButton({ label, onClick }) {
  return (
    <div className="ref-dropdown-btn" onClick={onClick}>
      <span>{label}</span>
      <span style={{ fontSize: "var(--fs-body, 12px)" }}>⌄</span>
    </div>
  );
}
