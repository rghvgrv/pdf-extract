// 7 (M3) review tools: boxes on the page, the Quality screen and its offline report. One Fast run of
// sample-tables, made through the API, serves every test.
import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";

const SAMPLE = path.join(process.env.E2E_ROOT || path.resolve("../.."), "Doc", "sample-tables.pdf");

test.describe.configure({ mode: "serial" });

let job = "";
let doc: any = null;

test.beforeAll(async ({ request }) => {
  test.setTimeout(15 * 60_000);
  await request.post("/api/test/memory", { data: { available_gb: 16, sustain_s: 20 } });
  const r = await request.post("/api/jobs", { multipart: {
    files: { name: "sample-tables.pdf", mimeType: "application/pdf", buffer: fs.readFileSync(SAMPLE) },
    settings: JSON.stringify({ preset: "fast", overrides: {}, force: false }),
  } });
  expect(r.ok()).toBeTruthy();
  job = (await r.json())[0].id;
  await expect.poll(async () => (await (await request.get(`/api/jobs/${job}`)).json()).status,
    { timeout: 15 * 60_000, intervals: [2000] }).toBe("done");
  doc = await (await request.get(`/api/jobs/${job}/document`)).json();
});

test("Go to page on every table outlines a box over the table, scaled from PDF points", async ({ page }, info) => {
  test.setTimeout(5 * 60_000);
  await page.goto(`/jobs/${job}/results`);
  await page.getByRole("tab", { name: /Tables/ }).click();
  const cards = page.getByTestId("table-card");
  await expect(cards).toHaveCount(29);
  const shots = new Set([1, 5, 12, 20, 29]);           // saved for the check by eye
  for (const t of doc.tables) {
    const part = t.parts[0];
    await cards.nth(t.tableNumber - 1).getByRole("button", { name: "Go to page" }).click();
    const flash = page.locator(`[data-testid=flash-box][data-key="table-${t.tableNumber}-0"]`);
    await expect(flash).toBeVisible();
    const canvas = await page.locator(`.page-box[data-page="${part.page}"] canvas`).boundingBox();
    const box = await flash.boundingBox();
    const k = canvas!.width / doc.file.pageSizes[0].widthPt;
    const [x0, y0, x1, y1] = part.bbox;
    expect(Math.abs(box!.x - (canvas!.x + x0 * k))).toBeLessThan(2);
    expect(Math.abs(box!.y - (canvas!.y + y0 * k))).toBeLessThan(2);
    expect(Math.abs(box!.width - (x1 - x0) * k)).toBeLessThan(2);
    expect(Math.abs(box!.height - (y1 - y0) * k)).toBeLessThan(2);
    expect(box!.y).toBeGreaterThanOrEqual(canvas!.y - 1);   // on the page, not off its edge
    expect(box!.y + box!.height).toBeLessThanOrEqual(canvas!.y + canvas!.height + 1);
    if (shots.has(t.tableNumber)) {
      await page.waitForTimeout(300);                          // let the page canvas finish drawing
      await page.locator(".pane").first().screenshot({ path: info.outputPath(`table-${t.tableNumber}.png`) });
    }
  }
  // the outline fades and goes after 3 s
  await expect(page.getByTestId("flash-box")).toHaveCount(0, { timeout: 6000 });
});

test("Show boxes draws every box; clicking a box opens its card", async ({ page }) => {
  await page.goto(`/jobs/${job}/results`);
  await page.getByLabel("Show boxes").check();
  const parts = doc.tables.reduce((n: number, t: any) => n + t.parts.length, 0);
  await expect(page.locator("[data-testid=box][data-kind=table]")).toHaveCount(parts);
  const t = doc.tables[6];
  await page.getByRole("button", { name: `Go to page ${t.parts[0].page}`, exact: true }).click();
  await page.locator(`[data-testid=box][data-key="table-${t.tableNumber}-0"]`).click();
  await expect(page.getByRole("tab", { name: /Tables/ })).toHaveAttribute("aria-selected", "true");
  await expect(page.locator(`#card-table-${t.tableNumber}`)).toHaveClass(/focus/);
  await expect(page.locator(`#card-table-${t.tableNumber}`)).toBeInViewport();
});

test("Merged cells are shown as approximate, never exact", async ({ page }) => {
  await page.goto(`/jobs/${job}/results`);
  await page.getByRole("tab", { name: /Tables/ }).click();
  const badges = page.getByTestId("span-badge");
  await expect(badges.first()).toBeVisible();
  await expect(badges.first()).toContainText("approximate positions");
  await expect(page.locator("td.span-approx").first()).toHaveAttribute("title", /approximate/);
});

