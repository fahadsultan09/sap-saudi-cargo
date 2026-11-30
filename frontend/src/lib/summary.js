// Builds the summary cards from card definitions in a config.
//   { type: "distinct", field: "vendor" }      -> how many different values, and the most common one
//   { type: "count", statuses: ["RETURNED"] }  -> how many rows have one of these statuses
// unit and sub can be a string or a function(ctx).

const EMPTY = (v) => v == null || v === "" || v === "-";
const resolve = (v, ctx) => (typeof v === "function" ? v(ctx) : v);

export function buildSummaryCards(defs = [], rows, ctx) {
    return defs.map((def) => {
        const base = {
            id: def.id,
            icon: def.icon,
            title: def.title,
            arrow: def.arrow,
            action: def.action,
        };

        if (def.type === "count") {
            const value = rows.filter((r) => def.statuses.includes(r.status)).length;
            return { ...base, value, unit: resolve(def.unit, ctx), sub: resolve(def.sub, ctx) };
        }

        // distinct
        const counts = new Map();
        rows.forEach((r) => {
            const v = r[def.field];
            if (!EMPTY(v)) counts.set(v, (counts.get(v) || 0) + 1);
        });
        let top = null;
        counts.forEach((n, v) => {
            if (!top || n > top.n) top = { v, n };
        });
        const stats = { ...ctx, distinct: counts.size, top: top?.v, topCount: top?.n || 0 };
        return {
            ...base,
            value: counts.size,
            unit: resolve(def.unit, stats),
            sub: def.sub ? resolve(def.sub, stats) : top ? `Most: ${top.v} (${top.n})` : "No data yet",
        };
    });
}