import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` serves the pages and passes /api and /app to a running portal
// (set PORTAL_PORT to its port). `npm run build` writes dist/, which the portal serves.
const backend = `http://localhost:${process.env.PORTAL_PORT ?? "41000"}`;

export default defineConfig({
  plugins: [react()],
  build: { outDir: "dist", sourcemap: false, assetsInlineLimit: 0 },
  server: {
    host: "127.0.0.1",
    proxy: { "/api": backend, "/app": { target: backend, ws: true } },
  },
});
