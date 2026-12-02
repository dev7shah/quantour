import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { defineConfig, devices } from "@playwright/test";

function resolveChromiumExecutable(): string | undefined {
  const candidates = [
    path.join(
      os.homedir(),
      ".cache",
      "ms-playwright",
      "chromium-1248",
      "chrome-linux64",
      "chrome",
    ),
    "/usr/bin/google-chrome",
  ];
  return candidates.find((candidate) => fs.existsSync(candidate));
}

const executablePath = resolveChromiumExecutable();
const repoRoot = path.resolve(__dirname, "..");
const webPort = process.env.QUANTOUR_E2E_WEB_PORT ?? "3000";
const apiPort = process.env.QUANTOUR_E2E_API_PORT ?? "8000";
const webBaseUrl = `http://127.0.0.1:${webPort}`;
const apiBaseUrl = `http://127.0.0.1:${apiPort}`;

export default defineConfig({
  testDir: "./tests/e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: {
    timeout: 15_000,
  },
  reporter: [["list"]],
  use: {
    baseURL: webBaseUrl,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
    viewport: { width: 1440, height: 900 },
  },
  projects: [
    {
      name: "chromium",
      use: {
        ...devices["Desktop Chrome"],
        viewport: { width: 1440, height: 900 },
        launchOptions: executablePath ? { executablePath } : undefined,
      },
    },
  ],
  webServer: [
    {
      command: `../.venv/bin/uvicorn quantour.api.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: __dirname,
      url: `${apiBaseUrl}/api/v1/health`,
      reuseExistingServer: !process.env.CI,
      timeout: 30_000,
      env: {
        ...process.env,
        QUANTOUR_CORS_ORIGINS:
          process.env.QUANTOUR_CORS_ORIGINS ??
          JSON.stringify([
            "http://127.0.0.1:3000",
            "http://localhost:3000",
            webBaseUrl,
            `http://localhost:${webPort}`,
          ]),
        QUANTOUR_DB_PATH: path.join(
          repoRoot,
          "data",
          "processed",
          "quantour.duckdb",
        ),
      },
    },
    {
      command: `npm run start -- --hostname 127.0.0.1 --port ${webPort}`,
      cwd: __dirname,
      url: webBaseUrl,
      reuseExistingServer: !process.env.CI,
      timeout: 45_000,
      env: {
        ...process.env,
        NEXT_PUBLIC_API_BASE_URL: apiBaseUrl,
      },
    },
  ],
});
