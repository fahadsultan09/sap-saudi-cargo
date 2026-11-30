import React from "react";
import "../styles/Pagination.css";

export default function Pagination({ offset, limit, total, pageSizeOptions, onOffsetChange, onLimitChange }) {
  const from = total === 0 ? 0 : offset + 1;
  const to = Math.min(offset + limit, total);
  const hasPrev = offset > 0;
  const hasNext = offset + limit < total;
  const lastOffset = Math.max(0, Math.floor((total - 1) / limit) * limit);

  return (
    <div className="ref-pagination">
      <span className="ref-pagination-info">
        {from}-{to} of {total}
      </span>

      {pageSizeOptions?.length > 0 && (
        <select
          className="ref-pagination-size"
          value={limit}
          aria-label="Rows per page"
          onChange={(e) => onLimitChange(Number(e.target.value))}
        >
          {pageSizeOptions.map((n) => (
            <option key={n} value={n}>{n} / page</option>
          ))}
        </select>
      )}

      <div className="ref-pagination-btns">
        <button type="button" disabled={!hasPrev} onClick={() => onOffsetChange(0)} aria-label="First page">«</button>
        <button type="button" disabled={!hasPrev} onClick={() => onOffsetChange(Math.max(0, offset - limit))} aria-label="Previous page">‹</button>
        <button type="button" disabled={!hasNext} onClick={() => onOffsetChange(offset + limit)} aria-label="Next page">›</button>
        <button type="button" disabled={!hasNext} onClick={() => onOffsetChange(lastOffset)} aria-label="Last page">»</button>
      </div>
    </div>
  );
}