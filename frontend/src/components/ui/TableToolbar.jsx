import React from "react";

// left/right are just slots. Put any filter components in them.
export default function TableToolbar({ left, right }) {
  return (
    <div className="ref-table-controls">
      <div className="ref-controls-left">{left}</div>
      <div className="ref-controls-right">{right}</div>
    </div>
  );
}
