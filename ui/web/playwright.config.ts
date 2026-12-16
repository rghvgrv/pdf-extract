import { defineConfig } from "@playwright/test";
import path from "node:path";
import { createRequire } from "node:module";

// The app runs on its own port and data folder, with the test hooks on (fake memory probe).
// Tests share one worker process and run in order. Start them with: cd ui/web && npx playwright test
const root = path.resolve(import.meta.dirname, "../..");
process.env.E2E_ROOT = root;            // for the tests (workers inherit it)
// the tests live in <repo>/e2e, outside this package: let them resolve @playwright/test from here
process.env.NODE_PATH = path.join(import.meta.dirname, "node_modules");
createRequire(import.meta.url)("node:module").Module._initPaths();
const data = path.join(root, "e2e", ".data", `run-${process.env.E2E_RUN || "local"}`);
const port = 8766;

export default defineConfig({
  testDir: path.join(root, "e2e"),
  fullyParallel: false,
  workers: 1,
  timeout: 5 * 60_000,
  reporter: [["list"]],
  use: { baseURL: `http://127.0.0.1:${port}`, acceptDownloads: true },
  webServer: {
    command: `uv run python -m ui --port ${port} --data-dir "${data}" --output-root "${path.join(data, "output")}"`,
    cwd: root,
    url: `http://127.0.0.1:${port}/api/limits`,
    env: { PDF_UI_TEST_HOOKS: "1" },
    timeout: 180_000,
    reuseExistingServer: false,
    stdout: "ignore",
    stderr: "pipe",
  },
});
