import React, { useMemo, useState } from "react";

// Header fields and line items read by the Scanner, shown as two expandable rows.
// Reads whatever the case holds: row.fields (flat values or { value, confidence }),
// line items from row.fields.line_items, and optional per-field confidence from row.validation.

const CONF_HIGH = 0.85;
const CONF_MEDIUM = 0.6;

const HIDDEN_HEADER_KEYS = new Set([
  "line_items",
  "lines",
  "items",
  "raw_text",
  "ocr_text",
  "pages",
  "tables",
]);
const ROW_LEVEL_KEYS = [
  "invoice_number",
  "invoice_date",
  "supplier_name",
  "supplier_id",
  "company_code",
  "currency",
  "total_amount",
  "po_number",
];
// Columns left out of the line items table: row numbering, and the coding columns the Scanner does not fill.
const LINE_SKIP_KEYS = new Set([
  "confidence",
  "id",
  "index",
  "line_number",
  "line_no",
  "line",
  "item_number",
  "gl_account",
  "cost_center",
  "tax_code",
]);
const LINE_PREFERRED = [
  "description",
  "quantity",
  "unit_of_measure",
  "uom",
  "unit_price",
  "tax_rate",
  "tax_amount",
];
const LINE_TOTAL_KEYS = ["total_amount", "net_total", "line_total", "net_amount", "amount", "total"];
const HEADER_NET_KEYS = ["net_amount", "net_taxable_amount", "taxable_amount", "net_total", "subtotal"];
const LABELS = { uom: "Unit of measure", unit_of_measure: "Unit of measure", po_number: "PO number" };

function humanize(key) {
  if (LABELS[key]) return LABELS[key];
  const text = String(key).replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

function toNum(v) {
  if (v === null || v === undefined || v === "") return null;
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  const n = Number(String(v).replace(/,/g, "").trim());
  return Number.isFinite(n) ? n : null;
}

function fmtMoney(v) {
  const n = toNum(v);
  if (n === null) return String(v ?? "—");
  return n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function isMoneyKey(key) {
  return /(amount|total)$/.test(key) && !/rate/.test(key);
}

function display(value, key) {
  if (value === null || value === undefined || String(value).trim() === "") return "—";
  if (isMoneyKey(key) && toNum(value) !== null) return fmtMoney(value);
  // A confidence score is shown to two decimals (0.91), not as the full number.
  if (key === "confidence" && toNum(value) !== null) return toNum(value).toFixed(2);
  return String(value);
}

function unwrap(v) {
  if (v && typeof v === "object" && !Array.isArray(v) && "value" in v) {
    return { value: v.value, confidence: v.confidence ?? null, note: v.note ?? null };
  }
  return { value: v, confidence: null, note: null };
}

function confidenceLevel(c) {
  if (c === null || c === undefined || c === "") return null;
  if (typeof c === "string") {
    const s = c.trim().toLowerCase();
    if (s === "high" || s === "medium" || s === "low") return s;
  }
  const n = toNum(c);
  if (n === null) return null;
  const x = n > 1 ? n / 100 : n;
  if (x >= CONF_HIGH) return "high";
  if (x >= CONF_MEDIUM) return "medium";
  return "low";
}

function isBlank(v) {
  return v === null || v === undefined || String(v).trim() === "";
}

const BADGE_COLORS = {
  high: { background: "#dcfce7", color: "#166534" },
  medium: { background: "#fef3c7", color: "#8a5300" },
  low: { background: "#fee2e2", color: "#b91c1c" },
};

function ConfBadge({ level }) {
  if (!level) return null;
  return (
    <span
      style={{
        ...BADGE_COLORS[level],
        fontSize: "var(--type-micro)",
        fontWeight: 700,
        padding: "2px 8px",
        borderRadius: "6px",
        textTransform: "capitalize",
      }}
    >
      {level}
    </span>
  );
}

function FlagBadge({ text }) {
  if (!text) return null;
  return (
    <span
      style={{
        background: "#e0e7ff",
        color: "#1e3a8a",
        fontSize: "var(--type-micro)",
        fontWeight: 700,
        padding: "2px 8px",
        borderRadius: "6px",
      }}
    >
      {text}
    </span>
  );
}

const DOT_COLORS = {
  SUCCESS: "var(--ref-green, #15803d)",
  FAILED: "#b91c1c",
  WAITING: "#b45309",
  WARNING: "#b45309",
  SKIPPED: "#94a3b8",
};
const DOT_MARKS = { FAILED: "✕", WAITING: "!", WARNING: "!", SKIPPED: "–" };

function CheckDot({ status = "SUCCESS" }) {
  return (
    <span
      title={humanize(status.toLowerCase())}
      style={{
        width: "18px",
        height: "18px",
        borderRadius: "50%",
        color: "#fff",
        fontSize: "11px",
        fontWeight: 800,
        background: DOT_COLORS[status] || DOT_COLORS.SKIPPED,
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        flexShrink: 0,
      }}
    >
      {DOT_MARKS[status] || (
        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="3.5" strokeLinecap="round" strokeLinejoin="round">
          <polyline points="20 6 9 17 4 12"></polyline>
        </svg>
      )}
    </span>
  );
}

function SummaryRow({ label, text, buttonText, open, onToggle, icon, status }) {
  return (
    <div style={{ display: "flex", alignItems: "center", gap: "12px", padding: "6px 0" }}>
      <CheckDot status={status} />
      <span
        style={{
          minWidth: "96px",
          fontSize: "var(--type-micro)",
          fontWeight: 800,
          letterSpacing: "0.04em",
          color: "var(--ref-navy, #0f172a)",
        }}
      >
        {label}
      </span>
      <span style={{ flex: 1, fontSize: "var(--type-body)", color: "var(--ref-navy, #0f172a)" }}>{text}</span>
      <button
        type="button"
        onClick={onToggle}
        aria-expanded={open}
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: "6px",
          padding: "4px 12px",
          fontSize: "var(--type-caption)",
          fontWeight: 700,
          color: "var(--ref-navy, #0f172a)",
          background: "#eef4ff",
          border: "1px solid #c7d7f5",
          borderRadius: "9999px",
          cursor: "pointer",
        }}
      >
        {icon}
        {buttonText}
        <span style={{ fontSize: "var(--type-micro)" }}>{open ? "⌄" : "›"}</span>
      </button>
    </div>
  );
}

