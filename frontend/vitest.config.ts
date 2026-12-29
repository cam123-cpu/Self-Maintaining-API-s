import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";

// Times are shown in local time, so tests need a fixed zone.
process.env["TZ"] = "UTC";

export default defineConfig({
  plugins: [react()],
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.{ts,tsx}"],
    setupFiles: ["src/app/test-setup.ts"],
    maxWorkers: 2,
    restoreMocks: true,
    unstubGlobals: true,
  },
});
