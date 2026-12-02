import React from "react";

// Catches a render error inside the assistant so it shows a message instead of blanking the app.
export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null };
  }

  static getDerivedStateFromError(error) {
    return { error };
  }

  componentDidCatch(error, info) {
    console.error("AI assistant error:", error, info);
  }

  render() {
    if (this.state.error) {
      const message = String(this.state.error?.message || this.state.error);
      return (
        <div role="alert" style={{ padding: "1rem", color: "#b91c1c" }}>
          <strong>The AI assistant hit an error.</strong>
          <div style={{ fontSize: "0.85rem", marginTop: "0.25rem", wordBreak: "break-word" }}>{message}</div>
          <button type="button" onClick={() => this.setState({ error: null })} style={{ marginTop: "0.5rem" }}>
            Try again
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}