function PanelShell({ title, onClose, children, footer }) {
  return (
    <div
      style={{
        margin: "6px 0 12px",
        border: "1px solid var(--ref-line, #e2e8f0)",
        borderLeft: "3px solid var(--ref-navy, #0f172a)",
        borderRadius: "10px",
        background: "#ffffff",
        overflow: "hidden",
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: "10px",
          padding: "10px 14px",
          borderBottom: "1px solid var(--ref-line, #e2e8f0)",
        }}
      >
        <span
          style={{
            width: "26px",
            height: "26px",
            borderRadius: "50%",
            border: "1.5px solid var(--ref-navy, #0f172a)",
            display: "inline-flex",
            alignItems: "center",
            justifyContent: "center",
            fontSize: "var(--type-caption)",
            fontWeight: 800,
            color: "var(--ref-navy, #0f172a)",
          }}
        >
          S
        </span>
        <div style={{ flex: 1 }}>
          <div style={{ fontSize: "var(--type-body)", fontWeight: 700, color: "var(--ref-navy, #0f172a)" }}>{title}</div>
          <div style={{ fontSize: "var(--type-caption)", color: "var(--ref-text-muted, #64748b)" }}>Scanner · Extraction</div>
        </div>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close"
          style={{
            width: "26px",
            height: "26px",
            border: "1px solid var(--ref-line, #e2e8f0)",
            borderRadius: "6px",
            background: "#fff",
            cursor: "pointer",
            color: "var(--ref-text-muted, #64748b)",
          }}
        >
          ✕
        </button>
      </div>
      <div style={{ padding: "12px 14px" }}>{children}</div>
      {footer}
    </div>
  );
}

// The SCANNER checks shown as their own rows, in this order.
const CHECK_ROWS = [
  ["NET_AMOUNT", "NET AMOUNT", "See line total"],
  ["GROSS_AMOUNT", "TOTAL", "See gross total"],
  ["VENDOR_VALIDATION", "VENDOR", "See vendor"],
  ["DUPLICATE_CHECK", "DUPLICATE", "See duplicate"],
  ["BANK_VALIDATION", "BANK", "See bank"],
  ["ZATCA", "ZATCA", "See details"],
];

