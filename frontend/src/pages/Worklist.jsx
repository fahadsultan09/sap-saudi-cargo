import React, { useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import DataTable from "../components/Datatable";
import SearchInput from "../components/ui/SearchInput";
import FilterCard from "../components/ui/FilterCard";
import TableToolbar from "../components/ui/TableToolbar";
import ToggleGroup from "../components/ui/ToggleGroup";
import useList from "../hooks/useList";
import useDebounce from "../hooks/useDebounce";
import { STATUS_OPTIONS } from "../data/options";
import { ACTIONABLE_STATUSES, CLEARED_STATUSES, formatStatus } from "../constants/statuses";
import { LIST_REFRESH_MS } from "../lib/constants";
import { APP_COPY } from "../locales/en";
import "../reference-portal.css";

function exportRowsToCsv(rows, filename) {
  const headers = ["Invoice", "Supplier", "Amount", "PO Number", "Company Code", "Source", "Status"];
  const escape = (v) => {
    const s = String(v ?? "");
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const lines = [
    headers.join(","),
    ...rows.map((r) =>
      [r.invoiceNo, r.vendor, r.amount, r.po, r.station, r.source, formatStatus(r.status)]
        .map(escape)
        .join(",")
    ),
  ];
  const blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8;" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  URL.revokeObjectURL(url);
}

export default function Worklist({ config, session, showToast }) {
  const [searchParams] = useSearchParams();
  const initialFilter = searchParams.get("filter");
  const initialStatus =
    config.defaultStatusFilter ||
    (initialFilter === "cleared" ? "closed" : "open");
  const myUserId = session?.userId || "";

  const [searchText, setSearchText] = useState("");
  const [statusFilter, setStatusFilter] = useState(initialStatus);
  const [cardFilter, setCardFilter] = useState(
    initialFilter === "review"
      ? "review"
      : initialFilter === "assigned_to_me"
        ? "assigned_to_me"
        : null
  );
  const [page, setPage] = useState({ offset: 0, limit: config.pageSize });

  const q = useDebounce(searchText.trim(), 300);

  const listParams = useMemo(() => {
    const p = {
      ...config.params,
      ...(q ? { q } : {}),
      limit: page.limit,
      offset: page.offset,
    };
    if (cardFilter === "processor_review") {
      p.status = "NEEDS_REVIEW,RETURNED,PROCESSING_ERROR";
    } else if (cardFilter === "ready_approval") {
      p.status = "READY_FOR_APPROVAL,PENDING_APPROVAL";
    } else if (cardFilter === "assigned_to_me" && myUserId) {
      p.status = "PENDING_APPROVAL";
      p.assigned_to = myUserId;
    } else if (!config.hideStatusToggle) {
      if (cardFilter === "review") {
        p.status = ACTIONABLE_STATUSES.join(",");
      } else if (initialFilter === "cleared" && statusFilter === "closed") {
        p.status = CLEARED_STATUSES.join(",");
      } else {
        p.state = statusFilter;
      }
    }
    return p;
  }, [config, statusFilter, cardFilter, initialFilter, q, page.limit, page.offset, myUserId]);

  const list = useList({
    endpoint: config.endpoint,
    params: listParams,
    refreshMs: LIST_REFRESH_MS,
  });

  // Lightweight aggregate stats for summary cards (no 200-row JSON blob fetch).
  const statsQuery = useList({
    endpoint: "/api/v1/cases/stats",
    params: config.statsParams !== undefined ? config.statsParams : config.params,
    refreshMs: LIST_REFRESH_MS,
    select: (d) => (d ? [d] : []),
  });
  const stats = statsQuery.raw;

  const rows = useMemo(() => list.items.map(config.toRow), [list.items, config]);
  const columns = useMemo(
    () => config.columns.map((c) => (config.hiddenColumns?.includes(c.key) ? { ...c, hidden: true } : c)),
    [config]
  );

  const byStatus = stats?.by_status || {};
  const totalCount = config.key === "review_queue" ? list.total : (stats?.total ?? list.total ?? 0);
  const reviewCount = stats?.needs_attention ?? 0;
  const processingCount = stats?.processing ?? 0;
  const clearedCount = stats?.cleared ?? 0;
  const processorQueueCount =
    (byStatus.NEEDS_REVIEW || 0) + (byStatus.RETURNED || 0) + (byStatus.PROCESSING_ERROR || 0);
  const readyApprovalCount =
    (byStatus.READY_FOR_APPROVAL || 0) + (byStatus.PENDING_APPROVAL || 0);
  const missingPoCount = stats?.blockers?.missing_po ?? 0;
  const missingFieldsCount = stats?.blockers?.missing_fields ?? 0;
  const avgConfidencePct =
    typeof stats?.avg_confidence === "number" ? `${Math.round(stats.avg_confidence * 100)}%` : "—";
  const supplierCount = stats?.distinct_suppliers ?? 0;

  function toggleCardFilter(key) {
    setCardFilter((prev) => (prev === key ? null : key));
    setPage((p) => ({ ...p, offset: 0 }));
  }

  const assignedToMeCount =
    cardFilter === "assigned_to_me" ? list.total : (byStatus.PENDING_APPROVAL || 0);

  const cards =
    config.key === "review_queue"
      ? [
          {
            id: "processor_review",
            icon: "🛠",
            title: "Processor Action",
            value: processorQueueCount,
            unit: processorQueueCount === 1 ? "case" : "cases",
            sub: "Needs field check or exception fix",
            arrow: cardFilter === "processor_review" ? "✕ Clear" : "Filter →",
            active: cardFilter === "processor_review",
            onClick: () => toggleCardFilter("processor_review"),
          },
          {
            id: "ready_approval",
            icon: "☑",
            title: "Ready for Approval",
            value: readyApprovalCount,
            unit: readyApprovalCount === 1 ? "case" : "cases",
            sub: "Verified & queued for sign-off",
            arrow: cardFilter === "ready_approval" ? "✕ Clear" : "Filter →",
            active: cardFilter === "ready_approval",
            onClick: () => toggleCardFilter("ready_approval"),
          },
          {
            id: "assigned_to_me",
            icon: "👤",
            title: "Assigned to Me",
            value: myUserId ? assignedToMeCount : 0,
            unit: assignedToMeCount === 1 ? "case" : "cases",
            sub: myUserId
              ? "First approval waiting on your queue"
              : "Sign in to see personal assignments",
            arrow: cardFilter === "assigned_to_me" ? "✕ Clear" : "Filter →",
            active: cardFilter === "assigned_to_me",
            onClick: myUserId ? () => toggleCardFilter("assigned_to_me") : undefined,
          },
          {
            id: "missing_fields",
            icon: "⚠",
            title: "Missing Fields",
            value: missingFieldsCount,
            unit: missingFieldsCount === 1 ? "case" : "cases",
            sub: `Avg confidence ${avgConfidencePct} · ${missingPoCount} missing PO`,
          },
        ]
      : [
          {
            id: "review",
            icon: "⚠",
            title: "Need Review",
            value: reviewCount,
            unit: reviewCount === 1 ? "case" : "cases",
            sub: "Requires review or approval",
            arrow: cardFilter === "review" ? "✕ Clear" : "Filter →",
            active: cardFilter === "review",
            onClick: () => toggleCardFilter("review"),
          },
          {
            id: "ready_approval",
            icon: "☑",
            title: "Ready for Approval",
            value: readyApprovalCount,
            unit: readyApprovalCount === 1 ? "case" : "cases",
            sub: `${processingCount} currently running agents`,
            arrow: cardFilter === "ready_approval" ? "✕ Clear" : "Filter →",
            active: cardFilter === "ready_approval",
            onClick: () => toggleCardFilter("ready_approval"),
          },
          {
            id: "cleared",
            icon: "✓",
            title: "Cleared & Posted",
            value: clearedCount,
            unit: clearedCount === 1 ? "case" : "cases",
            sub: "Approved or posted to ERP",
            arrow: statusFilter === "closed" && !cardFilter ? "Active" : "View →",
            active: statusFilter === "closed" && !cardFilter,
            onClick: () => {
              setCardFilter(null);
              setStatusFilter("closed");
              setPage((p) => ({ ...p, offset: 0 }));
            },
          },
          {
            id: "confidence",
            icon: "◎",
            title: "Avg. AI Confidence",
            value: avgConfidencePct,
            unit: avgConfidencePct === "—" ? "" : "score",
            sub: supplierCount > 0 ? `${supplierCount} suppliers · ${missingPoCount} missing PO` : `${missingPoCount} missing PO blocker`,
          },
        ];

  function changeSearch(value) {
    setSearchText(value);
    setPage((p) => ({ ...p, offset: 0 }));
  }

  function changeStatus(value) {
    setCardFilter(null);
    setStatusFilter(value);
    setPage((p) => ({ ...p, offset: 0 }));
  }

  function handleExport() {
    if (!rows.length) {
      showToast?.(APP_COPY.worklist.exportEmptyToast);
      return;
    }
    exportRowsToCsv(rows, `${config.key || "worklist"}-${new Date().toISOString().slice(0, 10)}.csv`);
    showToast?.(APP_COPY.worklist.exportDoneToast);
  }

  const noun = config.itemLabel.toLowerCase();
  const error = list.error || statsQuery.error;

  return (
    <div className="ref-worklist-view">
      <section className="ref-worklist-hero">
        <div className="ref-worklist-top">
          <div className="ref-worklist-title-row">
            <h1 className="ref-worklist-title">{config.title}</h1>
            <span className="ref-worklist-badge">
              <span>{config.itemLabel} {totalCount}</span>
            </span>
          </div>

          <div className="ref-worklist-actions">
            <button type="button" className="ref-btn-export" onClick={handleExport}>
              {APP_COPY.worklist.exportCsv}
            </button>
          </div>
        </div>

        {config.subtitle && (
          <p className="ref-worklist-sub">{config.subtitle}</p>
        )}

        <div className="ref-filter-cards">
          {cards.map((c) => (
            <FilterCard key={c.id} {...c} />
          ))}
        </div>
      </section>

      <TableToolbar
        left={
          <SearchInput value={searchText} onChange={changeSearch} placeholder={config.searchPlaceholder} />
        }
        right={
          !config.hideStatusToggle ? (
            <ToggleGroup outlined options={STATUS_OPTIONS} value={statusFilter} onChange={changeStatus} />
          ) : null
        }
      />

      {error && <p className="ref-error-inline">{error}</p>}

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
