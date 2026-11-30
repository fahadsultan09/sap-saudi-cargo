import { useEffect, useState } from "react";
import { apiJson } from "../lib/api";

// Generic list loader. Knows nothing about invoices or credit notes.
// endpoint: "/api/v1/cases"   params: { limit: 200 }   select: (data) => data.items
export default function useList({ endpoint, params, userId, refreshMs, select = (d) => d.items || [] }) {
    const [items, setItems] = useState([]);
    const [total, setTotal] = useState(0);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    const query = params ? `?${new URLSearchParams(params).toString()}` : "";
    const url = `${endpoint}${query}`;

    useEffect(() => {
        let alive = true;

        async function load() {
            try {
                const data = await apiJson("GET", url);
                if (!alive) return;
                const list = select(data);
                setItems(list);
                setTotal(data.total ?? list.length);
                setError("");
            } catch (err) {
                if (alive) setError(err.message);
            } finally {
                if (alive) setLoading(false);
            }
        }

        load();
        const timer = refreshMs ? setInterval(load, refreshMs) : null;
        return () => {
            alive = false;
            if (timer) clearInterval(timer);
        };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [url, userId, refreshMs]);

    return { items, total, loading, error };
}