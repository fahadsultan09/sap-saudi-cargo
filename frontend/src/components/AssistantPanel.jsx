import React, { useState } from "react";
import AssistantPanel from "../components/AssistantPanel";
import { isAssistantBeta, setAssistantBeta } from "../lib/assistantBeta";

// AI assistant page. Shown only while the beta is on (see lib/assistantBeta.js).
export default function AssistantPage() {
    const [enabled, setEnabled] = useState(() => isAssistantBeta());

    if (!enabled) {
        return (
            <div style={{ padding: "1.5rem", maxWidth: 900 }}>
                <h1>AI assistant</h1>
                <p>The AI assistant is in beta. Turn on the beta to try it.</p>
                <button type="button" onClick={() => { setAssistantBeta(true); setEnabled(true); }}>
                    Turn on beta
                </button>
            </div>
        );
    }

    return (
        <div style={{ padding: "1.5rem", maxWidth: 900 }}>
            <header style={{ display: "flex", gap: "0.75rem", alignItems: "center" }}>
                <h1 style={{ margin: 0 }}>AI assistant</h1>
                <span style={{ fontSize: "0.75rem", padding: "0.15rem 0.5rem", borderRadius: 999, background: "#fef3c7", color: "#92400e" }}>
                    Beta
                </span>
                <button
                    type="button"
                    onClick={() => { setAssistantBeta(false); setEnabled(false); }}
                    style={{ marginLeft: "auto" }}
                >
                    Turn off beta
                </button>
            </header>
            <p>Answers come from the invoice records you can access. Check important figures in the Worklist before acting.</p>
            <AssistantPanel />
        </div>
    );
}