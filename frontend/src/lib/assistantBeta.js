// Beta switch for the AI assistant.
// A per-browser choice (set on the assistant page) wins. Otherwise VITE_ASSISTANT_BETA=true turns it on for everyone.
const KEY = "ap.betaAssistant";

export function isAssistantBeta() {
    try {
        const stored = window.localStorage.getItem(KEY);
        if (stored !== null) return stored === "true";
    } catch {
        // Storage can be blocked in some browsers; fall back to the build setting.
    }
    return import.meta.env?.VITE_ASSISTANT_BETA === "true";
}

export function setAssistantBeta(on) {
    try {
        window.localStorage.setItem(KEY, on ? "true" : "false");
    } catch {
        // Storage unavailable: the choice lasts for this page view only.
    }
}