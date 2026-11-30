import { useEffect, useState } from "react";
import { apiJson } from "../lib/api";
import { LIST_REFRESH_MS } from "../lib/constants";

// Data fetching only. No filtering, no UI.
export default function useCases(userId, { limit = 200, offset = 0 } = {}) {
    const [items, setItems] = useState([]);
    const [total, setTotal] = useState(0);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState("");

    useEffect(() => {
        let alive = true;

        async function load() {
            try {
                const data = await apiJson("GET", `/api/v1/cases?limit=${limit}&offset=${offset}`);
                if (!alive) return;
                setItems(data.items || []);
                setTotal(data.total ?? (data.items || []).length);
                setError("");
            } catch (err) {
                if (alive) setError(err.message);
            } finally {
                if (alive) setLoading(false);
            }
        }

        load();
        const timer = setInterval(load, LIST_REFRESH_MS);
        return () => {
            alive = false;
            clearInterval(timer);
        };
    }, [userId, limit, offset]);

    return { items, total, loading, error };
}