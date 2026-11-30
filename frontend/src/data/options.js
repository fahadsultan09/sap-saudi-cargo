// Static option lists and card content.
export const SCOPE_OPTIONS = [
    { value: "Me", label: "Me" },
    { value: "Team", label: "Team" },
];

export const STATUS_OPTIONS = [
    { value: "open", label: "Open" },
    { value: "closed", label: "Closed" },
];

export const VIEW_OPTIONS = [
    { value: "table", label: "Table" },
    { value: "split", label: "Split" },
];


// These numbers are hardcoded in the original page. They should come from the API later.
export function getSummaryCards({ total, needReview }) {
    return [
        { id: "plant", icon: "🏭", title: "By Plant / Unit", value: 3, unit: "plants", sub: "Karachi, Nooriabad & Muridke" },
        { id: "dept", icon: "📑", title: "By Department", value: 14, unit: "departments", sub: "Procurement, Packaging & Ops" },
        { id: "supplier", icon: "🏢", title: "By Supplier", value: Math.min(total, 59), unit: "suppliers", sub: `Top: Agritech Packaging · ${total} invoices` },
        { id: "review", icon: "☑", title: "Need Review", value: needReview, unit: "invoices", sub: "Active workflow items requiring attention", arrow: "→", action: "showOpen" },
    ];
}