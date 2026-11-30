import React, { useMemo, useState } from "react";
import DataTable from "../components/Datatable";
import SearchInput from "../components/ui/SearchInput";
import ToggleGroup from "../components/ui/ToggleGroup";
import FilterCard from "../components/ui/FilterCard";
import DropdownButton from "../components/ui/DropdownButton";
import TableToolbar from "../components/ui/TableToolbar";
import useList from "../hooks/useList";
import { makeSearchMatcher, matchesStatus } from "../lib/listFilters";
import { buildSummaryCards } from "../lib/summary";
import { SCOPE_OPTIONS, STATUS_OPTIONS, VIEW_OPTIONS } from "../data/options";
import { LIST_REFRESH_MS } from "../lib/constants";
import "../reference-portal.css";

// One screen for every list. All text, columns, endpoint and rules come from `config`.
export default function Worklist({ config, userId, showToast }) {
    const [searchQuery, setSearchQuery] = useState("");
    const [scope, setScope] = useState("Team");
    const [statusFilter, setStatusFilter] = useState("open");
    const [viewMode, setViewMode] = useState("table");

    const { items, loading, error } = useList({
        endpoint: config.endpoint,
        params: config.params,
        select: config.select,
        userId,
        refreshMs: LIST_REFRESH_MS,
    });

    // all rows of this list type, before search and status filters
    const allRows = useMemo(
        () => items.filter(config.match || (() => true)).map(config.toRow),
        [items, config]
    );

    const matchSearch = useMemo(() => makeSearchMatcher(config.searchFields), [config]);

    const rows = useMemo(
        () => allRows.filter((r) => matchSearch(r, searchQuery) && matchesStatus(r, statusFilter, config.closedStatuses)),
        [allRows, matchSearch, searchQuery, statusFilter, config]
    );

    const columns = useMemo(
        () => config.columns.map((c) => (config.hiddenColumns?.includes(c.key) ? { ...c, hidden: true } : c)),
        [config]
    );

    const cards = buildSummaryCards(config.summaryCards, allRows, { itemLabel: config.itemLabel, total: allRows.length });
    const cardActions = { showOpen: () => setStatusFilter("open") };
    const noun = config.itemLabel.toLowerCase();

    return (
        <div className="ref-worklist-view">
            <section className="ref-worklist-hero">
                <div className="ref-worklist-top">
                    <div className="ref-worklist-title-row">
                        <h1 className="ref-worklist-title">{config.title}</h1>
                        <span className="ref-worklist-badge">
                            <span>{config.itemLabel} {allRows.length}</span>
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
                        <SearchInput value={searchQuery} onChange={setSearchQuery} placeholder={config.searchPlaceholder} />
                        <DropdownButton label="All time" />
                    </>
                }
                right={
                    <>
                        <ToggleGroup outlined options={STATUS_OPTIONS} value={statusFilter} onChange={setStatusFilter} />
                        <ToggleGroup outlined options={VIEW_OPTIONS} value={viewMode} onChange={setViewMode} />
                    </>
                }
            />

            {error && <p style={{ color: "#b91c1c", padding: "0.5rem 1rem" }}>{error}</p>}

            <DataTable
                columns={columns}
                rows={rows}
                rowKey="id"
                loading={loading}
                loadingText={`Loading ${noun}...`}
                emptyText={`No ${noun} found for this filter.`}
                selectable
                pagination
                defaultLimit={config.pageSize}
                resetKey={`${config.key}|${searchQuery}|${statusFilter}`}
            />
        </div>
    );
}