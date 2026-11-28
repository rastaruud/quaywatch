import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// npm run dev: open http://localhost:5173, API and WebSocket go to a running Quaywatch (default http://localhost:8080)
const backend = process.env.QW_BACKEND ?? "http://localhost:8080";

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false, chunkSizeWarningLimit: 600 },
  server: {
    proxy: {
      "/api": backend,
      "/static": backend,
      "/login": backend,
      "/ws": { target: backend, ws: true },
    },
  },
});