test("Summary first: counts, and the to-check list opens the table and its page", async ({ page }) => {
  await page.goto(`/jobs/${job}/results`);
  await expect(page.getByRole("tab", { name: "Summary" })).toHaveAttribute("aria-selected", "true");
  const line = page.getByTestId("summary-line");
  await expect(line).toContainText(`${doc.tables.length} tables`);
  await expect(line).toContainText(`${doc.charts.length} charts`);
  expect(doc.quality.toCheck).toEqual([]);                 // sample-tables: nothing to check
  await expect(page.getByText("Nothing needs a look.")).toBeVisible();

  // the same run with one table to check, and table 1 read as a form's fields
  const t = doc.tables[4];
  await page.route(`**/api/jobs/${job}/document`, (route) => route.fulfill({ json: {
    ...doc, quality: { ...doc.quality, toCheck: [{ what: `table ${t.tableNumber} (page ${t.pages})`, why: "a test" }] },
    tables: doc.tables.map((x: any, i: number) => (i === 0 ? { ...x, layout: "key-value" } : x)),
  } }));
  await page.route(`**/api/jobs/${job}/files/${doc.tables[0].json}`, (route) => route.fulfill({ json: {
    columns: ["Field", "Value"], data: [{ Field: "Name", Value: "Jane Q Sample" }, { Field: "Grade", Value: "B2" }],
  } }));
  await page.reload();
  await expect(page.getByTestId("summary-line")).toContainText("1 needs a look");
  await page.getByTestId("summary-to-check").getByRole("button", { name: `table ${t.tableNumber}` }).click();
  await expect(page.getByRole("tab", { name: /Tables/ })).toHaveAttribute("aria-selected", "true");
  await expect(page.locator(`#card-table-${t.tableNumber}`)).toBeInViewport();
  await expect(page.locator(`[data-testid=flash-box][data-key="table-${t.tableNumber}-0"]`)).toBeVisible();
  const real = doc.tables.filter((x: any) => x.layout === "key-value").length;      // sample-tables has its own
  await expect(page.getByTestId("field-list")).toHaveCount(real + 1);
  const fields = page.locator(`#card-table-${doc.tables[0].tableNumber}`).getByTestId("field-list");
  await expect(fields.locator("dt")).toHaveText(["Name", "Grade"]);
  await expect(fields.locator("dd")).toHaveText(["Jane Q Sample", "B2"]);
});

test("Quality numbers on screen match document.json exactly", async ({ page }) => {
  const q = doc.quality;
  await page.goto(`/jobs/${job}/quality`);
  await expect(page.getByTestId("q-text")).toHaveText(`${q.textRetention} %`);
  await expect(page.getByTestId("q-check")).toHaveText(String(q.toCheck.length));
  const low = doc.tables.filter((t: any) => t.confidence === "low").length;
  await expect(page.getByTestId("q-low")).toHaveText(String(low));
  const count = (c: string) => doc.tables.filter((t: any) => t.confidence === c).length;
  await expect(page.getByTestId("q-conf")).toHaveText(`high ${count("high")} · medium ${count("medium")} · low ${count("low")}`);
  for (const p of q.pages) {
    await expect(page.getByTestId(`bar-${p.page}`)).toHaveAttribute("aria-label",
      `Page ${p.page}: ${p.retention == null ? "-" : `${p.retention} %`}`);
  }
  await page.getByTestId(`bar-${q.pages.length}`).click();
  await expect(page.getByTestId("current-page")).toContainText(`Page ${q.pages.length} /`);
});

test("The Analysis tab shows the title, type, date and one-sentence summary", async ({ page }) => {
  const analysis = { documentTitle: "Pay slip March", documentType: "payslip", issuer: "Acme Ltd", documentDate: "31/03/2026",
    shortSummary: "Pay of one employee for March.", keyFacts: [{ field: "Net pay", value: "1,250.00", pages: [1] }] };
  await page.route(`**/api/jobs/${job}/files/analysis.json`, (route) => route.fulfill({ json: analysis }));
  await page.goto(`/jobs/${job}/results`);
  await page.getByRole("tab", { name: "Analysis" }).click();
  await expect(page.getByRole("heading", { name: "Pay slip March" })).toBeVisible();
  await expect(page.getByText("payslip · Acme Ltd · 31/03/2026")).toBeVisible();
  await expect(page.getByText("Pay of one employee for March.")).toBeVisible();
  await expect(page.getByRole("cell", { name: "1,250.00" })).toBeVisible();
});

