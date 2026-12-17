// 6.4 end-to-end tests: the built UI served by the app, the real worker, Fast preset.
import { APIRequestContext, expect, Page, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";

const DOC = path.join(process.env.E2E_ROOT || path.resolve("../.."), "Doc");
const SAMPLE = path.join(DOC, "sample-tables.pdf");
const EMBEDDED = path.join(DOC, "embedded-images-tables.pdf");

test.describe.configure({ mode: "serial" });

async function fakeMemory(request: APIRequestContext, gb: number | null, sustain = 20) {
  const r = await request.post("/api/test/memory", { data: { available_gb: gb, sustain_s: sustain } });
  expect(r.ok()).toBeTruthy();
}

async function cancelAll(request: APIRequestContext) {
  for (const j of await (await request.get("/api/jobs")).json()) {
    if (["queued", "running"].includes(j.status)) await request.post(`/api/jobs/${j.id}/cancel`);
  }
}

async function startRun(page: Page, files: string[], preset = "Fast") {
  await page.goto("/");
  await expect(page.getByTestId("models")).toBeVisible({ timeout: 60_000 });
  await page.getByTestId("file-input").setInputFiles(files);
  await page.locator(".preset").filter({ has: page.locator("strong", { hasText: new RegExp(`^${preset}$`) }) }).click();
  await page.getByRole("button", { name: /^Start/ }).click();
}

const jobId = (page: Page) => page.url().split("/jobs/")[1].split("/")[0];

test.beforeEach(async ({ request }) => {
  await fakeMemory(request, 16);
});

let sampleJob = "";

test("Fast run of sample-tables reaches 100 % with 29 tables", async ({ page }) => {
  test.setTimeout(15 * 60_000);
  await startRun(page, [SAMPLE]);
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  sampleJob = jobId(page);
  await expect(page.getByTestId("progress-label")).toContainText("100 %", { timeout: 15 * 60_000 });
  await expect(page.getByTestId("tiles-tables")).toContainText("29");
  await expect(page.getByTestId("job-status")).toHaveText("Done");
});

test("Results: 29 table cards, Go to page moves the viewer", async ({ page, request }) => {
  const doc = await (await request.get(`/api/jobs/${sampleJob}/document`)).json();
  const tablePage = parseInt(String(doc.tables[0].pages), 10);
  await page.goto(`/jobs/${sampleJob}/results`);
  await page.getByRole("tab", { name: /Tables/ }).click();
  await expect(page.getByTestId("table-card")).toHaveCount(29);
  const pages = doc.file.pageCount as number;
  const away = tablePage === pages ? 1 : pages;              // first scroll somewhere else
  await page.getByRole("button", { name: `Go to page ${away}`, exact: true }).click();
  await expect(page.getByTestId("current-page")).toContainText(`Page ${away} /`);
  await page.getByTestId("table-card").first().getByRole("button", { name: "Go to page" }).click();
  await expect(page.getByTestId("current-page")).toContainText(`Page ${tablePage} /`);
});

test("Download zip holds document.md", async ({ page }) => {
  await page.goto(`/jobs/${sampleJob}`);
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("link", { name: "Download zip" }).click(),
  ]);
  const file = await download.path();
  expect(fs.readFileSync(file!).includes("document.md")).toBeTruthy();
});

test("Cancel from the UI, then Retry", async ({ page, request }) => {
  await startRun(page, [EMBEDDED]);
  await expect(page.getByTestId("job-status")).toHaveText("Running", { timeout: 60_000 });
  const first = jobId(page);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("dialog")).toContainText("Files from finished stages are kept.");
  await page.getByRole("button", { name: "Cancel extraction" }).click();
  const busy = page.getByRole("button", { name: "Cancelling…" });
  await expect(busy).toBeVisible();
  await expect(busy).toBeDisabled();
  await expect(page.getByTestId("job-status")).toHaveText("Cancelled", { timeout: 60_000 });
  await page.getByRole("button", { name: "Retry", exact: true }).click();
  await expect(page).not.toHaveURL(new RegExp(first));
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  await cancelAll(request);
});

test("Cancel a queued job: cancelled at once", async ({ page, request }) => {
  await startRun(page, [EMBEDDED, EMBEDDED]);
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  const queued = (await (await request.get("/api/jobs")).json()).find((j: any) => j.status === "queued");
  expect(queued).toBeTruthy();
  await page.goto(`/jobs/${queued.id}`);
  await expect(page.getByTestId("job-status")).toHaveText("Queued");
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("button", { name: "Cancel extraction" }).click();
  await expect(page.getByTestId("job-status")).toHaveText("Cancelled", { timeout: 5_000 });
  await cancelAll(request);
});

test("Setup panel shows the configured models and no model selector", async ({ page }) => {
  await page.goto("/");
  const models = page.getByTestId("models");
  await expect(models).toBeVisible({ timeout: 60_000 });
  await expect(models).toContainText(/Text model: \S+ · (installed|missing)/);
  await expect(models).toContainText(/Vision model: \S+ · (installed|missing)/);
  // the MinerU tier list (M4) names tiers, not LLMs
  for (const option of await page.locator("select:not([aria-label=\"MinerU tier\"]) option").allTextContents()) {
    expect(option).not.toMatch(/qwen|llama|model/i);
  }
  await expect(models.locator("select, input")).toHaveCount(0);
  await expect(page.getByRole("combobox", { name: /model/i })).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: /model/i })).toHaveCount(0);
});

