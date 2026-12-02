import React, { useEffect, useRef, useState } from "react";
import { apiJson } from "../lib/api";

const SUGGESTIONS = [
    "Which invoices need attention?",
    "Which invoices are awaiting approval?",
    "Which invoices have duplicate warnings?",
];

function normalizeAnswer(data) {
    if (!data) return "No answer.";
    const raw = data.answer ?? data.reply ?? data.message ?? data;
    if (typeof raw === "string") return raw.trim() || "No answer.";
    if (raw instanceof Map) {
        return Array.from(raw.entries())
            .map(([k, v]) => `${k}: ${String(v)}`)
            .join("\n");
    }
    if (typeof raw === "object") {
        try {
            return JSON.stringify(raw, null, 2);
        } catch {
            return String(raw);
        }
    }
    return String(raw);
}

function normalizeCitations(data) {
    if (Array.isArray(data?.cites)) return data.cites.map(String);
    if (Array.isArray(data?.citations)) return data.citations.map(String);
    return [];
}

function SendArrowIcon() {
    return (
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
            <path d="M12 19V5M5 12l7-7 7 7" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
    );
}

export default function ChatScreen() {
    const [messages, setMessages] = useState([]);
    const [text, setText] = useState("");
    const [busy, setBusy] = useState(false);
    const listRef = useRef(null);
    const textareaRef = useRef(null);

    const safeMessages = Array.isArray(messages) ? messages : [];

    useEffect(() => {
        const el = listRef.current;
        if (el) {
            el.scrollTop = el.scrollHeight;
        }
    }, [safeMessages.length, busy]);

    useEffect(() => {
        const ta = textareaRef.current;
        if (!ta) return;
        ta.style.height = "auto";
        ta.style.height = `${Math.min(ta.scrollHeight, 110)}px`;
    }, [text]);

    async function send(question) {
        const q = (typeof question === "string" ? question : text).trim();
        if (!q || busy) return;

        setText("");
        setMessages((prev) => [...(Array.isArray(prev) ? prev : []), { role: "user", text: q }]);
        setBusy(true);

        try {
            const data = await apiJson("POST", "/api/v1/assistant/query", { question: q });
            const answerText = normalizeAnswer(data);
            const cites = normalizeCitations(data);

            setMessages((prev) => [
                ...(Array.isArray(prev) ? prev : []),
                {
                    role: "assistant",
                    text: answerText,
                    cites,
                },
            ]);
        } catch (err) {
            setMessages((prev) => [
                ...(Array.isArray(prev) ? prev : []),
                {
                    role: "error",
                    text: String(err?.message || "The assistant could not answer. Try again."),
                },
            ]);
        } finally {
            setBusy(false);
        }
    }

    function handleKeyDown(e) {
        if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            send();
        }
    }

    function resetChat() {
        if (busy) return;
        setMessages([]);
        setText("");
    }

    return (
        <div
            style={{
                display: "flex",
                flexDirection: "column",
                flex: 1,
                minHeight: 0,
                background: "var(--ref-surface, #ffffff)",
                color: "var(--ref-text, #0f172a)",
            }}
        >
            {safeMessages.length > 0 && (
                <div
                    style={{
                        display: "flex",
                        justifyContent: "flex-end",
                        padding: "6px 12px 0",
                    }}
                >
                    <button
                        type="button"
                        onClick={resetChat}
                        disabled={busy}
                        style={{
                            border: "1px solid var(--ref-border, #e2e8f0)",
                            background: "transparent",
                            color: "var(--ref-muted, #475569)",
                            borderRadius: 999,
                            padding: "3px 10px",
                            fontSize: "0.72rem",
                            fontWeight: 500,
                            cursor: busy ? "not-allowed" : "pointer",
                        }}
                    >
                        New chat
                    </button>
                </div>
            )}

            <div
                ref={listRef}
                aria-live="polite"
                style={{
                    flex: 1,
                    minHeight: 0,
                    overflowY: "auto",
                    padding: "12px 14px",
                    display: "flex",
                    flexDirection: "column",
                    gap: "14px",
                }}
            >
                {safeMessages.length === 0 && (
                    <div
                        style={{
                            flex: 1,
                            display: "flex",
                            flexDirection: "column",
                            justifyContent: "center",
                            gap: 10,
                            padding: "8px 2px",
                        }}
                    >
                        <div style={{ fontSize: "0.95rem", fontWeight: 600 }}>
                            How can I help with invoices?
                        </div>
                        <p style={{ margin: 0, fontSize: "0.8rem", color: "var(--ref-muted, #64748b)", lineHeight: 1.45 }}>
                            Ask about approvals, exceptions, or duplicate flags across accessible records.
                        </p>
                        <div style={{ display: "flex", flexDirection: "column", gap: 6, marginTop: 4 }}>
                            {SUGGESTIONS.map((s) => (
                                <button
                                    key={s}
                                    type="button"
                                    onClick={() => send(s)}
                                    style={{
                                        display: "flex",
                                        alignItems: "center",
                                        justifyContent: "space-between",
                                        width: "100%",
                                        textAlign: "left",
                                        padding: "9px 12px",
                                        borderRadius: 10,
                                        border: "1px solid var(--ref-border, #e2e8f0)",
                                        background: "var(--ref-surface-alt, #f8fafc)",
                                        color: "var(--ref-text, #0f172a)",
                                        fontSize: "0.82rem",
                                        cursor: "pointer",
                                    }}
                                >
                                    <span>{s}</span>
                                    <span style={{ color: "var(--ref-muted, #64748b)", fontSize: "0.9rem" }}>→</span>
                                </button>
                            ))}
                        </div>
                    </div>
                )}

                {safeMessages.map((m, i) => {
                    const isUser = m.role === "user";
                    const isError = m.role === "error";

                    if (isUser) {
                        return (
                            <div
                                key={i}
                                style={{
                                    alignSelf: "flex-end",
                                    maxWidth: "85%",
                                    padding: "9px 13px",
                                    borderRadius: "16px 16px 4px 16px",
                                    background: "var(--ref-primary-soft, rgba(15, 76, 129, 0.1))",
                                    color: "var(--ref-text, #0f172a)",
                                    fontSize: "0.85rem",
                                    lineHeight: 1.45,
                                    whiteSpace: "pre-wrap",
                                    wordBreak: "break-word",
                                }}
                            >
                                {String(m.text ?? "")}
                            </div>
                        );
                    }

                    return (
                        <div
                            key={i}
                            style={{
                                display: "flex",
                                flexDirection: "column",
                                gap: 6,
                                paddingBottom: 10,
                                borderBottom: "1px solid var(--ref-border, #f1f5f9)",
                                color: isError ? "#b91c1c" : "var(--ref-text, #0f172a)",
                            }}
                        >
                            <div
                                style={{
                                    fontSize: "0.72rem",
                                    fontWeight: 600,
                                    letterSpacing: "0.02em",
                                    color: isError ? "#b91c1c" : "var(--ref-muted, #64748b)",
                                }}
                            >
                                {isError ? "Error" : "Assistant"}
                            </div>
                            <div
                                style={{
                                    fontSize: "0.85rem",
                                    lineHeight: 1.55,
                                    whiteSpace: "pre-wrap",
                                    wordBreak: "break-word",
                                    padding: isError ? "8px 10px" : 0,
                                    borderRadius: isError ? 8 : 0,
                                    background: isError ? "#fef2f2" : "transparent",
                                }}
                            >
                                {String(m.text ?? "")}
                            </div>
                            {!isError && Array.isArray(m.cites) && m.cites.length > 0 && (
                                <div style={{ display: "flex", flexWrap: "wrap", gap: 4, marginTop: 2 }}>
                                    {m.cites.map((cite, idx) => (
                                        <span
                                            key={`${cite}-${idx}`}
                                            style={{
                                                fontSize: "0.7rem",
                                                padding: "2px 7px",
                                                borderRadius: 999,
                                                border: "1px solid var(--ref-border, #e2e8f0)",
                                                background: "var(--ref-surface-alt, #f8fafc)",
                                                color: "var(--ref-muted, #475569)",
                                            }}
                                        >
                                            {cite}
                                        </span>
                                    ))}
                                </div>
                            )}
                        </div>
                    );
                })}

                {busy && (
                    <div style={{ display: "flex", alignItems: "center", gap: 8, padding: "2px 0" }}>
                        <span
                            aria-hidden="true"
                            style={{
                                width: 8,
                                height: 8,
                                borderRadius: "50%",
                                background: "var(--ref-primary, #0f4c81)",
                                opacity: 0.75,
                            }}
                        />
                        <span style={{ fontSize: "0.82rem", color: "var(--ref-muted, #64748b)" }}>
                            Thinking…
                        </span>
                    </div>
                )}
            </div>

            <form
                onSubmit={(e) => {
                    e.preventDefault();
                    send();
                }}
                style={{
                    padding: "8px 12px 12px",
                    background: "var(--ref-surface, #ffffff)",
                }}
            >
                <div
                    style={{
                        display: "flex",
                        alignItems: "flex-end",
                        gap: 8,
                        padding: "8px 8px 8px 12px",
                        borderRadius: 16,
                        border: "1px solid var(--ref-border, #cbd5e1)",
                        background: "var(--ref-surface-alt, #f8fafc)",
                    }}
                >
                    <textarea
                        ref={textareaRef}
                        rows={1}
                        aria-label="Ask the AI assistant"
                        value={text}
                        onChange={(e) => setText(e.target.value)}
                        onKeyDown={handleKeyDown}
                        placeholder="Message AI Assistant…"
                        maxLength={500}
                        disabled={busy}
                        style={{
                            flex: 1,
                            minWidth: 0,
                            resize: "none",
                            border: "none",
                            background: "transparent",
                            color: "var(--ref-text, #0f172a)",
                            fontFamily: "inherit",
                            fontSize: "0.85rem",
                            lineHeight: 1.45,
                            outline: "none",
                        }}
                    />
                    <button
                        type="submit"
                        disabled={busy || !text.trim()}
                        aria-label="Send message"
                        style={{
                            width: 32,
                            height: 32,
                            flexShrink: 0,
                            borderRadius: "50%",
                            border: "none",
                            background: busy || !text.trim() ? "#cbd5e1" : "var(--ref-primary, #0f4c81)",
                            color: busy || !text.trim() ? "#64748b" : "var(--ref-primary-contrast, #ffffff)",
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "center",
                            cursor: busy || !text.trim() ? "not-allowed" : "pointer",
                        }}
                    >
                        <SendArrowIcon />
                    </button>
                </div>
            </form>
        </div>
    );
}