test("The AI score is shown with what the PDF does not confirm, and only when there is AI output", async ({ page }) => {
  await page.goto(`/jobs/${job}/quality`);
  await expect(page.getByTestId("q-text")).toBeVisible();
  await expect(page.getByTestId("q-ai")).toHaveCount(0);                       // a quick run: no AI
  await page.route(`**/api/jobs/${job}/document`, (route) => route.fulfill({ json: { ...doc,
    keyFacts: [{ field: "Phone", value: "Pune", foundInText: true, problem: "value in the PDF, but not beside this label" }],
    quality: { ...doc.quality, keyFactsFoundInText: 100, aiScore: { score: 75, checked: 4, confirmed: 3,
      summary: { checked: 3, confirmed: 3, notConfirmed: [] }, keyFacts: { checked: 1, confirmed: 0, notConfirmed: ["Phone: Pune"] } } } } }));
  await page.reload();
  await expect(page.getByTestId("q-ai")).toHaveText("75 %");
  await expect(page.getByTestId("ai-score").locator("tbody tr")).toHaveText(["Summary3 of 3-", "Key facts0 of 1Phone: Pune"]);
  await expect(page.getByRole("cell", { name: "value in the PDF, but not beside this label" })).toBeVisible();
  await expect(page.getByTestId("facts-head")).toHaveText(
    "Key facts (100 % of the values found in the PDF, 0 of 1 confirmed with their label)");
});

test("Pages are highlighted below the threshold stored with the run", async ({ page }) => {
  const [first, second, ...rest] = doc.quality.pages;
  let stored: number | undefined;
  await page.route(`**/api/jobs/${job}/document`, (route) => route.fulfill({ json: { ...doc, quality: { ...doc.quality,
    pageCheckRetention: stored, pages: [{ ...first, retention: 92 }, { ...second, retention: 80 }, ...rest] } } }));
  const low = page.locator(".bar-col.low");
  await page.goto(`/jobs/${job}/quality`);                 // an older run without the field: 90
  await expect(page.getByText("Pages under 90 %")).toBeVisible();
  await expect(low).toHaveCount(1);
  stored = 95;
  await page.reload();
  await expect(page.getByText("Pages under 95 %")).toBeVisible();
  await expect(low).toHaveCount(2);
});

test("The downloaded report is one self-contained file that opens offline", async ({ page, browser }) => {
  await page.goto(`/jobs/${job}/quality`);
  const [download] = await Promise.all([page.waitForEvent("download"),
    page.getByRole("button", { name: "Download report" }).click()]);
  expect(download.suggestedFilename()).toBe("sample-tables_quality.html");
  const file = test.info().outputPath("report.html");
  await download.saveAs(file);
  const html = fs.readFileSync(file, "utf-8");
  expect(html).not.toMatch(/<script|<link|src=|https?:\/\//i);
  const offline = await browser.newContext({ offline: true });
  const p = await offline.newPage();
  await p.goto(pathToFileURL(file).href);
  await expect(p.locator("h1")).toContainText("sample-tables.pdf");
  await expect(p.locator(".tile").first()).toContainText(`${doc.quality.textRetention} %`);
  await expect(p.locator("table").first().locator("tr")).toHaveCount(doc.quality.pages.length + 1);
  await offline.close();
});

test("Rebuild tab: per-page scores, the rebuilt PDF, differences and the download", async ({ page, request }) => {
  const rb = await (await request.get(`/api/jobs/${job}/files/rebuild.json`)).json();
  expect(rb.pages).toHaveLength(11);
  await page.goto(`/jobs/${job}/results`);
  await page.getByRole("tab", { name: "Rebuild" }).click();
  await expect(page.getByTestId("rebuild-score")).toHaveText(`${rb.score} % of the words in place`);
  await expect(page.getByTestId("rebuild-pages").locator("tbody tr")).toHaveCount(11);
  await expect(page.locator(".rebuilt-view canvas").first()).toBeVisible();
  await page.getByLabel("Show differences").check();
  await expect(page.getByTestId("diff-image")).toHaveCount(11);
  await expect(page.getByTestId("diff-image").first()).toHaveJSProperty("complete", true);
  const link = page.getByRole("link", { name: "Download rebuilt.pdf" });
  expect(await link.getAttribute("href")).toBe(`/api/jobs/${job}/files/rebuilt.pdf`);
  const pdf = await request.get(`/api/jobs/${job}/files/rebuilt.pdf`);
  expect(pdf.ok()).toBeTruthy();
  expect((await pdf.body()).subarray(0, 5).toString()).toBe("%PDF-");
  const zip = await request.get(`/api/jobs/${job}/export.zip`);
  const names = (await zip.body()).toString("latin1");
  expect(names).toContain("rebuilt.pdf");
  expect(names).toContain("rebuild.json");
});