test("Memory dialog: use the suggested preset, or start anyway", async ({ page, request }) => {
  await fakeMemory(request, 3.0);
  await startRun(page, [EMBEDDED]);
  const dialog = page.getByRole("dialog");
  await expect(dialog).toContainText("About 3 GB is available; Fast needs about 3.5 GB");
  await dialog.getByRole("button", { name: /^Use Fast/ }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  const light = await (await request.get(`/api/jobs/${jobId(page)}`)).json();
  expect(light.preset).toBe("custom");             // Fast with picture OCR off
  expect(light.settings).toMatchObject({ llm: false, vision: false, ocr: false });
  expect(light.forced).toBeFalsy();
  await cancelAll(request);

  await startRun(page, [EMBEDDED]);
  await expect(page.getByRole("dialog")).toBeVisible();
  await page.getByRole("button", { name: "Start anyway" }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  expect((await (await request.get(`/api/jobs/${jobId(page)}`)).json()).forced).toBe(true);
  await cancelAll(request);
});

test("A low-memory event shows the amber banner", async ({ page, request }) => {
  const r = await request.post("/api/jobs", {
    multipart: {
      files: { name: "embedded.pdf", mimeType: "application/pdf", buffer: fs.readFileSync(EMBEDDED) },
      settings: JSON.stringify({ preset: "fast", overrides: { clean_scans: false }, force: true }),
    },
  });
  expect(r.status()).toBe(201);
  const job = (await r.json())[0];
  await page.goto(`/jobs/${job.id}`);
  await expect(page.getByTestId("job-status")).toHaveText("Running", { timeout: 60_000 });
  await fakeMemory(request, 1.2, 0);
  await expect(page.locator(".banner.low")).toContainText("Low memory: 1.2 GB available", { timeout: 15_000 });
  await fakeMemory(request, 16);
  await cancelAll(request);
});

test("Ollama stopped: the page says so and only Fast can be chosen", async ({ page }) => {
  await page.route("**/api/setup", async (route) => {
    const res = await route.fetch();
    const s = await res.json();
    s.ollama = { running: false, models: [], how_to_start: "Start Ollama: run `ollama serve`." };
    s.models.text.installed = s.models.vision.installed = false;
    s.recommended.preset = "fast";
    await route.fulfill({ response: res, json: s });
  });
  await page.goto("/");
  await expect(page.getByTestId("ollama-state")).toHaveText("not running", { timeout: 60_000 });
  await expect(page.getByText("only Fast can be used")).toBeVisible();
  await expect(page.getByRole("radio", { name: /^Fast/ })).toBeEnabled();
  await expect(page.getByRole("radio", { name: /^Standard/ })).toBeDisabled();
  await expect(page.getByRole("radio", { name: /^Full/ })).toBeDisabled();
});

test("MinerU missing: the page shows the install commands and only Docling can be chosen", async ({ page }) => {
  await page.route("**/api/setup*", async (route) => {
    const res = await route.fetch();
    const s = await res.json();
    s.mineru = { installed: false, version: null, models_ok: { basic: false, standard: false },
      install_commands: ["uv venv .mineru --python 3.12", 'uv pip install --python .mineru -U "mineru>=4.0,<5"'] };
    await route.fulfill({ response: res, json: s });
  });
  await page.goto("/");
  await expect(page.getByTestId("mineru-install")).toContainText("uv venv .mineru --python 3.12", { timeout: 60_000 });
  await expect(page.getByRole("radio", { name: "Docling" })).toBeChecked();
  await expect(page.getByRole("radio", { name: "MinerU" })).toBeDisabled();
  await expect(page.getByRole("radio", { name: /^Both/ })).toBeDisabled();
});

test("Both: the Compare screen opens and a table's Cells tab shows the legend", async ({ page, request }) => {
  const setup = await (await request.get("/api/setup")).json();
  test.skip(!setup.mineru?.models_ok?.basic, "MinerU with basic models is not installed");
  test.setTimeout(20 * 60_000);
  await page.goto("/");
  await expect(page.getByTestId("models")).toBeVisible({ timeout: 60_000 });
  await page.getByTestId("file-input").setInputFiles([SAMPLE]);
  await page.getByRole("radio", { name: /^Both/ }).check();
  await page.locator(".preset").filter({ has: page.locator("strong", { hasText: /^Fast$/ }) }).click();
  await page.getByRole("button", { name: /^Start/ }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  await expect(page.getByTestId("job-status")).toHaveText("Done", { timeout: 20 * 60_000 });
  await expect(page.getByTestId("tiles-tables")).toContainText("29");
  await expect(page.getByTestId("mineru-tiles-tables")).toBeVisible();
  await page.getByRole("link", { name: "Compare tables" }).click();
  await expect(page.getByTestId("not-proof")).toContainText("not proof that either is correct");
  // M3: both engines' boxes, one colour each; Go to page outlines the match in both
  await expect(page.locator("[data-testid=box][data-kind=docling]").first()).toBeAttached();
  await expect(page.locator("[data-testid=box][data-kind=mineru]").first()).toBeAttached();
  await page.getByTestId("matches").getByRole("button", { name: "Go to page" }).first().click();
  await expect(page.locator("[data-testid=flash-box][data-key^=docling-]").first()).toBeVisible();
  await expect(page.locator("[data-testid=flash-box][data-key^=mineru-]").first()).toBeVisible();
  await page.getByTestId("matches").getByRole("button", { name: "Open" }).first().click();
  await expect(page.getByTestId("legend")).toContainText("differs");
  await expect(page.getByTestId("measures")).toContainText("text-layer check");
});
