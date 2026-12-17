// 6.4 end-to-end tests: the built UI served by the app, the real worker, the Quick (no AI) preset.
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

const esc = (t: string) => t.replace(/[()+]/g, "\\$&");

async function openSetup(page: Page) {
  await page.goto("/");
  await page.getByText("More options").click();
  await expect(page.getByTestId("models")).toBeVisible({ timeout: 60_000 });
}

async function startRun(page: Page, files: string[], preset = "Quick (no AI)") {
  await openSetup(page);
  await page.getByTestId("file-input").setInputFiles(files);
  await page.locator(".preset").filter({ has: page.locator("strong", { hasText: new RegExp(`^${esc(preset)}$`) }) }).click();
  await page.getByRole("button", { name: /^Extract/ }).click();
}

const jobId = (page: Page) => page.url().split("/jobs/")[1].split("/")[0];

test.beforeEach(async ({ request }) => {
  await fakeMemory(request, 16);
});

let sampleJob = "";

test("Quick run of sample-tables reaches 100 % with 29 tables", async ({ page }) => {
  test.setTimeout(15 * 60_000);
  await startRun(page, [SAMPLE]);
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  sampleJob = jobId(page);
  await expect(page.getByTestId("progress-label")).toContainText("100 %", { timeout: 15 * 60_000 });
  await expect(page.getByTestId("tiles-tables")).toContainText("29");
  await expect(page.getByTestId("job-status")).toHaveText("Done");
  await expect(page.getByTestId("progress-label")).not.toContainText(/stage|step \d/i);   // plain words only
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

test("The same PDF again: the earlier result is shown with Run again, which runs it fresh", async ({ page }) => {
  test.setTimeout(15 * 60_000);
  await startRun(page, [SAMPLE]);
  await expect(page).toHaveURL(new RegExp(`/jobs/${sampleJob}$`));          // the finished job, not a new one
  const notice = page.getByTestId("reused-notice");
  await expect(notice).toContainText("This PDF was already processed with these settings on");
  await notice.getByRole("button", { name: "Run again" }).click();
  await expect(page).not.toHaveURL(new RegExp(sampleJob));
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  await expect(page.getByTestId("reused-notice")).toHaveCount(0);
  await expect(page.getByTestId("job-status")).toHaveText("Done", { timeout: 15 * 60_000 });
  await expect(page.getByTestId("tiles-tables")).toContainText("29");
  // every finished run has Run again, on its run page and its results page
  await expect(page.getByRole("button", { name: "Run again" })).toBeVisible();
  await page.goto(`/jobs/${sampleJob}/results`);
  await expect(page.getByRole("button", { name: "Run again" })).toBeVisible();
});

test("Cancel from the UI, then Retry", async ({ page, request }) => {
  await startRun(page, [EMBEDDED]);
  await expect(page.getByTestId("job-status")).toHaveText("Running", { timeout: 60_000 });
  const first = jobId(page);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("dialog")).toContainText("Files from finished steps are kept.");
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
  await expect(page.getByTestId("job-status")).toHaveText("Waiting");
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await page.getByRole("button", { name: "Cancel extraction" }).click();
  await expect(page.getByTestId("job-status")).toHaveText("Cancelled", { timeout: 5_000 });
  await cancelAll(request);
});

test("Setup panel shows the configured models and no model selector", async ({ page }) => {
  await openSetup(page);
  const models = page.getByTestId("models");
  await expect(models).toContainText(/Text model: \S+ · (installed|missing)/);
  await expect(models).toContainText(/Vision model: \S+ · (installed|missing)/);
  for (const option of await page.locator("select option").allTextContents()) {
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
  await expect(dialog).toContainText("About 3 GB is free; Quick (no AI) needs about 3.5 GB");
  await dialog.getByRole("button", { name: /^Use Quick \(no AI\) without/ }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  const light = await (await request.get(`/api/jobs/${jobId(page)}`)).json();
  expect(light.preset).toBe("custom");             // Quick with picture OCR off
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
  await expect(page.locator(".banner.low")).toContainText("Low memory: 1.2 GB free", { timeout: 15_000 });
  await fakeMemory(request, 16);
  await cancelAll(request);
});

test("Ollama stopped: the page says so and only Quick (no AI) can be chosen", async ({ page }) => {
  await page.route("**/api/setup", async (route) => {
    const res = await route.fetch();
    const s = await res.json();
    s.ollama = { running: false, models: [], how_to_start: "Start Ollama: run `ollama serve`." };
    s.models.text.installed = s.models.vision.installed = false;
    s.recommended.preset = "fast";
    await route.fulfill({ response: res, json: s });
  });
  await openSetup(page);
  await expect(page.getByTestId("ollama-state")).toHaveText("not running", { timeout: 60_000 });
  await expect(page.getByText("only Quick (no AI) can be used")).toBeVisible();
  await expect(page.getByRole("radio", { name: /^Quick \(no AI\)/ })).toBeEnabled();
  await expect(page.getByRole("radio", { name: /^With summary/ })).toBeDisabled();
  await expect(page.getByRole("radio", { name: /^Full \(AI/ })).toBeDisabled();
});
