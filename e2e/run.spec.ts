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

async function openSetup(page: Page) {
  await page.goto("/");
  await page.getByText("More options").click();
  await expect(page.getByTestId("models")).toBeVisible({ timeout: 60_000 });
}

// the two model stages of the pipeline builder: select the node, then set its switch
const SWITCHES = { vision: "Images + charts", llm: "Analysis" } as const;
async function setStage(page: Page, key: keyof typeof SWITCHES, on: boolean) {
  await page.getByTestId("stage-" + (key === "vision" ? 4 : 6)).getByRole("button").click();
  const sw = page.getByTestId("stage-detail").getByRole("switch");
  await expect(page.getByTestId("stage-detail").locator("h2")).toHaveText(SWITCHES[key]);
  if ((await sw.getAttribute("aria-checked")) !== String(on)) await sw.click();
  await expect(sw).toHaveAttribute("aria-checked", String(on));
}

// Quick (no AI): both model stages off
async function startRun(page: Page, files: string[]) {
  await openSetup(page);
  await page.getByTestId("file-input").setInputFiles(files);
  for (const k of ["vision", "llm"] as const) await setStage(page, k, false);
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
  for (const step of [1, 2, 3, 4, 5, 7]) await expect(page.getByTestId(`stage-${step}`)).toHaveClass(/done/);
  await expect(page.getByTestId("stage-6")).toHaveClass(/skipped/);                      // no summary in Quick
});

