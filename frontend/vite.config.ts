import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { mockApi } from "./src/api/mock/plugin.ts";
import { devGuard } from "./src/dev/guard.ts";

const BACKEND = "http://127.0.0.1:8000";

export default defineConfig(({ mode }) => ({
  plugins: [devGuard(), react(), ...(mode === "mock" ? [mockApi()] : [])],
  server: {
    host: "127.0.0.1",
    port: mode === "mock" ? 5174 : 5173,
    strictPort: true,
    proxy: {
      "/api": {
        target: BACKEND,
        changeOrigin: true,
        configure(proxy) {
          // The backend accepts only its own origin. Translate ours and pass any other on, so it is refused.
          proxy.on("proxyReq", (outgoing, incoming) => {
            if (incoming.headers.origin === `http://${incoming.headers.host}`) {
              outgoing.setHeader("origin", BACKEND);
            }
          });
        },
      },
    },
  },
  build: {
    // The backend's content security policy allows files from its own origin only, not data: URLs.
    assetsInlineLimit: 0,
  },
}));
