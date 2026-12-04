import { defineConfig } from "vite";
// The console never talks to Postgres, the bank or an agent. It reads the console API's event stream
// and REST endpoints only, so the ledger stays the single source of truth for everything it shows.
// RIPPLEBACK_CONSOLE_API is the console API (python -m rippleback.console_api) or the v0 recorded-run
// server (npm run fake-server, port 5176); RIPPLEBACK_CONSOLE_VITE_PORT is the dev server's port.
const api = process.env.RIPPLEBACK_CONSOLE_API ?? "http://localhost:5176";
export default defineConfig({
  server: {
    port: Number(process.env.RIPPLEBACK_CONSOLE_VITE_PORT ?? 5175),
    proxy: {
      "/api": { target: api, changeOrigin: true },
      "/stream": { target: api.replace(/^http/, "ws"), ws: true },
    },
  },
  build: { outDir: "dist", sourcemap: true },
});
