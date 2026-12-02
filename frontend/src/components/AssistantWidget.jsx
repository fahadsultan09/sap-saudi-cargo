import React, { useEffect, useState } from "react";
import ChatScreen from "./ChatScreen";
import ErrorBoundary from "./ErrorBoundary";
import { isAssistantBeta, setAssistantBeta } from "../lib/assistantBeta";

function AssistantBadgeIcon({ open }) {
    if (open) {
        return (
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2">
                <path d="M18 6L6 18M6 6l12 12" strokeLinecap="round" />
            </svg>
        );
    }

    // Distinct AP Assistant mark: ledger/invoice sheet + 4-point AI spark
    return (
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
            <path
                d="M5 4.5A1.5 1.5 0 0 1 6.5 3h7.879a1.5 1.5 0 0 1 1.06.44l3.121 3.121a1.5 1.5 0 0 1 .44 1.06V19.5A1.5 1.5 0 0 1 17.5 21h-11A1.5 1.5 0 0 1 5 19.5v-15Z"
                stroke="currentColor"
                strokeWidth="1.75"
                strokeLinejoin="round"
            />
            <path d="M8.5 8.5h4.5M8.5 12h3M8.5 15.5h3.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
            <path
                d="M17.5 12.2l.75 1.95 1.95.75-1.95.75-.75 1.95-.75-1.95-1.95-.75 1.95-.75.75-1.95Z"
                fill="currentColor"
            />
        </svg>
    );
}

export default function AssistantWidget({ position = "bottom-right" }) {
    const [open, setOpen] = useState(false);
    const [beta, setBeta] = useState(() => isAssistantBeta());

    useEffect(() => {
        if (!open) return;
        function onKeyDown(e) {
            if (e.key === "Escape") setOpen(false);
        }
        window.addEventListener("keydown", onKeyDown);
        return () => window.removeEventListener("keydown", onKeyDown);
    }, [open]);

    function toggleBeta(on) {
        setAssistantBeta(on);
        setBeta(on);
    }

    const sideStyle =
        position === "bottom-left"
            ? { left: 20, right: "auto", alignItems: "flex-start" }
            : { right: 20, left: "auto", alignItems: "flex-end" };

    return (
        <div
            style={{
                position: "fixed",
                bottom: 20,
                zIndex: 1000,
                display: "flex",
                flexDirection: "column",
                gap: 10,
                ...sideStyle,
            }}
        >
            {open && (
                <section
                    role="dialog"
                    aria-label="AI assistant"
                    style={{
                        width: "min(380px, calc(100vw - 40px))",
                        height: "min(520px, calc(100vh - 104px))",
                        display: "flex",
                        flexDirection: "column",
                        background: "var(--ref-surface, #ffffff)",
                        color: "var(--ref-text, #0f172a)",
                        border: "1px solid var(--ref-border, #d9e2ec)",
                        borderRadius: 12,
                        boxShadow: "0 14px 34px rgba(15, 23, 42, 0.16)",
                        overflow: "hidden",
                    }}
                >
                    <header
                        style={{
                            display: "flex",
                            alignItems: "center",
                            gap: 8,
                            padding: "11px 14px",
                            background: "var(--ref-header-bg, var(--ref-surface-alt, #f8fafc))",
                            borderBottom: "1px solid var(--ref-border, #e2e8f0)",
                        }}
                    >
                        <span
                            aria-hidden="true"
                            style={{
                                display: "inline-flex",
                                alignItems: "center",
                                justifyContent: "center",
                                width: 24,
                                height: 24,
                                borderRadius: 6,
                                background: "var(--ref-primary-soft, rgba(15, 76, 129, 0.12))",
                                color: "var(--ref-primary, #0f4c81)",
                            }}
                        >
                            <AssistantBadgeIcon open={false} />
                        </span>
                        <strong style={{ fontSize: "0.92rem" }}>AI Assistant</strong>
                        <span
                            style={{
                                fontSize: "0.7rem",
                                fontWeight: 600,
                                padding: "2px 8px",
                                borderRadius: 999,
                                background: "var(--ref-badge-bg, #fef3c7)",
                                color: "var(--ref-badge-text, #92400e)",
                            }}
                        >
                            Beta
                        </span>
                        <button
                            type="button"
                            onClick={() => setOpen(false)}
                            aria-label="Close AI assistant"
                            style={{
                                marginLeft: "auto",
                                border: "none",
                                background: "transparent",
                                color: "var(--ref-muted, #475569)",
                                fontSize: "1.15rem",
                                lineHeight: 1,
                                cursor: "pointer",
                                padding: "4px 6px",
                                borderRadius: 6,
                            }}
                        >
                            ×
                        </button>
                    </header>

                    {beta ? (
                        <>
                            <ErrorBoundary>
                                <ChatScreen />
                            </ErrorBoundary>
                            <div
                                style={{
                                    display: "flex",
                                    justifyContent: "space-between",
                                    alignItems: "center",
                                    padding: "6px 12px",
                                    borderTop: "1px solid var(--ref-border, #e2e8f0)",
                                    background: "var(--ref-surface-alt, #f8fafc)",
                                    fontSize: "0.75rem",
                                    color: "var(--ref-muted, #64748b)",
                                }}
                            >
                                <span>Invoice records only</span>
                                <button
                                    type="button"
                                    onClick={() => toggleBeta(false)}
                                    style={{
                                        border: "none",
                                        background: "transparent",
                                        color: "inherit",
                                        textDecoration: "underline",
                                        cursor: "pointer",
                                        fontSize: "0.75rem",
                                        padding: 0,
                                    }}
                                >
                                    Turn off beta
                                </button>
                            </div>
                        </>
                    ) : (
                        <div style={{ padding: 18, display: "flex", flexDirection: "column", gap: 12 }}>
                            <p
                                style={{
                                    margin: 0,
                                    fontSize: "0.88rem",
                                    lineHeight: 1.5,
                                    color: "var(--ref-muted, #334155)",
                                }}
                            >
                                The AI assistant is in beta. It answers from invoice records and may be wrong, so
                                check important figures before acting.
                            </p>
                            <div>
                                <button
                                    type="button"
                                    onClick={() => toggleBeta(true)}
                                    style={{
                                        padding: "8px 14px",
                                        borderRadius: 8,
                                        border: "1px solid var(--ref-primary, #0f4c81)",
                                        background: "var(--ref-primary, #0f4c81)",
                                        color: "var(--ref-primary-contrast, #ffffff)",
                                        fontWeight: 600,
                                        fontSize: "0.85rem",
                                        cursor: "pointer",
                                    }}
                                >
                                    Turn on beta
                                </button>
                            </div>
                        </div>
                    )}
                </section>
            )}

            <button
                type="button"
                onClick={() => setOpen((prev) => !prev)}
                aria-expanded={open}
                aria-label={open ? "Close AI assistant" : "Open AI assistant"}
                style={{
                    width: 48,
                    height: 48,
                    borderRadius: 14,
                    border: "1px solid var(--ref-primary-border, var(--ref-primary, #0f4c81))",
                    background: open
                        ? "var(--ref-surface, #ffffff)"
                        : "var(--ref-primary, #0f4c81)",
                    color: open
                        ? "var(--ref-primary, #0f4c81)"
                        : "var(--ref-primary-contrast, #ffffff)",
                    boxShadow: "0 8px 22px rgba(15, 23, 42, 0.2)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    cursor: "pointer",
                }}
            >
                <AssistantBadgeIcon open={open} />
            </button>
        </div>
    );
}