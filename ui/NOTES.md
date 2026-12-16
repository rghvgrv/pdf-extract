# UI build notes

## Preflight

Run 2026-12-16 22:10 by `tools/preflight.py` on Windows-10-10.0.26300-SP0.

| # | Check | Result | Found | Fix |
| --- | --- | --- | --- | --- |
| 1 | Python | PASS | python 3.10.11 64bit; uv run python 3.10.11 64-bit | - |
| 2 | uv | PASS | uv 0.13.14 (4cfccfead 2026-12-10 x86_64-pc-windows-msvc); uv lock --check: Resolved 213 packages in 4ms | - |
| 3 | Project environment | PASS | exit 0: Checked 145 packages in 14ms | - |
| 4 | Baseline tests | PASS | exit 0: all checks passed | - |
| 5 | Ollama installed | PASS | ollama version is 0.40.22 | - |
| 6 | Ollama running | PASS | answered, 3 models | - |
| 7 | Models | PASS | found: qwen2.5:7b, qwen2.5vl:7b | - |
| 8 | Node.js | PASS | node v24.15.0; npm 11.12.1 | - |
| 9 | Disk | PASS | 232 GB free on D:\ | - |
| 10 | Git | PASS | clean, on `ui-build` | - |

First run (before the fixes): checks 1 to 9 PASS, check 10 FAIL (untracked `IMPLEMENTATION_PLAN.md` and `tools/`, on default branch `main`). Fixed by creating branch `ui-build` and the M0 commit.

### Findings during M0

- Running `ollama --version` while Ollama is stopped starts the Ollama app and `ollama serve` in the background. The server inherits the caller's stdout handle, so reading the output through a pipe waits until the server exits (the first preflight run hung at check 7). `tools/preflight.py` now captures output to a temporary file. The UI's `setup_check.py` (5.5) must do the same, or use `GET /api/tags` only. Check 6 passed because check 5 had already started the server.
- The project's repository rules forbid one product name in committed files, so the plan's intro now says "written for the implementer" (one phrase changed, nothing else).
- The repo is on Python 3.10.11 (64-bit), which meets the plan's 3.10 minimum.

## Baseline

`extract_pdfs.py Doc --no-llm --no-vision` on 2026-12-16 (run `output/2026-12-16_22-11-10`), copied to `baseline/` (git-ignored). Later "identical `document.json`" checks compare against it.

| PDF | Tables | Charts | Text kept | To check | Time |
| --- | --- | --- | --- | --- | --- |
| embedded-images-tables.pdf | 1 | 1 | 99.66 % | 0 | 76 s |
| sample-tables.pdf | 29 | 0 | 100.0 % | 0 | 86 s |
| table_structures_test.pdf | 23 | 0 | 99.98 % | 1 (table 12, page 4: possible wrapped row) | 189 s |

`evaluate_extraction.py Doc/table_structures_test.pdf baseline/Doc_table_structures_test`: 23/23 tables structurally correct, table content retention 99.76 %, table precision 99.19 %, text retention without page footer 99.98 % (5136/5137).

## M1: pipeline hooks

### Spec vs code (rule 11)