const yesNo = (v) => (v === true ? "Yes" : v === false ? "No" : "Not checked");
const matchText = (v) => (v === true ? "Match" : v === false ? "Differs" : "Not compared");
const orDash = (v) => (isBlank(v) ? "—" : String(v));
const money = (v) => (isBlank(v) ? "—" : fmtMoney(v));

// [label, value, bold] rows for one check's panel.
function checkRows(code, d) {
  const cur = d.currency ? ` · ${d.currency}` : "";
  switch (code) {
    case "NET_AMOUNT":
      return [
        ...(d.lines || []).map((l) => [`Line ${l.line} — ${l.description}`, money(l.amount)]),
        [`Lines total${cur}`, money(d.lines_total), true],
        ["Net amount on the invoice", money(d.net_amount), true],
      ];
    case "GROSS_AMOUNT":
      return [
        ["Net amount on the invoice", money(d.net_amount)],
        ["VAT on the invoice", money(d.tax_amount)],
        [`Net plus VAT${cur}`, money(d.net_plus_tax), true],
        ["Gross amount on the invoice", money(d.gross_amount), true],
      ];
    case "VENDOR_VALIDATION":
      return [
        ["Fetched from SAP", yesNo(d.fetched_from_sap)],
        ["Vendor found in SAP", yesNo(d.vendor_found), true],
        ["SAP vendor number", orDash(d.vendor_id)],
        ["Country", orDash(d.country)],
        ["Blocked for posting", yesNo(d.blocked_for_posting)],
        ...(d.comparisons || []).map((c) => [
          c.label,
          `Invoice: ${c.invoice || "not printed"} · SAP: ${c.sap || "empty"} · ${matchText(c.match)}`,
        ]),
      ];
    case "DUPLICATE_CHECK":
      return [
        ["Fetched from SAP", yesNo(d.fetched_from_sap)],
        ["Invoice number", orDash(d.invoice_number)],
        ["Supplier", orDash(d.supplier_id)],
        ["Already booked in SAP", yesNo(d.already_in_sap), true],
        ...(d.sap_documents || []).map((doc) => ["SAP document", `${doc.supplier_invoice} / ${doc.fiscal_year}`]),
      ];
    case "BANK_VALIDATION":
      return [
        ["Fetched from SAP", yesNo(d.fetched_from_sap)],
        ["IBAN on the invoice", orDash(d.invoice_iban)],
        ...(d.sap_accounts || []).map((a) => ["Account in SAP", orDash(a.iban || a.account)]),
        ["IBAN matches SAP", yesNo(d.matches), true],
      ];
    case "ZATCA":
      return [
        ["Supplier country (SAP)", orDash(d.supplier_country)],
        ["ZATCA applies", yesNo(d.applicable), true],
      ];
    default:
      return [];
  }
}

const BANNER = {
  SUCCESS: { background: "#e8f5ec", color: "#166534" },
  FAILED: { background: "#fee2e2", color: "#b91c1c" },
  WAITING: { background: "#fef3c7", color: "#8a5300" },
  WARNING: { background: "#fef3c7", color: "#8a5300" },
  SKIPPED: { background: "#f1f5f9", color: "#475569" },
};

