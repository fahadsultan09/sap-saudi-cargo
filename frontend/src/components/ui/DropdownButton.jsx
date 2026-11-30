import React from "react";

export default function DropdownButton({ label, onClick }) {
  return (
    <div className="ref-dropdown-btn" onClick={onClick}>
      <span>{label}</span>
      <span style={{ fontSize: "0.7rem" }}>⌄</span>
    </div>
  );
}
