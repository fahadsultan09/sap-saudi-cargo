import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 8080,
    strictPort: true,
    proxy: {
      "/api": "http://127.0.0.1:8000",
      "/auth": "http://127.0.0.1:8000",
      "/config": "http://127.0.0.1:8000",
      "/client-assets": "http://127.0.0.1:8000",
      "/health": "http://127.0.0.1:8000",
    },
  },
});