- `test_extract_pdfs.py` replaces `tables.read.ask_table_meaning` with 3-argument lambdas. `read_table` now passes the model as a 4th argument, so those two lambdas take `m=None` too. No assertion changed.
- `Settings.text_model` / `vision_model` use `field(default_factory=lambda: TEXT_MODEL)`, not a plain default. A plain default is fixed when `config.py` is imported, and 4.6 requires that changing `config.TEXT_MODEL` before building `Settings` changes the model sent.
- `processing.settings` in `document.json` now also lists `text_model` and `vision_model`, because it is `asdict(settings)`. That is inside `processing`, which rule 1 exempts.
- Progress for stages 3 and 4 comes from `Run.each(items, unit)`, a generator that works like `enumerate(items, 1)` and calls `run.progress` after each item's loop body. Those loops have many `continue` paths; the generator covers them all without restructuring the loops. Stage 1 (scanned pages) and stage 6 (LLM calls) call `run.progress` directly.
- Picture and chart `bbox` values are computed in `pipeline.py` from the step-2 `pictures` list, which lines up one-to-one with the image entries. `images.py` entries are not changed.
- `parts[]` starts in `extract_tables` (one part per piece) and grows in `merge_tables`. A split row joined to the row above counts for the part above, and rows dropped as repeated headers count for no part, so the known `rowCount` values always add up to the table's row count. The pipeline only ever merges single-page pieces, so `rowStart` / `rowCount` are never uncertain today. The `null` case is not reached.
- `spans` of a later page part: grid row `r` of that part becomes `r - its gridHeaderRows + first part's gridHeaderRows + rowStart`, so every span maps to data rows through the first part's `gridHeaderRows`. Spans in the later part's own header rows are left out, because those rows are not in the merged table. When the merge joins, drops or adds a row for that part, the offset no longer holds, and the table's `spans` becomes `null` (unknown).
- Known limit: `spans` are in grid coordinates. Grid rows and data rows differ wherever wrapped lines were joined, group or note rows removed, or a `Group` column added, so the viewer (M3) must treat spans as approximate there.

### Done when (2026-12-16)

| Check | Result |
| --- | --- |
| `uv run python test_extract_pdfs.py` | PASS: `all checks passed` |
| `uv run pytest tests/test_hooks.py` | PASS: 17 passed in 6 min 35 s |
| `evaluate_extraction.py` on `table_structures_test.pdf` | PASS, same as baseline: 23/23 structurally correct, table content retention 99.76 %, precision 99.19 %, text retention without footer 99.98 % (5136/5137) |
| CLI console, no new flags | PASS: a pre-M1 run (worktree of `ff4a5fa`) and the post-M1 run differ only in timings, model-loading progress bars and log timestamps (190 lines each) |
| Outputs vs `baseline/` (run `output/2026-12-16_22-33-28`) | IDENTICAL for all 3 PDFs: `document.json` ignoring `processing`/`bbox`/`parts`/`spans`; `document.md`, `table_chunks.jsonl`, `analysis.json`, `charts/` and table CSVs byte-identical; table JSON identical apart from the new `spans`, `gridHeaderRows` |

New metadata: embedded-images-tables 1/1 tables and 1/1 charts with `bbox`; sample-tables 29/29 tables with `bbox`, 16 with `spans`; table_structures_test 23/23 with `bbox`, 7 with `spans`, table 17 merged from pages 8 and 9 with parts (rowStart 0, 44 rows) and (rowStart 44, 41 rows) = 85 rows.

## M2 backend

### Spec vs code, decisions (rule 11)

