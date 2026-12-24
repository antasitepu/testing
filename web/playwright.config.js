import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  outputDir: "../test-results/playwright",
  use: {
    baseURL: "http://127.0.0.1:4173",
    viewport: { width: 1440, height: 900 },
    trace: "retain-on-failure"
  },
  webServer: [
    {
      command: "E2E_FIXTURE_PORT=3100 npm run fixture:e2e",
      url: "http://127.0.0.1:3100/api/v1/markets",
      reuseExistingServer: false
    },
    {
      command: "E2E_FIXTURE_PORT=3100 npm run dev -- --port 4173",
      url: "http://127.0.0.1:4173",
      reuseExistingServer: false
    }
  ]
});
