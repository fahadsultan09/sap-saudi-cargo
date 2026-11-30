import React, { useMemo, useState } from "react";
import DataTable from "../components/DataTable";
import SearchInput from "../components/ui/SearchInput";
import ToggleGroup from "../components/ui/ToggleGroup";
import FilterCard from "../components/ui/FilterCard";
import DropdownButton from "../components/ui/DropdownButton";
import TableToolbar from "../components/ui/TableToolbar";
import useList from "../hooks/useList";
import useDebounce from "../hooks/useDebounce";
import { buildSummaryCards } from "../lib/summary";
import { SCOPE_OPTIONS, STATUS_OPTIONS, VIEW_OPTIONS } from "../data/options";
import { LIST_REFRESH_MS } from "../lib/constants";
import "../reference-portal.css";

// One screen for every list. Text, columns, endpoint and fixed filters come from `config`.
// Search, Open/Closed and paging are sent to the API as query params, so the server does the filtering.
export default function Worklist({ config, userId, showToast }) {
    const [searchText, setSearchText] = useState("");
    const [scope, setScope] = useState("Team");
    const [statusFilter, setStatusFilter] = useState("open");
    const [viewMode, setViewMode] = useState("table");
    const [page, setPage] = useState({ offset: 0, limit: config.pageSize });

    const q = useDebounce(searchText.trim(), 300);

    // Query string for the table: fixed filters + status group + search + paging.
    const listParams = useMemo(
        () => ({
            ...config.params,
            state: statusFilter, // "open" or "closed"; the server knows which statuses each one means
            ...(q ? { q } : {}),
            limit: page.limit,
            offset: page.offset,
        }),
        [config, statusFilter, q, page.limit, page.offset]
    );

    const list = useList({
        endpoint: config.endpoint,
        params: listParams,
        select: config.select,
        userId,
        refreshMs: LIST_REFRESH_MS,
    });

    // Second request for the summary cards and the header count. It ignores search, status and paging.
    // Cards cover the newest `overviewLimit` items only. A dedicated count endpoint would be exact.
    const overview = useList({
        endpoint: config.endpoint,
        params: { ...config.params, limit: config.overviewLimit ?? 200 },
        select: config.select,
        userId,
        refreshMs: LIST_REFRESH_MS,
    });

    const rows = useMemo(() => list.items.map(config.toRow), [list.items, config]);
    const overviewRows = useMemo(() => overview.items.map(config.toRow), [overview.items, config]);

    const columns = useMemo(
        () => config.columns.map((c) => (config.hiddenColumns?.includes(c.key) ? { ...c, hidden: true } : c)),
        [config]
    );

    const cards = buildSummaryCards(config.summaryCards, overviewRows, {
        itemLabel: config.itemLabel,
        total: overview.total,
    });

    // Any change to search or status goes back to the first page in the same update,
    // so the API is not called once with the old offset.
    function changeSearch(value) {
        setSearchText(value);
        setPage((p) => ({ ...p, offset: 0 }));
    }
    function changeStatus(value) {
        setStatusFilter(value);
        setPage((p) => ({ ...p, offset: 0 }));
    }

    const cardActions = { showOpen: () => changeStatus("open") };
    const noun = config.itemLabel.toLowerCase();
    const error = list.error || overview.error;

    return (
        <div className="ref-worklist-view">
            <section className="ref-worklist-hero">
                <div className="ref-worklist-top">
                    <div className="ref-worklist-title-row">
                        <h1 className="ref-worklist-title">{config.title}</h1>
                        <span className="ref-worklist-badge">
                            <span>{config.itemLabel} {overview.total}</span>
                        </span>
                    </div>

                    <div className="ref-worklist-actions">
                        <ToggleGroup options={SCOPE_OPTIONS} value={scope} onChange={setScope} />
                        <button type="button" className="ref-btn-export" onClick={() => showToast?.(config.exportMessage)}>
                            Export to Excel
                        </button>
                    </div>
                </div>

                <div className="ref-filter-cards">
                    {cards.map((c) => (
                        <FilterCard key={c.id} {...c} onClick={c.action ? cardActions[c.action] : undefined} />
                    ))}
                </div>
            </section>

            <TableToolbar
                left={
                    <>
                        <SearchInput value={searchText} onChange={changeSearch} placeholder={config.searchPlaceholder} />
                        <DropdownButton label="All time" />
                    </>
                }
                right={
                    <>
                        <ToggleGroup outlined options={STATUS_OPTIONS} value={statusFilter} onChange={changeStatus} />
                        <ToggleGroup outlined options={VIEW_OPTIONS} value={viewMode} onChange={setViewMode} />
                    </>
                }
            />

            {error && <p style={{ color: "#b91c1c", padding: "0.5rem 1rem" }}>{error}</p>}

            <DataTable
                columns={columns}
                rows={rows}
                rowKey="id"
                loading={list.loading}
                loadingText={`Loading ${noun}...`}
                emptyText={`No ${noun} found for this filter.`}
                selectable
                pagination
                offset={page.offset}
                limit={page.limit}
                total={list.total}
                onPageChange={setPage}
            />
        </div>
    );
}