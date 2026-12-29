import { defineConfig, devices } from "@playwright/test";

const baseURL = "http://127.0.0.1:5174";

export default defineConfig({
  testDir: "e2e",
  workers: 1,
  forbidOnly: true,
  reporter: "list",
  use: { baseURL },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 800 } } },
    { name: "phone", use: { ...devices["Pixel 7"] } },
  ],
  webServer: {
    command: "npm run dev:mock",
    url: baseURL,
    // Another builder's server may hold different code, so never reuse one.
    reuseExistingServer: false,
  },
});
