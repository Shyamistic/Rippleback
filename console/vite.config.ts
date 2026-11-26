import { defineConfig } from "vite";

// The console never talks to Postgres, the bank or an agent. It reads the gateway's event stream
// and REST endpoints only, so the ledger stays the single source of truth for everything it shows.
export default defineConfig({
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://localhost:8080", changeOrigin: true },
      "/stream": { target: "ws://localhost:8080", ws: true },
    },
  },
  build: { outDir: "dist", sourcemap: true },
});