- **Engine:** only `docling` is accepted until M4; `mineru` and `both` get `422`. `mineru` in `/api/setup` is a placeholder (`installed: false`) until M4 adds the probe from 8.5. The 5.8 test "cancel during the fake MinerU run" needs the MinerU runner, so it is a skipped placeholder in `tests/ui/test_cancel.py` until M4.
- **Output folder name:** the pipeline names the output folder after the PDF's parent folder. Uploads live in `ui_data/uploads/<job_id>/`, so a UI run writes `ui_<time>_<id8>/<job_id>_<pdf name>/`. Values are unaffected.
- **`file.filePath`** in `document.json` is the uploaded copy's path. The "same `document.json` as the CLI" check therefore ignores `file.filePath` as well as `processing`.
- **Start anyway:** 5.7 lets the user start a held job, but 5.4 has no route for it. Added `POST /api/jobs/{id}/start` (sets `forced`).
- **Retry** creates the job without the submit gate; the dispatch gate still holds it when memory is short.
- **Disk:** below `DISK_MIN_FREE_GB` → `507`; below `DISK_WARN_GB` → `409 needs_confirm` like memory ("memory or disk estimate does not fit").
- **409 body:** `suggested_preset` plus `suggested_overrides` (`{"ocr": false}` when nothing fits: "Fast with picture OCR off").
- **Models cannot be overridden** in a job request (`text_model`, `vision_model` → `422`), per 4.4.
- **Time left without history:** 5.6 defines `eta_seconds` only from the median of 3+ past runs. Before that, it is extrapolated from progress (`elapsed × (1 − p) / p` once p ≥ 5 %), else `null`.
- **Memory states:** sampled only while a job runs or jobs are queued (not while idle), so a paused queue resumes after memory recovers as soon as a job is waiting.
- **Heartbeat stale** shows as `worker_not_responding: true` on the active job (API and `job` events) and `not_responding_at` in diagnostics. There is no job-row column for it.
- **Ollama unload** runs in the manager before the job's final `job` event, so its warnings reach the event stream. It waits at most 5 s per model.
- **One manager thread** handles worker messages, crash detection, forced cancel, dispatch, memory sampling and idle stop. API calls share its lock, and the SSE stream polls the in-memory event list every 0.25 s.
- **Worker test hook** (`PDF_UI_TEST_HOOKS=1`, request fields `test_block_s`, `test_block_step`): the worker sleeps at that step's start inside the real pipeline, with no checkpoint. So a forced cancel leaves real partial output.
- **Telemetry:** FastAPI ships OpenTelemetry hooks (`fastapi.telemetry`, and `opentelemetry-api` as a dependency). They export nothing unless configured, and the app passes `telemetry={... all False, "auto_configure": False}`, so even OTEL environment variables cannot turn them on (rule 5).
- **Ollama hang:** `setup_check.run` captures command output in a temporary file, not a pipe (M0 finding: `ollama --version` can start a server that inherits the pipe).
- **Spawned worker:** the spawn method re-imports the parent's main module. Any script that creates the app must keep it under `if __name__ == "__main__":`. `ui/__main__.py` does.
- **Cancel timing:** Docling's parse (stage 1) has no checkpoint and takes 13 to 160 s on the test PDFs, longer than `CANCEL_GRACE_S` (20 s). A cancel during stage 1 therefore usually ends as a forced cancel, and the next job reloads the models. This is as designed (5.8).

### Measured on the reference laptop

- Fast, `embedded-images-tables.pdf`: worker RSS peak 1.40 GB; Fast, `table_structures_test.pdf`: peak 1.73 GB, end 1.50 GB. Both are well under the Fast estimate of 3.5 GB (`docling` 2.0 + `ocr` 1.0 + margin 0.5), so the starting estimate is conservative. Calibration (5.7 A2) replaces it after 3 runs.
- With about 2.6 GB available in normal use, Fast (3.5 GB) gets `409 needs_confirm` on this laptop until calibrated or forced. That is the gate working as specified.

### Done when (2026-12-17)

| Check | Result |
| --- | --- |
| `uv run pytest tests/` | PASS: 45 passed, 1 skipped (the MinerU cancel placeholder for M4), 25 min 43 s. tests/ui: system check 8, API 5, cancel 6 + 1 skipped, memory 9; tests/test_hooks.py 17 |
| `uv run python -m ui` | PASS: `TCP 127.0.0.1:8765 LISTENING`; `http://127.0.0.1:8765/api/memory` → 200; the LAN address (192.168.x) on port 8765 → connection refused |
| Fast run of `table_structures_test.pdf` through the API vs CLI `--no-llm --no-vision` | PASS: `document.json` identical apart from `processing` and `file.filePath` (upload path); 23 tables |
| `uv run python test_extract_pdfs.py` | PASS: `all checks passed` |

## M2 frontend

### Spec vs code, decisions (rule 11)

