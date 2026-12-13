/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import path from "path";

// Ports and upstreams can be moved with env vars when the defaults are taken.
const gatewayUrl = process.env.DASHBOARD_GATEWAY_URL ?? "http://localhost:8016";
const narrativeUrl = process.env.DASHBOARD_NARRATIVE_URL ?? "http://localhost:8080";
// Extra hostnames the dev server answers to, comma-separated, e.g. ".ts.net"
// when it sits behind `tailscale serve`. Unset keeps Vite's localhost-only check.
const allowedHosts = process.env.DASHBOARD_ALLOWED_HOSTS?.split(",")
  .map((host) => host.trim())
  .filter(Boolean);

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    port: Number(process.env.DASHBOARD_PORT ?? 3000),
    allowedHosts,
    proxy: {
      "/api": {
        target: gatewayUrl,
        changeOrigin: true,
        // Append the accepted socket peer, including after caller-supplied XFF.
        // The gateway uses the entire chain for its local-control exception.
        xfwd: true,
      },
      "/ws": {
        target: gatewayUrl.replace(/^http/, "ws"),
        ws: true,
      },
      // narrative-svc read API (run: uvicorn --factory narrative_svc.api:build_app_from_env --port 8080)
      // NOTE: prefix is `/narrative-api` (not `/narrative`) so it does not collide
      // with the client-side routes under `/narrative/*` — a full-page load of
      // /narrative/radar must hit the SPA fallback, not get proxied to the API.
      "/narrative-api": {
        target: narrativeUrl,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/narrative-api/, ""),
      },
    },
  },
  build: {
    rollupOptions: {
      output: {
        // Libraries change far less often than the app: separate chunks stay
        // cached across deploys and keep each chunk under the size warning.
        manualChunks(id) {
          if (!id.includes("node_modules")) return undefined;
          if (/[\\/]node_modules[\\/](recharts|d3-[^\\/]+|victory-vendor)[\\/]/.test(id)) return "vendor-charts";
          if (/[\\/]node_modules[\\/](react|react-dom|react-router|react-router-dom|scheduler|@remix-run)[\\/]/.test(id)) {
            return "vendor-react";
          }
          return undefined;
        },
      },
    },
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/test/setup.ts",
    include: ["src/**/*.test.{ts,tsx}", "tests/**/*.test.ts"],
  },
});
