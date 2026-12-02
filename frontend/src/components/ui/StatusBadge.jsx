import React from "react";
import { formatStatus, statusVariant } from "../../constants/statuses";

const VARIANT_STYLES = {
  success: { backgroundColor: "#dcfce7", color: "#15803d", border: "1px solid #86efac" },
  warning: { backgroundColor: "#fef3c7", color: "#92400e", border: "1px solid #fcd34d" },
  info: { backgroundColor: "#eff6ff", color: "#1d4ed8", border: "1px solid #bfdbfe" },
  danger: { backgroundColor: "#fee2e2", color: "#b91c1c", border: "1px solid #fca5a5" },
};

export default function StatusBadge({ status }) {
  const variant = statusVariant(status);
  const style = VARIANT_STYLES[variant] || VARIANT_STYLES.warning;
  return (
    <span className="ref-status-pill-badge" style={style}>
      {formatStatus(status)}
    </span>
  );
}
