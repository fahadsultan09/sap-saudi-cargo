import React, { useEffect, useMemo, useState } from "react";
import Pagination from "./Pagination";

/**
 * columns: [{ key, header, width?, hidden?, align?, render?(row, index), accessor?(row) }]
 * rows:    array of plain objects. DataTable does not fetch or filter anything.
 *
 * Pagination is off unless `pagination` is true.
 *   Client mode (default): pass all rows, the table slices them.
 *   Server mode: pass `onPageChange({ offset, limit })`, plus `offset`, `limit`
 *   and `total`. The rows you pass are treated as the current page.
 *
 * resetKey: change it (search text, tab, etc.) to jump back to the first page.
 */
export default function DataTable({
    columns,
    rows,
    rowKey = "id",
    loading = false,
    loadingText = "Loading...",
    emptyText = "No records found.",
    selectable = false,
    onSelectionChange,

    pagination = false,
    pageSizeOptions = [10, 25, 50, 100],
    defaultLimit = 25,
    offset: offsetProp,
    limit: limitProp,
    total: totalProp,
    onPageChange,
    resetKey,
}) {
    const serverMode = pagination && typeof onPageChange === "function";

    const [innerOffset, setInnerOffset] = useState(0);
    const [innerLimit, setInnerLimit] = useState(defaultLimit);
    const [selected, setSelected] = useState(() => new Set());

    const offset = serverMode ? offsetProp ?? 0 : innerOffset;
    const limit = serverMode ? limitProp ?? defaultLimit : innerLimit;
    const total = serverMode ? totalProp ?? rows.length : rows.length;

    const visibleCols = useMemo(() => columns.filter((c) => !c.hidden), [columns]);

    // go back to page 1 when the caller says the data set changed
    useEffect(() => {
        if (serverMode) onPageChange({ offset: 0, limit });
        else setInnerOffset(0);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [resetKey]);

    // if rows shrink (auto refresh, filter) and the page is now past the end, pull back
    useEffect(() => {
        if (!serverMode && offset > 0 && offset >= total) {
            setInnerOffset(Math.max(0, Math.floor((total - 1) / limit) * limit));
        }
    }, [serverMode, offset, total, limit]);

    const pageRows = useMemo(() => {
        if (!pagination || serverMode) return rows;
        return rows.slice(offset, offset + limit);
    }, [rows, pagination, serverMode, offset, limit]);

    const getKey = (row, i) => (typeof rowKey === "function" ? rowKey(row) : row[rowKey] ?? i);

    function changeOffset(next) {
        if (serverMode) onPageChange({ offset: next, limit });
        else setInnerOffset(next);
    }

    function changeLimit(next) {
        if (serverMode) onPageChange({ offset: 0, limit: next });
        else {
            setInnerLimit(next);
            setInnerOffset(0);
        }
    }

    function updateSelection(next) {
        setSelected(next);
        onSelectionChange?.(Array.from(next));
    }

    const allOnPageSelected =
        pageRows.length > 0 && pageRows.every((r, i) => selected.has(getKey(r, i)));

    function toggleAll() {
        const next = new Set(selected);
        pageRows.forEach((r, i) => {
            const k = getKey(r, i);
            if (allOnPageSelected) next.delete(k);
            else next.add(k);
        });
        updateSelection(next);
    }

    function toggleOne(k) {
        const next = new Set(selected);
        next.has(k) ? next.delete(k) : next.add(k);
        updateSelection(next);
    }

    const colSpan = visibleCols.length + (selectable ? 1 : 0);

    return (
        <div className="ref-table-container">
            <table className="ref-data-table">
                <thead>
                    <tr>
                        {selectable && (
                            <th style={{ width: 38 }}>
                                <input type="checkbox" aria-label="Select all" checked={allOnPageSelected} onChange={toggleAll} />
                            </th>
                        )}
                        {visibleCols.map((c) => (
                            <th key={c.key} style={{ width: c.width, textAlign: c.align }}>
                                {c.header}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {pageRows.length === 0 ? (
                        <tr>
                            <td colSpan={colSpan} style={{ textAlign: "center", padding: "2.5rem", color: "#64748b" }}>
                                {loading ? loadingText : emptyText}
                            </td>
                        </tr>
                    ) : (
                        pageRows.map((row, i) => {
                            const k = getKey(row, i);
                            return (
                                <tr key={k}>
                                    {selectable && (
                                        <td>
                                            <input type="checkbox" aria-label={`Select row ${k}`} checked={selected.has(k)} onChange={() => toggleOne(k)} />
                                        </td>
                                    )}
                                    {visibleCols.map((c) => (
                                        <td key={c.key} style={{ textAlign: c.align }}>
                                            {c.render ? c.render(row, i) : c.accessor ? c.accessor(row) : row[c.key]}
                                        </td>
                                    ))}
                                </tr>
                            );
                        })
                    )}
                </tbody>
            </table>

            {pagination && total > 0 && (
                <Pagination
                    offset={offset}
                    limit={limit}
                    total={total}
                    pageSizeOptions={pageSizeOptions}
                    onOffsetChange={changeOffset}
                    onLimitChange={changeLimit}
                />
            )}
        </div>
    );
}