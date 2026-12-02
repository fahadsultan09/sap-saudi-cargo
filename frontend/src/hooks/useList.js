import { useEffect, useState } from "react";
import { apiJson } from "../lib/api";

// Generic list loader with visibility-aware background refresh.
export default function useList({ endpoint, params, refreshMs, select = (d) => d.items || [] }) {
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [raw, setRaw] = useState(null);

  const query = params ? new URLSearchParams(params).toString() : "";
  const url = query ? `${endpoint}?${query}` : endpoint;

  useEffect(() => {
    let alive = true;

    async function load() {
      try {
        const data = await apiJson("GET", url);
        if (!alive) return;
        const list = select(data);
        setRaw(data);
        setItems(list);
        setTotal(data?.total ?? list.length);
        setError("");
      } catch (err) {
        if (alive) setError(err.message);
      } finally {
        if (alive) setLoading(false);
      }
    }

    load();
    const timer = refreshMs
      ? setInterval(() => {
          if (document.visibilityState === "visible") load();
        }, refreshMs)
      : null;

    const onVis = () => {
      if (document.visibilityState === "visible") load();
    };
    document.addEventListener("visibilitychange", onVis);

    return () => {
      alive = false;
      if (timer) clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [url, refreshMs]);

  return { items, total, loading, error, raw };
}
