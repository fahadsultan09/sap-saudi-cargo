import React from "react";

export default function StatusBadge({ status }) {
  const approved = status === "APPROVED";
  return (
    <span
      style={{
        display: "inline-block",
        padding: "0.2rem 0.55rem",
        borderRadius: "9999px",
        fontSize: "var(--fs-body, 12px)",
        fontWeight: 700,
        backgroundColor: approved ? "rgba(21, 128, 61, 0.12)" : "#fef3c7",
        color: approved ? "var(--nfl-green, #15803d)" : "#8a5300",
      }}
    >
      {status || "NEEDS_REVIEW"}
    </span>
  );
}
