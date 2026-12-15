import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// Dev: the browser talks only to http://localhost:5173; /api is proxied to the
// control plane so the session cookie and CSRF cookie stay same-origin.
// PH_API_TARGET (env, or .env.<mode>: `--mode m2` uses .env.m2 for the M2 DEV stack of
// spikes/m2_e2e/dev_stack.py) points the proxy at another control plane.
export default defineConfig(({ mode }) => {
  const apiTarget = loadEnv(mode, process.cwd(), "").PH_API_TARGET ?? "http://127.0.0.1:8080";
  return {
    plugins: [react()],
    server: {
      host: "localhost",
      port: 5173,
      strictPort: true,
      proxy: {
        "/api": {
          target: apiTarget,
          changeOrigin: false,
          secure: false,
          ws: true,
        },
      },
    },
    preview: {
      host: "localhost",
      port: 4173,
      strictPort: true,
      proxy: {
        "/api": { target: apiTarget, changeOrigin: false, ws: true },
      },
    },
    build: {
      outDir: "dist",
      emptyOutDir: true,
      sourcemap: false,
      target: "es2022",
      // Country flags (flag-icons) stay separate files, loaded only when shown.
      assetsInlineLimit: (file) => (file.includes("flag-icons") ? false : undefined),
    },
  };
});