test("Results: 29 table cards, Go to page moves the viewer", async ({ page, request }) => {
  const doc = await (await request.get(`/api/jobs/${sampleJob}/document`)).json();
  const tablePage = parseInt(String(doc.tables[0].pages), 10);
  await page.goto(`/jobs/${sampleJob}/results`);
  // the pipeline strip says what each stage found; its Tables node opens the Tables tab
  await expect(page.getByTestId("stage-3")).toContainText("29 tables");
  await page.getByTestId("stage-3").getByRole("button").click();
  await expect(page.getByRole("tab", { name: /Tables/ })).toHaveAttribute("aria-selected", "true");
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
  // asked in place, not in a popup; Escape and Keep running leave it running
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  const ask = page.getByTestId("confirm-cancel");
  await expect(ask).toContainText("Files from finished steps are kept.");
  await expect(page.locator("dialog")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(ask).toHaveCount(0);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await ask.getByRole("button", { name: "Keep running" }).click();
  await expect(ask).toHaveCount(0);
  await expect(page.getByTestId("job-status")).toHaveText("Running");
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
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
  // (without Ollama this one says "needs the vision model": no model is chosen in it)
  await expect(page.getByRole("combobox", { name: /^(?!AI check of tricky tables).*model/i })).toHaveCount(0);
  await expect(page.getByRole("textbox", { name: /model/i })).toHaveCount(0);
});

test("Not enough memory: said in place; use the suggested preset, or start anyway", async ({ page, request }) => {
  await fakeMemory(request, 3.0);
  await startRun(page, [EMBEDDED]);
  const dialog = page.getByTestId("conflict");
  await expect(page.locator("dialog")).toHaveCount(0);
  await expect(dialog).toBeVisible();
  await expect(page.getByRole("button", { name: /^Extract/ })).toBeDisabled();   // answer the callout first
  await expect(dialog).toContainText("About 3 GB is free; Quick (no AI) needs about 3.5 GB");
  await dialog.getByRole("button", { name: /^Use Quick \(no AI\) without/ }).click();
  await expect(page).toHaveURL(/\/jobs\/[0-9a-f]{32}$/);
  const light = await (await request.get(`/api/jobs/${jobId(page)}`)).json();
  expect(light.preset).toBe("custom");             // Quick with picture OCR off
  expect(light.settings).toMatchObject({ llm: false, vision: false, ocr: false });
  expect(light.forced).toBeFalsy();
  await cancelAll(request);

  await startRun(page, [EMBEDDED]);
  await expect(page.getByTestId("conflict")).toBeVisible();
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

test("Ollama stopped: the page says so and the model stages cannot be switched on", async ({ page }) => {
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
  await expect(page.getByText("Images + charts and Analysis cannot be switched on")).toBeVisible();
  for (const step of [4, 6]) {
    await expect(page.getByTestId(`stage-${step}`)).toContainText("Off");
    await page.getByTestId(`stage-${step}`).getByRole("button").click();
    const sw = page.getByTestId("stage-detail").getByRole("switch");
    await expect(sw).toBeDisabled();
    await expect(sw).toHaveAttribute("aria-checked", "false");
    await expect(page.getByTestId("stage-detail")).toContainText("Not available: needs Ollama, which is not running");
  }
  await expect(page.getByTestId("mode-fast")).toHaveAttribute("aria-pressed", "true");
  for (const preset of ["standard", "full"]) {
    await expect(page.getByTestId(`mode-${preset}`)).toBeDisabled();
    await expect(page.getByTestId(`mode-${preset}`)).toContainText("Off: needs Ollama, which is not running");
  }
  await page.getByTestId("stage-3").getByRole("button").click();
  await expect(page.getByTestId("stage-detail")).toContainText("Always runs");
});

test("Pipeline builder: the model switches pick the preset sent to the server", async ({ page }) => {
  await page.route("**/api/setup", async (route) => {        // Ollama and both models there, whatever this machine has
    const res = await route.fetch();
    const s = await res.json();
    s.ollama = { ...s.ollama, running: true };
    s.models.text.installed = s.models.vision.installed = true;
    s.recommended.preset = "fast";
    await route.fulfill({ response: res, json: s });
  });
  const sent: any[] = [];
  await page.route("**/api/jobs", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    sent.push(JSON.parse(/name="settings"\r\n\r\n([^\r]*)/.exec(route.request().postData() || "")![1]));
    await route.fulfill({ status: 422, json: { detail: "not sent: test" } });
  });
  await openSetup(page);
  const cases: [boolean, boolean, string, object][] = [
    [false, false, "fast", {}], [false, true, "standard", {}], [true, true, "full", {}], [true, false, "fast", { vision: true }]];
  for (const [vision, llm, preset, overrides] of cases) {
    await page.getByTestId("file-input").setInputFiles([EMBEDDED]);
    await setStage(page, "vision", vision);
    await setStage(page, "llm", llm);
    await expect(page.getByTestId("stage-4")).toContainText(vision ? "On" : "Off");
    await expect(page.getByTestId("stage-6")).toContainText(llm ? "On" : "Off");
    await page.getByRole("button", { name: /^Extract/ }).click();
    await expect(page.getByText("not sent: test")).toBeVisible();
    expect(sent.at(-1)).toEqual({ preset, overrides, force: false });
    await page.getByRole("button", { name: /^Remove / }).click();
  }
  for (const preset of ["full", "standard", "fast"]) {       // the mode buttons set both switches at once
    await page.getByTestId("file-input").setInputFiles([EMBEDDED]);
    await page.getByTestId(`mode-${preset}`).click();
    await expect(page.getByTestId(`mode-${preset}`)).toHaveAttribute("aria-pressed", "true");
    await page.getByRole("button", { name: /^Extract/ }).click();
    await expect(page.getByText("not sent: test")).toBeVisible();
    expect(sent.at(-1)).toEqual({ preset, overrides: {}, force: false });
    await page.getByRole("button", { name: /^Remove / }).click();
  }
});

test("Not enough memory with vision alone: asks instead of switching to With summary", async ({ page }) => {
  await page.route("**/api/setup", async (route) => {
    const res = await route.fetch();
    const s = await res.json();
    s.ollama = { ...s.ollama, running: true };
    s.models.text.installed = s.models.vision.installed = true;
    s.recommended.preset = "fast";
    await route.fulfill({ response: res, json: s });
  });
  const sent: any[] = [];
  await page.route("**/api/jobs", async (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    sent.push(JSON.parse(/name="settings"\r\n\r\n([^\r]*)/.exec(route.request().postData() || "")![1]));
    await route.fulfill({ status: 409, json: { detail: { needs_confirm: true, message: "8.5 GB needed",
      estimate_gb: 8.5, available_gb: 8, suggested_preset: "standard", suggested_overrides: {} } } });
  });
  await openSetup(page);
  await page.getByTestId("file-input").setInputFiles([EMBEDDED]);
  await setStage(page, "vision", true);
  await page.getByRole("button", { name: /^Extract/ }).click();
  await expect(page.getByTestId("conflict")).toContainText("this pipeline needs about 8.5 GB");
  expect(sent).toEqual([{ preset: "fast", overrides: { vision: true }, force: false }]);
  await expect(page.getByTestId("conflict").getByRole("button", { name: /^Use / })).toHaveCount(0);
});

test("History: Delete asks in the row, Keep leaves the run, Delete removes it", async ({ page, request }) => {
  const r = await request.post("/api/jobs", {
    multipart: {
      files: { name: "to-delete.pdf", mimeType: "application/pdf", buffer: fs.readFileSync(EMBEDDED) },
      settings: JSON.stringify({ preset: "fast", overrides: { clean_scans: false }, force: true }),
    },
  });
  const job = (await r.json())[0];
  await request.post(`/api/jobs/${job.id}/cancel`);
  await expect.poll(async () => (await (await request.get(`/api/jobs/${job.id}`)).json()).status,
    { timeout: 60_000 }).toBe("cancelled");
  await page.goto("/jobs");
  const row = page.getByRole("row").filter({ has: page.getByRole("link", { name: "to-delete.pdf" }) });
  await row.getByRole("button", { name: "Delete" }).click();
  const ask = page.getByTestId("confirm-delete");
  await expect(ask).toContainText("Delete this run?");
  await expect(page.locator("dialog")).toHaveCount(0);
  await ask.getByRole("button", { name: "Keep" }).click();
  await expect(ask).toHaveCount(0);
  await expect(row).toHaveCount(1);
  await row.getByRole("button", { name: "Delete" }).click();
  await page.getByTestId("confirm-delete").getByRole("button", { name: "Delete" }).click();
  await expect(page.getByRole("link", { name: "to-delete.pdf" })).toHaveCount(0);
});