function CheckSection({ step, label, buttonText }) {
  const [open, setOpen] = useState(false);
  const rows = checkRows(step.code, step.detail || {});
  // A passed step marked for review is a warning: shown in amber, but it does not block.
  const status = step.status === "SUCCESS" && step.needs_review ? "WARNING" : step.status;
  return (
    <>
      <SummaryRow
        label={label}
        status={status}
        text={step.reason}
        buttonText={buttonText}
        open={open}
        onToggle={() => setOpen((v) => !v)}
      />
      {open && (
        <PanelShell title={step.label || label} onClose={() => setOpen(false)}>
          <div style={{ border: "1px solid var(--ref-line, #e2e8f0)", borderRadius: "8px", background: "#f8fbff" }}>
            {rows.map(([name, value, bold], i) => (
              <div
                key={`${name}-${i}`}
                style={{
                  display: "flex",
                  justifyContent: "space-between",
                  gap: "16px",
                  padding: "8px 14px",
                  borderTop: i === 0 ? "none" : "1px solid var(--ref-line, #e2e8f0)",
                  fontSize: "var(--type-body)",
                  fontWeight: bold ? 800 : 500,
                  color: "var(--ref-navy, #0f172a)",
                }}
              >
                <span>{name}</span>
                <span style={{ textAlign: "right", wordBreak: "break-word" }}>{value}</span>
              </div>
            ))}
          </div>
          <div
            style={{
              ...(BANNER[status] || BANNER.SKIPPED),
              marginTop: "10px",
              padding: "8px 12px",
              borderRadius: "8px",
              fontSize: "var(--type-caption)",
              fontWeight: 600,
            }}
          >
            {step.reason}
          </div>
        </PanelShell>
      )}
    </>
  );
}

