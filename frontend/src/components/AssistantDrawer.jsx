import React, { useState } from "react";
import ChatScreen from "./ChatScreen";
import ErrorBoundary from "./ErrorBoundary";
import { isAssistantBeta, setAssistantBeta } from "../lib/assistantBeta";

// The chat drawer. The Shell owns `open` and renders the sidebar card that opens it.
// The assistant is opt-in: until the beta is turned on, the drawer only shows the switch.
export default function AssistantDrawer({ open, onClose }) {
    const [beta, setBeta] = useState(() => isAssistantBeta());

    if (!open) return null;

    function toggleBeta(on) {
        setAssistantBeta(on);
        setBeta(on);
    }

    return (
        <aside
            aria-label="AI assistant"
            style={{
                position: "fixed",
                top: 0,
                right: 0,
                height: "100vh",
                width: "min(420px, 100vw)",
                zIndex: 1000,
                display: "flex",
                flexDirection: "column",
                background: "#fff",
                boxShadow: "-4px 0 16px rgba(0,0,0,0.15)",
            }}
        >
            <header style={{ display: "flex", alignItems: "center", gap: "0.5rem", padding: "0.75rem", borderBottom: "1px solid #e2e8f0" }}>
                <strong>AI assistant</strong>
                <span style={{ fontSize: "0.7rem", padding: "0.1rem 0.45rem", borderRadius: 999, background: "#fef3c7", color: "#92400e" }}>
                    Beta
                </span>
                <button type="button" onClick={onClose} style={{ marginLeft: "auto" }}>
                    Close
                </button>
            </header>

            {beta ? (
                <>
                    <ErrorBoundary>
                        <ChatScreen />
                    </ErrorBoundary>
                    <div style={{ padding: "0 0.75rem 0.5rem", fontSize: "0.75rem" }}>
                        <button type="button" onClick={() => toggleBeta(false)}>
                            Turn off beta
                        </button>
                    </div>
                </>
            ) : (
                <div style={{ padding: "1rem" }}>
                    <p>The AI assistant is in beta. It answers from invoice records and may be wrong, so check important figures before acting.</p>
                    <button type="button" onClick={() => toggleBeta(true)}>
                        Turn on beta
                    </button>
                </div>
            )}
        </aside>
    );
}