- **Stack versions:** React 18.3, Vite 8, TypeScript 7, `react-router-dom` 7 (the 6.x line has open high-severity advisories; 7 keeps the same `BrowserRouter`/`Routes` API, and `npm audit` shows 0 vulnerabilities), `pdfjs-dist` 6.5 with its worker bundled from the package (no CDN), `react-markdown` 10 + `remark-gfm` 4.
- **`ui/web/dist` is committed** (section 3), `node_modules/` is not. `python -m ui` serves `dist`, so Node is not needed to run the app.
- **Backend additions for the UI:** `GET /api/limits` (`cancel_grace_s`, `max_upload_mb`, `heartbeat_stale_s`) so the cancel dialog can name the grace period; `GET /api/jobs/:id/files` (output files written so far) for Open partial results when `document.json` is missing; `worker_silent_s` on the job view for the worker notice; `--data-dir` / `--output-root` on `python -m ui` for the e2e server; `.js`/`.mjs` registered as `text/javascript` because Windows can map them to `text/plain` from the registry, which breaks module scripts.
- **Test-only memory probe:** with `PDF_UI_TEST_HOOKS=1`, `POST /api/test/memory {available_gb, sustain_s}` fakes the available-RAM reading (null restores the real one) and the sustain time. It does not exist without the variable.
- **One upload per request:** Start posts each file on its own, so a `422` lands on its own file and a `409` stops at that file. The memory dialog then resubmits the rest with the suggested preset (and `suggested_overrides`) or with `force`.
- **Memory dialog on this laptop:** about 2.6 GB is usually available and Fast is estimated at 3.5 GB until 3 runs calibrate it, so the dialog appears on most starts. It says so, and explains that Start anyway is usually fine because a run short of memory stops at the next stage and keeps its files.
- **Cancel during stage 1:** the dialog adds that reading the PDF cannot be interrupted, and that the worker is stopped by force after `cancel_grace_s` (20 s), so the next run reloads its models.
- **Fast with picture OCR off is stored as preset `custom`** (overrides differ from the preset), so the Run header shows Custom for a Use Fast without picture OCR start.
- **Advanced → Table LLM:** auto/always need the vision model, so they are disabled unless the settings have `vision` on.
- **PDF viewer:** pages render lazily when near the view (IntersectionObserver), thumbnails at 90 px width; zoom starts at fit-to-width. `goToPage(n)` scrolls the page pane.
- **e2e layout:** the tests live in `e2e/` (section 2); `ui/web/playwright.config.ts` points `NODE_PATH` at `ui/web/node_modules` so they resolve `@playwright/test`. The config starts its own server on port 8766 with a fresh data folder under `e2e/.data/` (ignored by git), so the tests never touch `ui_data/`. Run: `cd ui/web && npx playwright test`.
- **Ollama-stopped check** is a Playwright test that rewrites the `/api/setup` answer (Ollama not running, both models missing) instead of stopping the real Ollama.

### Done when (2026-12-17)

| Check | Result |
| --- | --- |
| `npm run build` in `ui/web` | PASS: `tsc -b` with no errors, then `vite build`; `ui/web/dist` holds `index.html`, the app bundle (820 kB, 251 kB gzip), the CSS and the pdf.js worker |
| `npx playwright test` (6.4) | PASS: 9 passed, 2.1 min, one worker: Fast sample-tables → 100 % and 29 tables (1.6 min); Results 29 table cards and Go to page; zip holds `document.md`; UI cancel (dialog, Cancelling… disabled, Cancelled, Retry → new job); queued cancel at once; setup panel models and no model selector; memory dialog Use Fast (stored as `custom`, OCR off, not forced) and Start anyway (`forced`); amber low-memory banner; Ollama stopped |
| Ollama stopped → only Fast selectable | PASS: Playwright test 9 (setup answer rewritten): "not running" shown, the `ollama serve` command with Copy, Fast enabled, Standard and Full disabled |
| `uv run pytest tests/ui` (backend after the UI additions) | PASS: 28 passed, 1 skipped (MinerU cancel placeholder for M4), 17 min 57 s |
| `uv run python test_extract_pdfs.py` | PASS: `all checks passed` |