export default function ExtractionPanels({ row, steps, onViewDocument }) {
  const [showFields, setShowFields] = useState(false);
  const [showLines, setShowLines] = useState(false);

  const stepByCode = Object.fromEntries((steps || []).map((s) => [s.code, s]));
  const headerStep = stepByCode.HEADER_FIELDS;

  const headerFields = useMemo(() => {
    const src = row?.fields && typeof row.fields === "object" ? { ...row.fields } : {};
    const sapFields = headerStep?.detail?.fields || {};
    // Values SAP supplied (e.g. the company code from the PO) that the case itself does not hold.
    Object.entries(sapFields).forEach(([k, f]) => {
      if (isBlank(src[k]) && !isBlank(f.value)) src[k] = f.value;
    });
    ROW_LEVEL_KEYS.forEach((k) => {
      if ((src[k] === undefined || src[k] === null || src[k] === "") && !isBlank(row?.[k])) {
        src[k] = row[k];
      }
    });
    const validation = row?.validation || {};
    const confMap = {
      ...(typeof validation.confidence === "object" && validation.confidence ? validation.confidence : {}),
      ...(validation.field_confidence || {}),
      ...(validation.field_confidences || {}),
    };
    const flagMap = validation.field_flags || {};

    const out = [];
    Object.entries(src).forEach(([key, raw]) => {
      if (HIDDEN_HEADER_KEYS.has(key) || Array.isArray(raw)) return;
      const u = unwrap(raw);
      if (u.value && typeof u.value === "object") return;
      // SAP flags belong to the value that was checked; a corrected value has none.
      const checked = sapFields[key];
      const sap = checked && String(checked.value) === String(u.value ?? "") ? checked : null;
      out.push({
        key,
        sap,
        label: humanize(key),
        value: u.value,
        level: confidenceLevel(u.confidence ?? confMap[key]),
        flag: u.note || flagMap[key] || null,
      });
    });
    return out;
  }, [row, headerStep]);

  const lineData = useMemo(() => {
    const f = row?.fields || {};
    const candidate = f.line_items || f.lines || f.items || row?.line_items || row?.validation?.line_items;
    const items = Array.isArray(candidate) ? candidate.filter((it) => it && typeof it === "object") : [];

    const keys = [];
    items.forEach((it) =>
      Object.keys(it).forEach((k) => {
        if (!LINE_SKIP_KEYS.has(k) && !keys.includes(k)) keys.push(k);
      }),
    );
    const rows = items.map((it) => {
      const cells = {};
      keys.forEach((k) => {
        cells[k] = unwrap(it[k]);
        if (cells[k].confidence == null && it.confidence != null) {
          cells[k].confidence = it.confidence;
        }
      });
      return cells;
    });

    const usableKeys = keys.filter((k) => rows.some((r) => r[k].value === null || typeof r[k].value !== "object"));
    const totalKey = LINE_TOTAL_KEYS.find((k) => usableKeys.includes(k) && rows.some((r) => toNum(r[k].value) !== null));
    const ordered = [
      ...LINE_PREFERRED.filter((k) => usableKeys.includes(k)),
      ...usableKeys.filter((k) => !LINE_PREFERRED.includes(k) && k !== totalKey),
      ...(totalKey ? [totalKey] : []),
    ];

    let totalCents = null;
    if (totalKey) {
      totalCents = rows.reduce((sum, r) => {
        const n = toNum(r[totalKey].value);
        return n === null ? sum : sum + Math.round(n * 100);
      }, 0);
    }
    return { rows, columns: ordered, totalKey, totalCents };
  }, [row]);

  if (headerFields.length === 0 && lineData.rows.length === 0) return null;

  const filled = headerFields.filter((f) => !isBlank(f.value));
  // Only claim "all high confidence" when every value read has a known, high confidence.
  const allHigh = filled.length > 0 && filled.every((f) => f.level === "high");
  const lowCount = filled.filter((f) => f.level && f.level !== "high").length;

  const lineCells = lineData.rows.flatMap((r) =>
    lineData.columns.filter((k) => !isBlank(r[k].value)).map((k) => confidenceLevel(r[k].confidence)),
  );
  const lineLevels = lineCells.filter(Boolean);
  const linesAllHigh = lineCells.length > 0 && lineCells.every((l) => l === "high");

  const currency = row?.currency || "";
  const headerNetField = HEADER_NET_KEYS.map((k) => headerFields.find((f) => f.key === k)).find(
    (f) => f && toNum(f.value) !== null,
  );
  const headerNet = headerNetField ? toNum(headerNetField.value) : toNum(row?.total_amount);
  const linesMatch =
    lineData.totalCents !== null && headerNet !== null && Math.round(headerNet * 100) === lineData.totalCents;

  return (
    <div style={{ margin: "0.25rem 0 0.5rem" }}>
      {headerFields.length > 0 && (
        <>
          <SummaryRow
            label="HEADER FIELDS"
            status={headerStep?.status}
            text={`Read header fields, ${filled.length} field${filled.length === 1 ? "" : "s"} read${allHigh ? ", all high confidence" : lowCount > 0 ? `, ${lowCount} need a look` : ""
              }`}
            buttonText="See fields"
            open={showFields}
            onToggle={() => setShowFields((v) => !v)}
            icon={
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                <rect x="3" y="3" width="18" height="18" rx="2"></rect>
                <line x1="3" y1="9" x2="21" y2="9"></line>
                <line x1="9" y1="9" x2="9" y2="21"></line>
              </svg>
            }
          />
          {showFields && (
            <PanelShell title="Header fields" onClose={() => setShowFields(false)}>
              <div
                style={{
                  background: "#f8fbff",
                  border: "1px solid var(--ref-line, #e2e8f0)",
                  borderRadius: "8px",
                  overflow: "hidden",
                }}
              >
                {headerFields.map((f, i) => (
                  <div
                    key={f.key}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: "12px",
                      padding: "8px 14px",
                      borderTop: i === 0 ? "none" : "1px solid var(--ref-line, #e2e8f0)",
                    }}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: "var(--type-micro)", color: "var(--ref-text-muted, #64748b)" }}>{f.label}</div>
                      <div
                        style={{
                          fontSize: "var(--type-body)",
                          fontWeight: 700,
                          color: "var(--ref-navy, #0f172a)",
                          wordBreak: "break-word",
                        }}
                      >
                        {display(f.value, f.key)}
                      </div>
                    </div>
                    <div style={{ display: "flex", gap: "6px", flexShrink: 0 }}>
                      <FlagBadge text={f.flag} />
                      {f.sap?.source === "SAP" && <FlagBadge text="From SAP" />}
                      {f.sap?.sap_checked && (
                        <span
                          title={f.sap.note}
                          style={{
                            ...BADGE_COLORS[f.sap.sap_ok ? "high" : "low"],
                            fontSize: "var(--type-micro)",
                            fontWeight: 700,
                            padding: "2px 8px",
                            borderRadius: "6px",
                          }}
                        >
                          {f.sap.sap_ok ? "✓" : "✕"} {f.sap.note}
                        </span>
                      )}
                      <ConfBadge level={f.level} />
                    </div>
                  </div>
                ))}
              </div>
            </PanelShell>
          )}
        </>
      )}

      {lineData.rows.length > 0 && (
        <>
          <SummaryRow
            label="LINE ITEMS"
            text={`Read line items, ${lineData.rows.length} line item${lineData.rows.length === 1 ? "" : "s"} found${linesAllHigh ? ", each with high confidence" : ""
              }`}
            buttonText="See lines"
            open={showLines}
            onToggle={() => setShowLines((v) => !v)}
            icon={
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                <line x1="8" y1="6" x2="21" y2="6"></line>
                <line x1="8" y1="12" x2="21" y2="12"></line>
                <line x1="8" y1="18" x2="21" y2="18"></line>
                <line x1="3" y1="6" x2="3.01" y2="6"></line>
                <line x1="3" y1="12" x2="3.01" y2="12"></line>
                <line x1="3" y1="18" x2="3.01" y2="18"></line>
              </svg>
            }
          />
          {showLines && (
            <PanelShell
              title="Line items"
              onClose={() => setShowLines(false)}
              footer={
                <div
                  style={{
                    display: "flex",
                    justifyContent: "flex-end",
                    gap: "8px",
                    padding: "10px 14px",
                    borderTop: "1px solid var(--ref-line, #e2e8f0)",
                  }}
                >
                  <button type="button" className="ref-btn-edit" onClick={() => setShowLines(false)}>
                    Close
                  </button>
                  {onViewDocument && (
                    <button type="button" className="ref-btn-approve" onClick={onViewDocument}>
                      View on document
                    </button>
                  )}
                </div>
              }
            >
              {lineLevels.length > 0 && (
                <div style={{ fontSize: "var(--type-caption)", color: "var(--ref-text-muted, #64748b)", marginBottom: "8px" }}>
                  Values are High confidence unless marked
                </div>
              )}
              <div style={{ overflowX: "auto", border: "1px solid var(--ref-line, #e2e8f0)", borderRadius: "8px" }}>
                <table className="ref-data-table" style={{ width: "100%", minWidth: "560px" }}>
                  <thead>
                    <tr>
                      <th>#</th>
                      {lineData.columns.map((k) => (
                        <th key={k} style={isMoneyKey(k) || k === "quantity" || k === "unit_price" ? { textAlign: "right" } : undefined}>
                          {humanize(k)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {lineData.rows.map((r, i) => (
                      <tr key={i}>
                        <td>{i + 1}</td>
                        {lineData.columns.map((k) => {
                          const cell = r[k];
                          const level = confidenceLevel(cell.confidence);
                          const numeric = isMoneyKey(k) || k === "quantity" || k === "unit_price";
                          return (
                            <td
                              key={k}
                              style={{
                                textAlign: numeric ? "right" : "left",
                                fontWeight: k === lineData.totalKey ? 700 : undefined,
                              }}
                            >
                              {display(cell.value, k)}
                              {level && level !== "high" && (
                                <div style={{ marginTop: "2px" }}>
                                  <ConfBadge level={level} />
                                </div>
                              )}
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                    {lineData.totalKey && (
                      <tr>
                        <td colSpan={lineData.columns.length} style={{ fontWeight: 700 }}>
                          Lines total{currency ? ` · ${currency}` : ""}
                        </td>
                        <td style={{ textAlign: "right", fontWeight: 800 }}>{fmtMoney(lineData.totalCents / 100)}</td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>

              {lineData.totalCents !== null && headerNet !== null && (
                <div
                  style={{
                    marginTop: "10px",
                    padding: "8px 12px",
                    borderRadius: "8px",
                    fontSize: "var(--type-caption)",
                    fontWeight: 600,
                    background: linesMatch ? "#e8f5ec" : "#fef3c7",
                    color: linesMatch ? "#166534" : "#8a5300",
                  }}
                >
                  {linesMatch
                    ? `✓ Lines add up to the net amount on the invoice (${currency} ${fmtMoney(headerNet)})`
                    : `Lines total ${currency} ${fmtMoney(lineData.totalCents / 100)} does not match the invoice net amount (${currency} ${fmtMoney(headerNet)})`}
                </div>
              )}
            </PanelShell>
          )}
        </>
      )}

      {CHECK_ROWS.map(([code, label, buttonText]) =>
        stepByCode[code]?.detail ? (
          <CheckSection key={code} step={stepByCode[code]} label={label} buttonText={buttonText} />
        ) : null,
      )}
    </div>
  );
}
