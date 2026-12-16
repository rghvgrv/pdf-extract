# PDF Extract UI build plan

Dec 16, 2026 · @Gaurav

Build a local web UI for [pdf-extract](https://github.com/rghvgrv/pdf-extract) in four milestones. This spec is written for the implementer: work top to bottom, and finish each milestone's **Done when** checks before starting the next.

**Status: revision 3, review decisions applied (11).** Revision 2 added model names from Python config (4.4), a memory-aware worker (5.2, 5.7), reliable cancellation (4.1, 5.8, 6.2) and multi-level table comparison (8.6). Revision 3 records the review answers and adds the M0 preflight (1.1). Implementation starts with M0 and stops if any preflight check fails.

## 1. Rules for the implementer

**Read first:** `README.md`, `arch/README.md`, `arch/llm-usage.md`, `pdf_extract/pipeline.py`, `pdf_extract/runlog.py`, `pdf_extract/config.py`, `pdf_extract/llm.py`, `pdf_extract/models.py`, `extract_pdfs.py`.

**Order:** M0 → M1 → M2 → M4 → M3, as decided in review: MinerU and comparison (M4) come before the review tools (M3). M5 is not part of this build. Commit after each milestone with its Done when checks passing.

**Hard rules**

1. Do not change extraction behaviour or accuracy. With the same settings, `document.json` must be identical before and after your changes, except `processing` timings and the metadata fields M1 adds (`bbox`, `parts`, `spans`).
2. Keep the CLI compatible: `extract_pdfs.py` takes the same flags and writes the same output, and `uv run python test_extract_pdfs.py` prints `all checks passed` after every milestone.
3. Every new parameter in `pdf_extract` is optional, and its default keeps today's behaviour.
4. Docling stays the default engine. MinerU runs only in its own Python environment (8.1) and is never imported by the app or the worker.
5. Local only: bind to `127.0.0.1`; no network calls except Ollama on localhost; no telemetry, no CDNs.
6. One extraction job runs at a time.
7. Windows and Linux, CPU only. Design for about 16 GB total RAM with possibly under 3 GB available (2.1). Use `pathlib`; start every process with the `spawn` method.
8. Generic: no rule, threshold or test is written for one sample PDF. Every tunable value lives in `pdf_extract/config.py` (pipeline, models) or `ui/config.py` (UI, memory, cancellation, comparison).
9. Add only the dependencies this plan names. Prefer the standard library (`difflib`, `html.parser`, `unicodedata`) over new packages.
10. Comparison and normalization never change extracted values; they work on copies.
11. Where this spec and the code disagree, follow the code and record it in `ui/NOTES.md`.

### 1.1 M0 — Preflight: check the machine, stop on any problem

Run this before writing any code. `tools/preflight.py` (standard library only) runs every check, prints a table of PASS, FAIL or WARN with the version found and the fix, and writes the same table to `ui/NOTES.md` under "Preflight". **If any check is FAIL or WARN, stop: report the failing checks, their output and the suggested fix to the user, and do not start M1 until the user says to go on.**

| # | Check | Command | Pass when | Fix to suggest |
| --- | --- | --- | --- | --- |
| 1 | Python | `python --version` and `uv run python --version` | 3.10 or newer, 64-bit (`struct.calcsize("P") * 8 == 64`); PaddlePaddle needs 64-bit | `uv python install 3.12`, then `uv sync` |
| 2 | uv | `uv --version` | Installed and able to read `uv.lock` | Install uv from its official installer |
| 3 | Project environment | `uv sync --locked` | Exits 0 | Report the error; do not edit `uv.lock` to force it |
| 4 | Baseline tests | `uv run python test_extract_pdfs.py` | Prints `all checks passed` | Stop: the repo fails before any change, so no later result can be trusted |
| 5 | Ollama installed | `ollama --version` | Command found | Install Ollama for Windows or Linux |
| 6 | Ollama running | `GET http://127.0.0.1:11434/api/tags` | Answers within 2 s | Start Ollama (`ollama serve`, or the Ollama app on Windows) |
| 7 | Models | `ollama list` | The models in `pdf_extract/config.py` (`qwen2.5:7b`, `qwen2.5vl:7b`) are listed | `ollama pull <model>` for each missing one |
| 8 | Node.js | `node --version`, `npm --version` | Node 20 or newer, needed from M2 | Install Node.js LTS |
| 9 | Disk | Free space on the repo's drive | At least 20 GB | Free up space |
| 10 | Git | `git status --porcelain`, current branch | Clean working tree, not on the default branch | Commit or stash; create a branch |
| 11 | MinerU (before M4 only) | `.mineru` exists and `mineru version --json` runs | Version 4.x | Install as in 8.1 |

Checks 1 to 10 run in M0; check 11 runs again before M4 starts. Ollama, models and MinerU are optional at run time, but a missing one is still reported and stops the build, because the plan's tests need them; the user decides whether to go on without them.

**Baseline.** When every check passes, run the CLI with `--no-llm --no-vision` on the three test PDFs in `Doc/` and keep the output in `baseline/` (git-ignored). Every "identical `document.json`" check in later milestones compares against this baseline.

**Done when:** all checks PASS (or the user has accepted each WARN or FAIL in writing), the versions are in `ui/NOTES.md`, and `baseline/` holds the three outputs.

## 2. Scope and decisions

The UI wraps the existing pipeline: upload PDFs, pick settings, watch the seven stages run, then review results and quality, and export. Ollama is optional; without it, text, table values and vector charts are unchanged.

| Decision | Value |
| --- | --- |
| Users | One person, on their own machine |
| Platforms | Windows and Linux, CPU only |
| Engine | Docling (default), MinerU 4.x, or Both, chosen per job |
| Backend | FastAPI + Uvicorn, Python |
| Frontend | React 18 + Vite + TypeScript, built to static files served by FastAPI |
| PDF viewer | `pdfjs-dist` |
| Job store | SQLite file |
| LLM | Local Ollama; default models `qwen2.5:7b` (text) and `qwen2.5vl:7b` (vision) |
| Start command | `uv run python -m ui` → http://127.0.0.1:8765 |

**Out of scope:** engines other than Docling and MinerU, editing table cells, multi-user access or login, cloud hosting, page range, comparing two runs with different settings. Both are listed in M5 for later.

### 2.1 Reference machine

The app reads the machine it runs on and picks its settings from that (5.5); nothing below is hard-coded. This laptop is the reference machine: the build is tested on it, and the second table is what the rules in 5.5 must recommend here.

| Item | Target laptop |
| --- | --- |
| OS | Windows 11 Enterprise (10.0.26300) |
| CPU | Intel Core Ultra 5 125U, 12 cores / 14 threads, low-power U-series |
| RAM | 15.5 GB total; about 2.6 GB free in normal use with office apps open |
| GPU | Intel integrated graphics; no NVIDIA, no CUDA |
| Disk | 287 GB free on C: |
| Python, uv, Ollama | Checked by the M0 preflight (1.1) and recorded in ui/NOTES.md: `python --version; uv --version; ollama --version; ollama list` before M1 |

**Expected recommendation on this machine**

| Setting | Expected on this laptop | Rule | Reason |
| --- | --- | --- | --- |
| Engine | Docling | `DEFAULT_ENGINE` in `ui/config.py` | Lighter and faster on CPU |
| Preset | Fast | Heaviest preset whose memory estimate fits the available RAM (5.7) | About 2.6 GB available |
| LLM models | `qwen2.5:7b` and `qwen2.5vl:7b`, shown with installed or missing | `TEXT_MODEL` and `VISION_MODEL` in `pdf_extract/config.py`; not selectable in the UI (4.4) | A developer edits the config for a smaller model |
| MinerU tier | `basic` | `standard` only with an NVIDIA GPU (8.2) | No GPU |
| Worker models | Recycled after each job while less than `REUSE_MIN_FREE_GB` is available afterwards | 5.2 | Gives Python model memory back on this laptop |
| Jobs at once | 1 | Fixed | Memory |

**Memory rules for the build**

- Memory is checked when a job is submitted and again immediately before the worker starts it (5.7).
- The memory estimates in `ui/config.py` are starting values. Calibrate them in M2 from the peaks recorded on this laptop (5.7 diagnostics), and treat them as guidance, never guarantees.
- Ollama models are unloaded after each job that used them; Python model memory is released by recycling the worker process, not by garbage collection (5.2).
- Time estimates and the results log are measured on this laptop, plugged in, with Windows power mode set to Best performance.

## 3. Architecture and file layout

Two processes: the FastAPI app and one worker process. The worker loads the models once and runs `process_pdf()` one job at a time. The app queues jobs, relays progress to the browser and serves the output files.

*Diagram: One local worker runs the pipeline; the app only queues and reads (local architecture · 3 processes, 3 stores)*

**Data flow**

1. Browser uploads a PDF → app saves it to `ui_data/uploads/<job_id>/`, checks memory and disk (5.7), adds a row to SQLite, and puts the job in the JobManager's own queue. The worker never holds queued jobs, so a queued job can be cancelled at once.
2. When no job is active and the memory gate passes (checked again immediately before dispatch), the JobManager sends one job to the Docling worker process.
3. The worker runs `process_pdf(..., on_event, should_stop)` and sends events plus a heartbeat every few seconds to the app over an output queue.
4. For MinerU or Both jobs, the MinerU part runs in a separate short-lived process (8.3), so Docling's models can be released first when memory is low.
5. A monitor thread in the app samples memory while a job runs (5.7). The app writes events to `ui_data/events/<job_id>.jsonl` and diagnostics to `ui_data/diagnostics/<job_id>.json`, updates the job row, and pushes changes to the browser over Server-Sent Events.
6. When the job ends, the app unloads the Ollama models it used, decides whether to recycle the worker (5.2), and dispatches the next job.

**File layout** (new files unless marked)

```text
pdf_extract/            changed in M1, hooks and metadata only, values unchanged:
                        runlog.py, pipeline.py, config.py (Settings fields), llm.py,
                        images.py, analysis.py, scans.py, tables/extract.py,
                        tables/read.py, tables/meaning.py, tables/merge.py;
                        extract_pdfs.py unchanged
ui/
  __init__.py
  __main__.py           parse --port, start uvicorn on 127.0.0.1
  config.py             every UI tunable: limits, memory, worker, cancel, comparison
  server/
    app.py              FastAPI app, routes, static files from ui/web/dist
    jobs.py             JobManager: queue, job states, dispatch, cancel, recycle
    worker.py           Docling worker process: models, process_pdf, heartbeat
    memory.py           estimates, memory gate, monitor thread, diagnostics
    store.py            SQLite access (jobs table)
    presets.py          Fast / Standard / Full -> Settings
    setup_check.py      machine profile, Ollama and MinerU checks, recommend()
    estimate.py         stage weights and time left
    schemas.py          Pydantic models for the API
  engines/              M4
    mineru_worker.py    short-lived process for the MinerU part
    mineru_runner.py    runs the MinerU CLI; kills its process tree on cancel
    mineru_adapter.py   MinerU output -> this repo's output shape
    compare.py          table matching and comparison
    normalize.py        comparison-only normalization of cell text
  web/                  React + Vite + TypeScript; npm run build -> ui/web/dist
  NOTES.md              spec-vs-code differences, assumptions found while building
tests/
  test_hooks.py         M1
  ui/                   M2 and M4 tests, fixtures in tests/ui/fixtures/
e2e/                    Playwright tests
tools/preflight.py      M0 machine checks (standard library only)
baseline/               M0 reference outputs, git-ignored
ui_data/                runtime, git-ignored: uploads, events, diagnostics, jobs.sqlite
```

MinerU lives in its own virtual environment, `.mineru/`, outside the project's `uv` environment (rule 4).

**`ui/config.py`: every UI tunable, with starting values**

| Name | Default | Used in |
| --- | --- | --- |
| `PORT` | 8765 | 2 |
| `MAX_UPLOAD_MB` | 200 | 5.4 |
| `DEFAULT_ENGINE` | `"docling"` | 5.5 |
| `MEMORY_NEED_GB` | `{"docling": 2.0, "ocr": 1.0, "text_llm": 5.0, "vision_llm": 6.0, "mineru_basic": 2.0, "mineru_standard": 8.0}` | 5.7 |
| `MEMORY_MARGIN_GB` | 0.5 | 5.7 |
| `LOW_MEMORY_GB` / `CRITICAL_MEMORY_GB` | 1.5 / 0.75 | 5.7 |
| `MEMORY_SUSTAIN_S` | 20 | 5.7 |
| `MONITOR_INTERVAL_S` | 2.0 | 5.7 |
| `DISK_MIN_FREE_GB` / `DISK_WARN_GB` | 5 / 20 | 5.7 |
| `WORKER_MAX_JOBS` | 10 | 5.2 |
| `WORKER_RSS_GROWTH_GB` | 1.0 | 5.2 |
| `REUSE_MIN_FREE_GB` | 2.0 | 5.2 |
| `WORKER_IDLE_STOP_MIN` | 10 | 5.2 |
| `HEARTBEAT_INTERVAL_S` / `HEARTBEAT_STALE_S` | 5 / 120 | 5.8 |
| `CANCEL_GRACE_S` | 20 | 5.8 |
| `MINERU_BIN`, `MINERU_TIMEOUT_MIN`, `MINERU_DEFAULT_TIER` | platform default, 60, `"basic"` | 8 |
| `MATCH_WEIGHTS`, `MATCH_MIN`, `MATCH_REVIEW_BAND`, `GROUP_MIN_GAIN`, `CONTINUATION_MIN` | see 8.6 | 8.6 |

The LLM model names are not here: they stay in `pdf_extract/config.py` (4.4). Changing either config file takes effect after restarting the app.

Run output stays where the CLI puts it: `OUTPUT_ROOT/<run_dir>/<Doc_name>/`. The UI uses one run folder per job, `OUTPUT_ROOT / f"ui_{YYYY-mm-dd_HH-MM-SS}_{job_id[:8]}"`. Add `ui_data/` and `ui/web/node_modules/` to `.gitignore`; commit `ui/web/dist` so users need no Node to run the UI.

## 4. M1 — Pipeline hooks

M1 adds progress events, cancel, model choice and box coordinates to `pdf_extract`, without changing any extracted value. Keep M1 in its own commit.

### 4.1 Events from `Run` (`pdf_extract/runlog.py`)

- Change the signature to `Run(title, on_event=None, should_stop=None)`. Console output stays exactly as it is.
- Add `Run.emit(event: dict)`: calls `on_event(event)` if set, and catches and ignores any exception it raises.
- Parse the step number from the title prefix (`"3/7 TABLES"` → 3).
- `should_stop()` returns `None` (go on), `"cancel"` or `"low_memory"`.
- Add `Run.checkpoint(stage_boundary: bool)`: `"cancel"` raises `Cancelled` at any checkpoint; `"low_memory"` raises `LowMemoryStop` only at a stage boundary, so a stage that has started is never cut short for memory.
- At the start of `step()`, call `checkpoint(stage_boundary=True)` before emitting `step_start`.
- Add `Run.progress(done: int, total: int, unit: str)`: emits a `progress` event, then calls `checkpoint(stage_boundary=False)`.
- Define `class Stopped(BaseException)` with subclasses `Cancelled` and `LowMemoryStop` in `runlog.py`. They derive from `BaseException` so the pipeline's existing `except Exception` blocks cannot swallow them and turn a cancel into a warning or a failure. Nothing in `pdf_extract` catches them; the CLI never passes `should_stop`, so it never sees them.

| `type` | Emitted by | Fields |
| --- | --- | --- |
| `run_start` | `Run.__init__` | `title` |
| `step_start` | `step()` on enter | `step`, `title` |
| `step_end` | `step()` on exit | `step`, `title`, `seconds`, `result` |
| `progress` | `Run.progress()` | `step`, `done`, `total`, `unit` |
| `log` | `info()` | `step`, `message` |
| `warning` | `warn()` | `step`, `message` |
| `error` | `error()` | `step`, `message` |

Every event also carries `ts` (Unix seconds, float).

### 4.2 Progress calls

| Stage | File and loop | Call after each item |
| --- | --- | --- |
| 1 Parse (scanned pages) | `scans.py` `prepare_scans()`, `for page in src`, counting scanned pages only | `run.progress(i, len(scanned), "pages")` |
| 3 Tables | `tables/extract.py`, `for number, item in enumerate(docling_items, 1)`; table LLM calls happen inside this loop | `run.progress(number, len(docling_items), "tables")` |
| 4 Images + charts | `images.py` `process_images()`, `for i, item in enumerate(pictures, 1)`; covers PaddleOCR and the vision call per picture | `run.progress(i, len(pictures), "pictures")` |
| 6 Analysis | `analysis.py` `analyse()`: planned calls = `len(parts) + 1` when the part loop runs, else 1 | `run.progress(i, planned, "LLM calls")` after each call |

With the stage starts, this gives a cancellation checkpoint before each stage and after each scanned page, table, picture and LLM call. One Docling conversion, one OCR call or one LLM call cannot be interrupted from Python; forced cancellation covers those (5.8).

Call `run.progress` after the item is done, so `done` counts finished items.

### 4.3 `process_pdf` signature (`pdf_extract/pipeline.py`)

- New signature: `process_pdf(pdf_path, run_dir, settings, models, label="", on_event=None, should_stop=None)`. Pass both to `Run(...)`.
- Let `Cancelled` propagate to the caller. Do not catch it inside the pipeline.

### 4.4 Models from settings

- `TEXT_MODEL = "qwen2.5:7b"` and `VISION_MODEL = "qwen2.5vl:7b"` stay in `pdf_extract/config.py` as the one place to change models. `TABLE_LLM_MODEL` stays defined as `VISION_MODEL` for compatibility.
- Add `text_model: str = TEXT_MODEL` and `vision_model: str = VISION_MODEL` to `Settings`. The CLI and the UI both build `Settings` with these defaults, so they always use the same configured models. There are no CLI flags and no UI selection for models.
- No mutable module state: never assign to `config` attributes at run time. Pass the names down and use them at the Ollama call:
  - `llm.ask_llm_json(prompt, run, model=TEXT_MODEL)`; `analysis.analyse()` passes `settings.text_model`.
  - `llm.ask_vision(image, hint, model=VISION_MODEL)`; `images.process_images()` passes `settings.vision_model`.
  - `tables/meaning.ask_table_meaning(page, grid, run, model=VISION_MODEL)`; `tables/read.read_table()` passes `ctx["settings"].vision_model`, since `ctx` already carries `settings` (the constant when `settings` is `None`).
  - The table-LLM cache key, the table's `llm.model` field, `processing.models` in `document.json` and every error message use the name actually passed.
- Each new `model` parameter defaults to the config constant, so other callers keep working unchanged.
- Ollama host: no code change. The `ollama` client reads `OLLAMA_HOST`; the worker sets it (localhost by default) before importing `pdf_extract`.

### 4.5 Box coordinates in `document.json`

Additions only; no existing field or value changes (rule 1).

- `tables[]`: add `bbox: [x0, y0, x1, y1]` in PDF points on the table's first page, from `t["grid"]["bbox"]`; `null` when missing.
- `tables[]`: add `parts`, one entry per page part: `{page, bbox, rowStart, rowCount}`. Record them in `tables/merge.py` `merge_tables()` before each part is appended; `rowStart` and `rowCount` refer to rows of the final table. When the merge joins a split row or drops a repeated header, count that against the part it came from; when the mapping is uncertain, set `rowStart` and `rowCount` to `null`. A single-page table has one part.
- `table_N.json`: add `spans: [[row, col, rowspan, colspan], ...]` for grid cells with `rowspan > 1` or `colspan > 1` (`Grid.cells` in `tables/grid.py` already holds them), in grid coordinates, plus `gridHeaderRows` (grid rows that became title or header rows) so spans map to columns and data rows. Spans of a merged table's later parts are offset by that part's `rowStart`. Tables with no grid (the "Docling's own reading" fallback in `tables/extract.py`) get `spans: null`, meaning unknown.
- `charts[]` and `images[]`: add `bbox` from the picture item's rectangle (`geometry.item_rect`), in PDF points.
- The viewer scales boxes with the page sizes `document.json` already holds.

### 4.6 Tests: `tests/test_hooks.py`

Add pytest first (uv add --dev pytest). Run `Doc/embedded-images-tables.pdf` and `Doc/sample-tables.pdf` with `Settings(llm=False, vision=False, table_llm="off")`.

- [ ] Events contain `step_start` and `step_end` for steps 1 to 7, in order
- [ ] `progress` events for stage 3 reach `done == total`, and `done` never decreases
- [ ] `should_stop` returning `"cancel"` after step 2's `step_end` raises `Cancelled`, and no `step_start` for step 3 is emitted
- [ ] `"cancel"` during stage 3 is raised at the next table checkpoint
- [ ] `"low_memory"` is ignored by `progress()` and raised as `LowMemoryStop` at the next stage start
- [ ] `Cancelled` raised inside a block with `except Exception` is not swallowed
- [ ] An `on_event` that raises does not stop the run
- [ ] `document.json` matches a run with no hooks, ignoring `processing`, `bbox`, `parts` and `spans`
- [ ] Tables have a `bbox`; a table merged across pages has one `parts` entry per page, and its known `rowCount` values add up to its row count
- [ ] A table with merged cells has `spans`; its CSV and `data` are unchanged
- [ ] With `ollama.chat` patched: `Settings(text_model="t-test", vision_model="v-test")` sends `t-test` for analysis and `v-test` for pictures and table layouts
- [ ] Two runs in one process with different `Settings` each use their own models, and `config.TEXT_MODEL` and `config.VISION_MODEL` are unchanged afterwards
- [ ] `Settings()` defaults equal the config constants; changing `config.TEXT_MODEL` before building `Settings` changes the model sent
- [ ] `Settings(llm=False, vision=False, table_llm="off")` finishes with `OLLAMA_HOST` pointing at a closed port

### Done when

- [ ] `uv run python test_extract_pdfs.py` prints `all checks passed`
- [ ] `uv run pytest tests/test_hooks.py` passes
- [ ] `uv run python evaluate_extraction.py Doc/table_structures_test.pdf <new output folder>` gives the same scores as before M1
- [ ] The CLI with no new flags gives the same console output, apart from timings

## 5. M2 — Backend

M2's backend is a FastAPI app with one worker process, a SQLite job table and a JSON API with a Server-Sent Events stream. New dependencies: `uv add fastapi uvicorn python-multipart psutil` and `uv add --dev httpx`.

### 5.1 Job record (`store.py`, table `jobs`)

| Field | Type | Notes |
| --- | --- | --- |
| `id` | text | `uuid4().hex` |
| `filename`, `sha256` | text | Of the uploaded file |
| `pages`, `scanned_pages` | int | From PyMuPDF at upload; scanned = pages without a text layer, used by the memory estimate |
| `engine` | text | `docling`, `mineru`, `both` |
| `preset` | text | `fast`, `standard`, `full` or `custom` |
| `settings` | JSON | The full `Settings` as a dict, including the model names from config |
| `status` | text | `queued`, `running`, `cancelling`, `cancelled`, `done`, `failed` (5.8) |
| `waiting_reason` | text or null | Why a queued job is held, e.g. "1.2 GB available, needs about 2.5 GB" |
| `forced` | bool | User chose Start anyway |
| `current_step`, `progress`, `eta_seconds` | int, real, int | From events and `estimate.py` |
| `created_at`, `started_at`, `finished_at` | text | ISO 8601 |
| `cancel_requested_at` | text or null | Set once, by the first cancel request |
| `cancel_forced` | bool | The worker was terminated after the grace period |
| `stop_reason` | text or null | `cancel`, `low_memory`, `worker_crash` or `error` |
| `partial` | bool | The output folder holds files from an unfinished run |
| `output_dir`, `mineru_output_dir` | text or null | Folders written by each engine |
| `summary`, `mineru_summary` | JSON or null | Result dicts |
| `diagnostics` | JSON or null | Memory summary (5.7) and worker info (pid, jobs served, recycled) |
| `error` | text or null | Message for `failed` |

On app start, queued jobs stay queued and are dispatched again. A job left `running` becomes `failed` ("app restarted"); one left `cancelling` becomes `cancelled`. Either gets `partial: true` when its output folder holds files.

### 5.2 Worker (`worker.py`, `jobs.py`)

- **Ownership.** The JobManager owns the queue, the job states (5.8) and one Docling worker process. It starts the worker on the first dispatch and sends it one job at a time over a pipe. Queued jobs never sit inside the worker.
- **Worker start.** `spawn` context. The worker sets `OLLAMA_HOST` before importing `pdf_extract`, starts its heartbeat thread (5.8), and loads `Models` lazily for the job's OCR language.
- **Per job.** Build `Settings` from the job, create the run folder, and call `process_pdf(..., on_event=send, should_stop=check)`. `check` reads the shared cancel target and low-memory flag (5.7, 5.8). At the end, send `job_done`, `job_failed` or `job_stopped`, with the summary or error and the stop reason.
- **After each job, in the worker.** Drop references to the job's document and pages, run `gc.collect()`, kill any child processes still alive (`psutil` children), and report the worker's RSS. Garbage collection is not relied on to free native model memory.
- **Reuse or recycle, decided by the JobManager after each job.** Reuse the worker only if all of these hold: jobs served < `WORKER_MAX_JOBS`; RSS minus baseline < `WORKER_RSS_GROWTH_GB` (baseline = RSS after its first job with models loaded); available RAM ≥ `REUSE_MIN_FREE_GB`; the job ended `done`; the next job uses the same OCR language. Otherwise recycle: ask the worker to exit, wait 10 s, then terminate its process tree. A recycled worker is replaced at the next dispatch.
- **Idle.** After `WORKER_IDLE_STOP_MIN` with no job, stop the worker so its models free memory.
- **Both jobs.** After the Docling part, if available RAM is below the MinerU estimate plus margin, recycle the Docling worker before the MinerU part starts (8.3).
- **Crash.** If the worker exits during a job, the job becomes `failed` with "worker stopped unexpectedly (exit code N)", `stop_reason: worker_crash`, and its partial output kept. The queue continues with a new worker. FastAPI is never affected, because the worker is a separate process.
- Queued jobs run in creation order.

**Ollama memory.** Ollama runs as its own server, so its memory is separate from the worker's and is recorded separately (5.7). After a job that used Ollama, the app (not the worker) unloads each model that job used, with `ollama.Client(host).generate(model=name, keep_alive=0)` and a 5 s timeout. Connection errors become a warning in the job log. The app never stops or kills the Ollama server.

### 5.3 Presets (`presets.py`)

| Field | Fast | Standard | Full |
| --- | --- | --- | --- |
| `llm` (summary, key facts) | false | true | true |
| `vision` (pictures, raster charts) | false | false | true |
| `table_llm` | `off` | `off` | `auto` |
| `full_analysis` | true | true | true |
| Other fields | repo defaults | repo defaults | repo defaults |

The request may override any `Settings` field; the preset is then stored as `custom`. Reject `vision=false` with `table_llm` other than `off`, as the CLI does.

### 5.4 API (`app.py`)

| Method and path | Request | Response |
| --- | --- | --- |
| `GET /api/setup` | — | Setup report (5.5) |
| `GET /api/memory` | — | Live memory state (`normal`, `low`, `critical`), available GB, whether the queue is paused (5.7) |
| `GET /api/presets` | — | The three presets as `Settings` dicts, each with its memory estimate |
| `POST /api/jobs` | multipart: `files` (one or more PDFs), `settings` (JSON string: `{"engine": "docling", "preset": "fast", "overrides": {}, "force": false}`) | `201`, list of jobs. `409` with `needs_confirm`, message and `suggested_preset` when the memory or disk estimate does not fit and `force` is false. `507` when free disk is below `DISK_MIN_FREE_GB`; this cannot be forced |
| `GET /api/jobs` | — | All jobs, newest first |
| `GET /api/jobs/{id}` | — | One job |
| `GET /api/jobs/{id}/events` | header `Last-Event-ID` optional | SSE stream (5.6) |
| `POST /api/jobs/{id}/cancel` | — | `202` with the job. Queued → `cancelled` at once; running → `cancelling`; cancelling → unchanged (idempotent). `409` with the current status for `done`, `failed` or `cancelled` |
| `POST /api/jobs/{id}/retry` | optional `{"preset": "fast"}` | `201`, a new job with the same file, engine and settings (or the given preset) |
| `DELETE /api/jobs/{id}` | — | `204`; removes upload, events, diagnostics, output folders and row; `409` while running or cancelling |
| `GET /api/jobs/{id}/diagnostics` | — | Memory and worker diagnostics (5.7) |
| `GET /api/jobs/{id}/pdf` | — | The uploaded PDF |
| `GET /api/jobs/{id}/document` | `?engine=` (8.5) | `document.json` |
| `GET /api/jobs/{id}/files/{path}` | `?engine=` | Any file inside the output folder; `404` if the resolved path leaves it |
| `GET /api/jobs/{id}/export.zip` | — | The output folder(s), diagnostics and `compare.json` as a zip, streamed |
| `GET /` and other paths | — | `ui/web/dist/index.html` and assets (SPA fallback) |

**Upload checks**, each returning `422` with a clear message: file does not start with `%PDF-`; larger than `MAX_UPLOAD_MB` (default 200); password protected (`needs_pass`, message as in the pipeline). A file with the same `sha256` and settings as a `done` job returns that job with `"duplicate_of": <id>` instead of a new run.

### 5.5 System check and recommended settings (`setup_check.py`)

The app checks the machine before it runs anything and picks its settings from what it finds. Hardware is read once at app start; free RAM, disk, Ollama and MinerU are read again when the New run page opens and when Start is pressed.

**What is read**

| Field | How | When |
| --- | --- | --- |
| `os` | `platform.system()`, `platform.release()`, `platform.version()` | App start |
| `cpu_name` | Windows: `Get-CimInstance Win32_Processor` through `powershell -NoProfile -Command`; Linux: `model name` in `/proc/cpuinfo` | App start |
| `cores`, `threads` | `psutil.cpu_count(logical=False)`, `psutil.cpu_count()` | App start |
| `ram_total_gb`, `ram_available_gb` | `psutil.virtual_memory()` | App start, page open, Start |
| `gpus` | Windows: `Win32_VideoController` names; Linux: `lspci` if present | App start |
| `nvidia` | `nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits`; command missing = no NVIDIA GPU | App start |
| `disk_free_gb` | `shutil.disk_usage(OUTPUT_ROOT)` | App start, Start |
| `on_battery` | `psutil.sensors_battery()`; `null` on desktops | Page open, Start |
| `ollama` | `GET {OLLAMA_HOST}/api/tags`, 2 s timeout → running, installed models | Page open, Start |
| `mineru` | See 8.5 | Page open, Start |

Every probe has a 5 s timeout and fails soft: an unreadable field is `"unknown"`, never an error.

**Recommendation rules: `recommend(profile)`**

| Setting | Rule |
| --- | --- |
| Preset | The heaviest preset (Full, then Standard, then Fast) whose configured models are installed and whose memory estimate (5.7) fits the available RAM. Fast is always offered, with a warning when even its estimate does not fit. |
| LLM models | Not chosen here. `TEXT_MODEL` and `VISION_MODEL` from `pdf_extract/config.py` are shown as installed or missing, with pull commands. |
| MinerU tier | **standard** if an NVIDIA GPU with ≥ 8 GB memory, ≥ 16 GB total RAM and the standard estimate fits; else **basic** |
| Engine | `DEFAULT_ENGINE` from `ui/config.py` |
| Warnings | Available RAM below the Fast estimate: "Very little free memory; close other apps." Disk free below `DISK_WARN_GB`. On battery: "Plug in for full speed." |

Each recommended value carries its reasons, for example "2.6 GB free; qwen2.5:7b needs 6 GB".

**API**

- `GET /api/setup` returns `system` (the fields above), `ollama`, `mineru`, `models` (`{"text": {"name", "installed"}, "vision": {...}}`, read from `pdf_extract/config.py`), `estimates` (GB per preset and MinerU tier), `recommended` (`engine`, `preset`, `mineru_tier`), `reasons`, `warnings` and `pull_commands` (`ollama pull <model>` for each missing model; the UI never pulls models itself).
- `POST /api/jobs` runs the memory and disk gate (5.7) before accepting a job.

**Tests: `tests/ui/test_system_check.py`** (fake profiles, no real probes)

- [ ] Reference laptop (2.6 GB available, no NVIDIA, both models installed) → Fast with a memory warning; a reason names the Standard estimate
- [ ] Same laptop with 9 GB available → Standard; with 15 GB → Full (starting estimates)
- [ ] Configured text model missing → Standard and Full not recommended, with its `ollama pull` command
- [ ] Changing `TEXT_MODEL` in `pdf_extract/config.py` changes the model name `/api/setup` reports
- [ ] Ollama not running → Fast, with how-to-start text
- [ ] 32 GB total, 20 GB available, NVIDIA with 12 GB, all models → Full, MinerU standard
- [ ] Every probe failing (no PowerShell, no `nvidia-smi`, no `lspci`) → a profile of `"unknown"` fields and no exception

### 5.6 Event stream and estimate

- SSE format: `id: <event index>`, `event: <type>`, `data: <json>`. Types are the M1 events plus `job` (a job row after each change).
- On connect, replay stored events after `Last-Event-ID`, then stream live ones. Send a comment line every 15 s as a keep-alive. Close the stream after the final `job` event.
- `estimate.py`: progress = (sum of finished stage weights + current stage weight × `done/total`) ÷ sum of active weights. Without counts, the current stage contributes 0 until it ends.
- Default weights for stages 1 to 7: `0.35, 0.05, 0.15, 0.20, 0.05, 0.15, 0.05`. Stage 6 has weight 0 when `llm` is false.
- After 3 or more `done` jobs with the same preset, replace the defaults with median seconds per page per stage from their `document.json` `processing.steps`. `eta_seconds` = predicted total for this PDF's pages − elapsed, floored at 0.

The stream also carries `memory` events (state changes between normal, low and critical, with available GB) and `job` rows showing `cancelling` and `waiting_reason`. Heartbeats stay in the backend.

### 5.7 Memory management (`memory.py`)

The app estimates memory before a job, watches it during the job and records it afterwards. Estimates guide decisions; they are never guarantees.

**A. Gate before a job.** Run at submit (`POST /api/jobs`) and again immediately before dispatch.

1. Estimate: `docling` + `ocr` (when `scanned_pages > 0` or picture OCR is on) + `text_llm` (when `llm`) + `vision_llm` (when `vision`) + `MEMORY_MARGIN_GB`. The MinerU part needs `mineru_<tier>` + margin. A Both job needs the larger of its two parts, because they run one after the other with a recycle between them when needed (5.2).
2. Calibrate: once 3 or more jobs with the same engine and preset have finished on this machine, use 1.2 × the highest recorded peak (worker + children + Ollama growth) of the last 5 such jobs.
3. Read available RAM (`psutil.virtual_memory().available`) and free disk on the output drive.
4. At submit: disk below `DISK_MIN_FREE_GB` → `507`. RAM below the estimate and no `force` → `409` with `suggested_preset`: the heaviest lighter preset that fits, or Fast with picture OCR off when nothing fits.
5. At dispatch: if RAM is below the estimate and the job is not forced, keep it queued with a `waiting_reason` and check again every 10 s. The user can choose Start anyway or Cancel. A forced job starts, and its diagnostics record `started_below_estimate`.

**B. Monitoring during a job.** A thread samples every `MONITOR_INTERVAL_S` while a job runs, and not at all while idle:

- available RAM: `psutil.virtual_memory().available`
- worker RSS: `psutil.Process(pid).memory_info().rss`
- child-process RSS: the sum over `children(recursive=True)`, which includes the MinerU process
- Ollama RSS: the sum over processes whose name starts with `ollama`; `"unknown"` when none are found or access is denied

At each `step_start` and `step_end`, the latest sample is attached to that stage. Diagnostics are written at stage boundaries and job end only, to `ui_data/diagnostics/<job_id>.json`, with a summary in the job row:

```json
{"estimate_gb": 3.5, "started_below_estimate": false,
 "available_gb": {"start": 0, "min": 0, "end": 0},
 "worker_rss_gb": {"start": 0, "peak": 0, "end": 0},
 "children_rss_gb_peak": 0, "ollama_rss_gb_peak": 0,
 "stages": [{"engine": "docling", "step": 1, "seconds": 0,
             "available_before": 0, "available_after": 0,
             "worker_rss_before": 0, "worker_rss_after": 0}],
 "memory_states": [{"ts": 0, "state": "low", "available_gb": 0}],
 "worker": {"pid": 0, "jobs_served": 0, "recycled_after": true},
 "samples": 0, "interval_s": 2.0}
```

**C. Memory states**

| State | Condition | Effect |
| --- | --- | --- |
| Normal | Available ≥ `LOW_MEMORY_GB` | None |
| Low | Available < `LOW_MEMORY_GB` for `MEMORY_SUSTAIN_S` | UI banner. No new job is dispatched unless forced; the running job continues |
| Critical | Available < `CRITICAL_MEMORY_GB` for `MEMORY_SUSTAIN_S` while a job runs | The shared low-memory flag is set. The worker raises `LowMemoryStop` at the next stage start; the job becomes `failed` with `stop_reason: low_memory`, outputs and diagnostics kept; the worker is recycled; the queue stays paused |

The state returns to normal after `MEMORY_SUSTAIN_S` at or above `LOW_MEMORY_GB`; the flag clears and the queue resumes. A dip shorter than `MEMORY_SUSTAIN_S` changes nothing, and the app never kills the worker for memory alone. The MinerU part checks the flag before it starts; a running MinerU parse is one stage and is not cut for memory (cancel still works).

**Tests: `tests/ui/test_memory.py`** (fake memory probe unless stated)

- [ ] Available RAM below the estimate → `409` with `suggested_preset`; with `force` → accepted, and diagnostics record `started_below_estimate`
- [ ] Free disk below `DISK_MIN_FREE_GB` → `507`
- [ ] A queued job waits with `waiting_reason` while memory is low, and starts when it recovers
- [ ] A dip shorter than `MEMORY_SUSTAIN_S` → no state change
- [ ] Sustained critical during stage 3 → `failed` with `stop_reason: low_memory` at the next stage start; output folder and diagnostics kept; the next job runs after recovery
- [ ] Real worker: 5 sequential Fast jobs on `Doc/embedded-images-tables.pdf` → worker RSS after job 5 ≤ RSS after job 1 + `WORKER_RSS_GROWTH_GB`, or a recycle happened
- [ ] `WORKER_MAX_JOBS = 2` → the worker pid changes after the second job
- [ ] `REUSE_MIN_FREE_GB` above the fake available RAM → recycle after every job; the new worker's RSS before loading models is below the old worker's
- [ ] Diagnostics hold before and after values for all 7 stages
- [ ] Ollama unload is called for each model a job used (mocked); a connection error only adds a warning
- [ ] Two jobs submitted together never run at the same time

### 5.8 Cancellation and worker health (`jobs.py`, `worker.py`)

Cancel works for queued and running jobs, from the UI and from the API. It stops cooperatively at the next checkpoint (4.1, 4.2), and by force when a blocking operation does not reach one within `CANCEL_GRACE_S`.

**Job states.** Every change goes through one function under a lock, which updates the database row and emits the `job` event together.

| From | Event | To |
| --- | --- | --- |
| `queued` | Cancel request | `cancelled`, removed from the queue at once |
| `queued` | Dispatched | `running` |
| `running` | Cancel request | `cancelling`; `cancel_requested_at` set once |
| `running` | Worker reports done / error / `LowMemoryStop` | `done` / `failed` / `failed` (`stop_reason: low_memory`) |
| `cancelling` | Worker reports `Cancelled` | `cancelled` |
| `cancelling` | Worker reports done, sent before it saw the cancel | `done`; the cancel lost the race and the UI says so |
| `cancelling` | Worker reports an error | `cancelled`, with the error kept in `error` |
| `cancelling` | `CANCEL_GRACE_S` passed since `cancel_requested_at` | `cancelled`, `cancel_forced: true` |
| `running` / `cancelling` | Worker process exits | `failed` (`stop_reason: worker_crash`) / `cancelled` |

`done`, `failed` and `cancelled` are terminal: no event moves a job out of them. A cancel request for a `cancelling` job changes nothing and returns `202`. Every worker message carries its job id; messages for a job that is no longer active are ignored, so a late message can never change another job.

**Cancel target.** A shared `multiprocessing.Array('c', 32)` holds the id of the job to cancel, and a shared `Event` holds the low-memory flag (5.7). The worker's `should_stop()` returns `"cancel"` only when the target equals its current job id, so a cancel can never reach the next job. The JobManager clears the target when a job starts and when it ends.

**Cooperative cancel.** At the next checkpoint the pipeline raises `Cancelled`. The worker kills any child processes, runs `gc.collect()` and reports `job_stopped` with `cancel`. It is never turned into a failure.

**Forced cancel.** A timer thread checks `cancelling` jobs once a second. When `now - cancel_requested_at > CANCEL_GRACE_S`, it terminates the worker's process tree: children first, then the worker, with `terminate()`, a 5 s wait, then `kill()`. It marks the job `cancelled` with `cancel_forced: true` and `partial: true`, keeps the events, diagnostics and partial output, and dispatches the next queued job to a new worker. The grace period runs from the cancel request, never from the last progress event. The MinerU process gets the same treatment (8.3).

**Heartbeat.** A thread in the worker sends `{"type": "heartbeat", "job_id", "ts"}` every `HEARTBEAT_INTERVAL_S`. The JobManager tracks the last heartbeat, the last progress event, `cancel_requested_at` and the worker's process state (`is_alive()`, exit code). No heartbeat for `HEARTBEAT_STALE_S` while the process is alive shows "Worker busy, not responding" in the UI and diagnostics, but does not fail the job, because native code can hold the GIL. Only an exited process counts as a crash. A long stage without progress events, such as Docling's parse, is normal.

**Tests: `tests/ui/test_cancel.py`**

A test-only worker entry, enabled only with the environment variable `PDF_UI_TEST_HOOKS=1`, can run a fake stage that blocks without checkpoints and a fake MinerU binary that starts a child process and sleeps.

- [ ] Cancelling a queued job → `cancelled` at once; it never reaches the worker
- [ ] Cancel during stage 3 of a real Fast run → `cancelled` at the next checkpoint, `cancel_forced: false`
- [ ] Cancel during the blocking fake stage → `cancelled` with `cancel_forced: true` within `CANCEL_GRACE_S` + 10 s; a new worker runs the next queued job to `done`
- [ ] Two cancel requests → one transition; the second returns `202` with `cancelling`
- [ ] Cancel after `done` → `409`, and the status stays `done`
- [ ] Worker sends done right after a cancel request → `done`, not `cancelled`
- [ ] A cancel for job A never stops job B, even when sent just as A ends
- [ ] Cancel during the fake MinerU run → the MinerU process and its child are gone (`psutil.pid_exists` is false)
- [ ] No heartbeat with the process alive → the job keeps running; worker killed from outside → `failed` with `worker_crash`, and the queue continues
- [ ] After a forced cancel, the partial output folder, events file and diagnostics still exist, and earlier finished jobs are unchanged

### 5.9 Tests: `tests/ui/`

Use FastAPI `TestClient`. Mock Ollama with a local stub for the setup check. Use the real worker with the Fast preset on `Doc/embedded-images-tables.pdf`.

- [ ] Upload → job goes `queued` → `running` → `done`; `summary.tables == 1`
- [ ] SSE stream gives `step_start` 1 to 7 and ends with a `job` event in state `done`; reconnect with `Last-Event-ID` gets no duplicates
- [ ] Cancel during a run ends in `cancelled`, and the next queued job then runs
- [ ] Killing the worker mid-job ends in `failed`, and the next job runs
- [ ] Non-PDF, oversize and password-protected uploads get `422`
- [ ] `files/../../x` gets `404`
- [ ] Setup check: Ollama down, a model missing, all present
- [ ] `export.zip` holds `document.md`, `document.json` and `tables/`

### Done when

- [ ] `uv run pytest tests/` passes
- [ ] `uv run python -m ui` starts and listens on `127.0.0.1:8765` only
- [ ] A Fast run of `Doc/table_structures_test.pdf` through the API gives the same `document.json` as the CLI with `--no-llm --no-vision`, apart from `processing`

## 6. M2 — Frontend

The frontend has four routes. Stack: React 18, Vite, TypeScript, `react-router-dom`, `pdfjs-dist`, `react-markdown` + `remark-gfm`; plain CSS with light and dark themes from `prefers-color-scheme`. No UI kit is required. In dev, `npm run dev` proxies `/api` to `127.0.0.1:8765`.

| Route | Screen | Built in |
| --- | --- | --- |
| `/` | New run: setup panel, upload, settings | M2 |
| `/jobs` | History: all jobs with status, preset, pages, time, Delete | M2 |
| `/jobs/:id` | Run: stages, progress bar, then result summary | M2 |
| `/jobs/:id/results` | Results: PDF beside extracted content, export | M2 |
| `/jobs/:id/quality` | Quality report | M3 |

### 6.1 New run (`/`)

- **Setup panel** from `GET /api/setup`: a machine summary line (CPU, RAM total and available, GPU, disk free); "Recommended for this machine" with the engine, preset and MinerU tier and their reasons; then the **configured models**, read-only, e.g. "Text model: qwen2.5:7b · installed" and "Vision model: qwen2.5vl:7b · missing", plus Ollama running and any warnings. A missing model or a stopped Ollama shows a clear warning and the `ollama pull` or start command with a Copy button; Fast stays available. A note says models are changed in `pdf_extract/config.py`. A Recheck button calls the API again.
- **Upload:** drag-and-drop zone plus a file picker, PDFs only, several files allowed. Show each file's name and page count; upload errors (`422`) appear on the file.
- **Engine** (M4): Docling, MinerU or Both, with the MinerU tier beside it.
- **Settings:** three preset cards (Fast, Standard, Full), each with one line on what is on and off and its memory estimate, e.g. "needs about 8.5 GB · 2.6 GB available". The recommended preset is pre-selected. Presets that need a missing model are disabled with the reason; presets that do not fit in memory stay selectable but are marked.
- **Advanced** (collapsed): language, Docling OCR (auto/on/off), scan OCR engine (paddle/docling), scan cleanup, picture OCR, table LLM (auto/always/off). There is no model selection. Changing any field marks the preset as Custom.
- One line under the settings says that the LLM never writes table values or extracted text.
- **Start** posts the job(s) and opens `/jobs/<first id>`.

**Memory dialog.** When `POST /api/jobs` returns `409`, show: "About X GB is available; \<preset> needs about Y GB. Close other apps, or use a lighter preset." Buttons: **Use \<suggested preset>** (primary), **Start anyway**, **Back**. Free disk below the minimum (`507`) shows the message with Back only.

### 6.2 Run (`/jobs/:id`)

*Diagram: Each run shows its seven stages, one progress bar, then a summary (Run screen mock-up · stages, progress bar, result summary)*

- **Header:** file name, page count, engine, preset, and a **Cancel** button for queued and running jobs.
- **Cancel flow:** a confirmation dialog ("Cancel this extraction? Files from finished stages are kept.") → `POST /api/jobs/:id/cancel` → the button changes to **Cancelling…** and is disabled, so no second request is sent, and the running stage shows "stopping". It ends as **Cancelled**, with "Stopped by force after N s" when `cancel_forced` is set. If the job finished first, the screen says "The job finished before it could be cancelled." Logs, warnings and diagnostics stay visible, with **Retry** and **Retry with Fast**.
- **Progress bar:** `job.progress`, labelled "Stage N of 7 · P %". Elapsed time and "about M:SS left" from `eta_seconds`; hide the time-left part when it is null. Use `aria-live="polite"` on the label.
- **Waiting for memory:** a queued job held at dispatch shows "Waiting for memory: X GB available, needs about Y GB" with **Start anyway** and **Cancel**.
- **Memory banner** from `memory` events: amber for low ("Low memory: X GB available. New jobs wait until memory recovers."); red for critical ("Critical memory: the current job will stop at the next stage.").
- **Worker notice:** when the heartbeat is stale, a grey line says "Worker busy, no response for N s. This can be normal during long stages."
- **Stage list:** the stages in order, each in one of these states:

| State | Look | Text on the right |
| --- | --- | --- |
| Waiting | Grey hollow circle | waiting |
| Running | Blue ring, bold name | running, plus "picture 3 of 8" from the latest `progress` event |
| Stopping | Blue ring, dashed | stopping (job is `cancelling`) |
| Done | Green dot | seconds and the `result` text of `step_end`, shortened to one line |
| Skipped | Dashed grey circle | skipped · LLM off (stage 6 when `llm` is false, from the start) |
| Failed | Red dot | the error message |
| Cancelled | Grey dot with a bar | cancelled (the stage that was running) |

- **Warnings:** count and a collapsible list of `warning` and `error` events.
- **Diagnostics** (collapsible, from `/api/jobs/:id/diagnostics`): available RAM at start, minimum and end; worker RSS peak; child-process and Ollama peaks; memory per stage; whether the worker was recycled afterwards.
- **Queue:** other queued jobs below, each with name, status and Cancel.
- **When the job is `done`:** the list stays, and a summary appears with tiles from `job.summary`: tables, charts, images, text kept (%), to check, warnings, time. Buttons: Open results, Download zip.
- **When `failed` or `cancelled`:** show the reason in plain words (cancelled by you, stopped by force, stopped for low memory, worker stopped unexpectedly, or the error), plus Open partial results when `partial` is set, Retry, and Retry with Fast.
- Subscribe with `EventSource` to `/api/jobs/:id/events`; it reconnects by itself and the server replays missed events.

### 6.3 Results (`/jobs/:id/results`)

Two panes side by side, resizable.

- **Left: PDF viewer** (`pdfjs-dist`): continuous scroll, page thumbnails, zoom, current page number. Exposes `goToPage(n)`.
- **Right: tabs**
  - **Markdown:** `document.md` rendered with tables; a toggle for raw text; Copy.
  - **Tables:** one card per entry in `document.json` `tables[]`: "Table N · pages · rows × columns", caption, badges for confidence (high, medium, low), "merged across pages" when `pages` spans more than one page, and "layout checked by LLM" when `llm.status` is set and not "not needed". The grid comes from `tables/table_N.json` (`columns`, `data`). Buttons: Go to page, Download CSV.
  - **Charts:** one card per `charts[]` entry: title, type, page, data grid from `charts/chart_N.json`, "estimated" badge for raster charts, Go to page.
  - **Images:** grid of `images[]` with kind, description and OCR text; click opens the image full size; Go to page.
  - **Analysis:** `analysis.json`: title, type, issuer, date, summary, key facts. Shows "Not available" when the LLM was off or failed.
- **Export menu** in the header: Download zip, and single files `document.md`, `document.json`, `analysis.json`, `table_chunks.jsonl`, and each table and chart CSV.

### 6.4 Tests: `e2e/run.spec.ts` (Playwright)

- [ ] Upload `Doc/sample-tables.pdf`, choose Fast, Start; the progress bar reaches 100 % and the summary shows 29 tables (timeout 15 min)
- [ ] Results → Tables shows 29 cards; Go to page on table 1 scrolls the viewer to its page
- [ ] Download zip gives a file containing `document.md`
- [ ] Cancel from the UI: the dialog appears; after confirming, the button reads Cancelling… and is disabled; the job ends Cancelled within 60 s; Retry creates a new job
- [ ] Cancel on a queued job → Cancelled at once
- [ ] The setup panel shows both configured models as installed or missing, and the page has no model selector
- [ ] With the test memory probe set low (`PDF_UI_TEST_HOOKS=1`), Start shows the memory dialog; Use \<suggested preset> submits that preset; Start anyway submits with `force`
- [ ] A low-memory `memory` event shows the amber banner

### Done when

- [ ] `npm run build` in `ui/web` passes with no TypeScript errors, and the built files are in `ui/web/dist`
- [ ] `npx playwright test` passes
- [ ] With Ollama stopped, the New run page shows it and only Fast can be selected

## 7. M3 — Review tools (built after M4)

M3 makes the results checkable against the page, using the M1 boxes and the pipeline's own `quality` report.

### 7.1 Boxes on the page

- Go to page on a table, chart or image scrolls to its page and draws its `bbox` as an outline over the page canvas, scaled from PDF points with the page size. The outline fades after 3 s.
- A Show boxes toggle on the viewer draws every table, chart and image box on visible pages, colour-coded by kind; clicking a box opens its card in the right pane.

Because M4 is built first, M3 also adds these box outlines to the Compare screen (8.6), one colour per engine.

### 7.2 Quality screen (`/jobs/:id/quality`)

All data comes from `document.json` → `quality`.

- **Headline:** text kept for the whole document (%), number of items to check, number of low-confidence tables.
- **Text kept per page:** a bar per page, sorted by page; pages under 95 % are highlighted; clicking a bar opens that page in the viewer.
- **To check:** the `toCheck` list with `what` and `why`; each item links to its page and, for tables, its card.
- **Tables by confidence:** counts of high, medium and low, and the low ones listed with their `flags`.
- **Key facts:** each fact with found or not found in the text (only when the LLM ran).
- **Scanned pages:** OCR confidence per page, when there are scans.
- **Export:** Download report saves this screen as one self-contained HTML file.

### Done when

- [ ] For `Doc/sample-tables.pdf`, Go to page on every table outlines a box that covers the table on screen (checked by eye on 5 tables, and by a Playwright test that the outline element exists)
- [ ] The quality numbers on screen match `document.json` exactly
- [ ] The downloaded report opens offline in a browser

### M5 — Later, not in this build

- Page range: cut pages with PyMuPDF before the run; warn when the range starts or ends inside a table
- Compare two runs of the same PDF with different settings

## 8. M4 — MinerU engine and comparison

M4, built right after M2, adds MinerU 4.x as a second engine, chosen per job as Docling, MinerU or Both, and a Compare screen for Both jobs. MinerU runs as a separate program in its own environment; Docling's code and output do not change.

**Why MinerU was left out before, and why it is in now.** The repo's `arch/decisions.md` rejected MinerU for its AGPL-3 licence and its GPU preference. Both have changed. MinerU now uses the [MinerU Open Source License](https://github.com/opendatalab/MinerU/blob/master/LICENSE.md), which is Apache 2.0 plus two conditions: a commercial licence above 100 million monthly active users or USD 20 million monthly revenue, and a visible statement that MinerU is used when it powers an online service for third parties. MinerU 4.x's basic tier runs on CPU. Update `arch/decisions.md` with this as part of M4.

### 8.1 Install (manual, documented in the README)

```bash
uv venv .mineru --python 3.12
# activate .mineru, then:
uv pip install -U "mineru>=4.0,<5"
mineru-kit models download --tier basic
mineru-kit models verify --tier basic
```

- MinerU stays out of the project's `uv` environment: it needs Python 3.11+ and brings its own model runtimes, which could change the Docling and PaddleOCR dependencies (rule 1).
- The UI finds it with `--mineru-bin`, defaulting to `.mineru/bin/mineru-kit` on Linux and `.mineru\Scripts\mineru-kit.exe` on Windows.
- After the first working run, pin the exact version in the README, and write it in `ui/NOTES.md` and in every MinerU `document.json`.

### 8.2 Tiers

Tiers and RAM are from the [MinerU README](https://github.com/opendatalab/MinerU).

| Tier | What runs | On CPU | Minimum RAM (ONNX runtime) | In this UI |
| --- | --- | --- | --- | --- |
| `flash` | PDF text only, no models | yes | not stated | Quick preview |
| `basic` | Small models for OCR, formulas, tables | yes | 2 GB | Default |
| `standard` | Basic + a 1.2B document VLM | works, slow | 8 GB | Allowed when 8 GB is free |
| `advanced` | Standard with more compute | works, slow | 8 GB | Allowed when 8 GB is free |

### 8.3 Runner (`ui/engines/mineru_runner.py`)

- Before coding, run `mineru-kit parse --help` and read MinerU's Output Formats reference. Choose the flags that write Markdown, the Content List (V2 if offered, else V1) and the images, with all pages. Write the exact command in `ui/NOTES.md`.
- **Own process.** The MinerU part runs in `ui/engines/mineru_worker.py`, a short-lived `spawn` process started by the JobManager, not inside the Docling worker. The Docling worker can then be recycled first when memory is low (5.2), and everything the MinerU part used is freed when the process exits.
- **CLI call.** `subprocess.Popen([mineru_bin, "parse", pdf, "-o", out_dir, "--tier", tier, <format flags>])`, output to `<run_dir>/<Doc_name>_mineru/raw/`, with `VIRTUAL_ENV` removed from the environment, a `MINERU_TIMEOUT_MIN` timeout, and the same heartbeat thread as the Docling worker. Start it in its own process group (`CREATE_NEW_PROCESS_GROUP` on Windows, `start_new_session=True` on Linux) so the whole tree can be found and stopped.
- **Before launch**, check the low-memory flag (5.7).
- **Cancel.** Poll the cancel target every second; on cancel, terminate the CLI's process tree (`psutil` children, `terminate()`, 5 s, `kill()`) and report `Cancelled`. Forced cancel (5.8) terminates the MinerU process tree in the same way.
- Each stdout and stderr line becomes a `log` event. A non-zero exit or a timeout fails the part with the last 20 stderr lines.
- MinerU stages, emitted in the M1 event format: **1 Parse (MinerU)**, with elapsed time only; **2 Normalize** (adapter); **3 Accuracy check**; and for Both jobs, **4 Compare** (8.6).

### 8.4 Adapter (`ui/engines/mineru_adapter.py`)

The adapter writes MinerU's results in the same folder shape as the Docling pipeline, so the Results, Quality and Export screens work unchanged.

| Output | From | Rule |
| --- | --- | --- |
| `document.md` | MinerU Markdown | Copied; image links rewritten to `images/` |
| `tables/table_N.json` | Content List items of type `table` (HTML body) | Parse the HTML with the standard-library `html.parser`. Keep the original structure as `cells: [{row, col, rowspan, colspan, text, header}]` (`header` from `<th>` or `<thead>`) and `spans` in the M1 format. Build `columns` from the header rows and `data` by expanding spans with the anchor's value, and list the expanded positions in `spanFill`, so the comparer can tell copies from real values. Cell text is kept as written, apart from decoding HTML entities |
| `tables/table_N.csv` | The expanded grid | Same columns and rows as `data` |
| `images/` | MinerU image files | Copied; one `images[]` entry each |
| `document.json` | Built by the adapter | `engine: "mineru"`, `mineruVersion`, `tier`, `tables[]` (with `page`, `pageEnd`, `bbox`, `parts`, `confidence: null`, `flags: []`), `charts: []`, `images[]`, `quality`, `processing` |
| `bbox`, `parts` | Content List `bbox`, `page_idx` | `page = page_idx + 1`. MinerU documents a 0–1000 bbox scale; check it on the installed version, then convert to PDF points with the PyMuPDF page size. A table MinerU itself reports across pages gets one part per page |
| `quality` | Computed | Text kept per page = `pdf_extract.text.word_recall(pymupdf_page_text, mineru_page_text)`, where the MinerU page text joins that page's Content List items; `toCheck` = pages under 95 %; no table confidence |

Docling's table values come from the PDF's text layer; MinerU's come from its models. The UI labels MinerU tables "values read by MinerU models".

### 8.5 Changes to jobs, API and screens

- **Job settings:** `engine` = `docling` (default), `mineru` or `both`; `mineru_tier` = `basic` (default). The job row gets `engine`, `mineru_output_dir` and `mineru_summary`.
- **Both:** one job runs Docling, then MinerU, one after the other (rule 5). The Run screen shows two stage groups; the progress bar splits 50/50 until past runs give real timings.
- **API:** the result endpoints (`document`, `files`, `pdf`) take `?engine=docling|mineru`, defaulting to the job's engine (Docling for Both). New: `GET /api/jobs/{id}/compare` returns `compare.json`. `export.zip` holds both folders and `compare.json`.
- **Setup check:** adds `mineru.installed` (the binary runs `mineru version --json`), `mineru.version`, `mineru.models_ok` per tier (`mineru-kit models verify --tier <tier>` exits 0) and the install commands from 8.1 when missing.
- **New run:** an Engine selector (Docling, MinerU, Both) above the presets, plus a MinerU tier dropdown. MinerU options are disabled, with the install commands shown, when MinerU is missing. Presets still apply to the Docling part.
- **Results:** a Docling | MinerU switch in the header for Both jobs. MinerU results show Markdown, Tables and Images; Charts and Analysis show "Not produced by MinerU".

### 8.6 Table comparison and the Compare screen (`/jobs/:id/compare`, Both jobs only)

`ui/engines/compare.py` compares the two engines' tables once both parts have finished, and writes `compare.json`. It works on copies (rule 10), needs no Ollama, and uses only the standard library (`difflib`, `unicodedata`) plus PyMuPDF for the text-layer check. Every threshold lives in `ui/config.py`.

**Table unit.** Each table becomes a unit with: engine, id, pages, per-page `parts` with `bbox` (4.5, 8.4), column headers and header rows, rows with their original values, `spans` (or `null` when unknown) and its reading-order index on each page (top to bottom, then left to right). A Docling table merged across pages is one unit with several parts.

**Step 1. Detection.** For each engine: total tables, tables per page, and each table's page and box. These feed the document view and the lists of tables found by one engine only.

**Step 2. Continuation hints within each engine.** These are hints only; nothing is merged. Table A on page p and table B on page p+1 are a possible continuation when their score reaches `CONTINUATION_MIN` (default 0.6), from these signals: A ends in the bottom 30 % of its page's text area and B starts in the top 30 %; the column counts are equal, or differ by one with matching headers; the column x-positions, scaled to page width, overlap by at least 0.7; and B's first row repeats A's header, or B has no header-like first row and its column types (number or text) match A's body.

**Step 3. Pair scores.** For each Docling unit and MinerU unit that share a page (or sit on adjacent pages when either is in a continuation chain), compute signals from 0 to 1:

| Signal | How |
| --- | --- |
| Page overlap | Shared pages ÷ all pages of the two units |
| Box overlap | Mean intersection over union of the parts on shared pages |
| Header similarity | Token overlap (Jaccard) of the normalized column headers |
| Content similarity | Multiset overlap of normalized non-empty cell values, numbers compared by value |
| Structure similarity | (smaller ÷ larger row count) × (smaller ÷ larger column count) |
| Reading order | 1 for the same index on the shared page, 0.5 for one apart, else 0 |

Score = weighted sum, with `MATCH_WEIGHTS` defaulting to page 0.1, box 0.2, header 0.2, content 0.3, structure 0.1, order 0.1. A pair is a candidate at `MATCH_MIN` (default 0.45) or more. Content and headers carry most of the weight, so tables whose boxes differ, for example because one engine included the caption, still match.

**Step 4. Groups.** For a unit spanning several pages on one side, build groups on the other side from its continuation chains, and contiguous parts of them, within those pages. Score a group as one table, its rows joined in page order after repeated header rows are removed. A group replaces the best single pair when it scores at least `MATCH_MIN` and beats that pair by `GROUP_MIN_GAIN` (default 0.05). The same works the other way round.

**Step 5. Assignment.** Sort all candidate pairs and groups by score and accept them greedily, skipping any that use a table already taken. Match types: `one_to_one`, `one_to_many` (one Docling table, several MinerU tables: MinerU split it), `many_to_one` (several Docling tables, one MinerU table), plus unmatched tables on each side. A match scoring inside `MATCH_REVIEW_BAND` (default 0.45 to 0.6) is marked "uncertain, check by eye".

**Step 6. Alignment within a match.**

- **Repeated headers:** rows equal to the header rows, in any part after the first, are marked `repeated_header` and left out of the row comparison on both sides; the count is reported.
- **Columns:** map columns by header similarity, then by column content for unnamed or generic headers. Unmapped columns are reported as missing or extra; a mapping out of order is reported as a column shift.
- **Rows:** align with `difflib.SequenceMatcher(autojunk=False)` over row signatures (normalized cells in mapped column order). Inside replaced blocks, pair rows whose cell similarity is at least 0.5. Unpaired rows are missing or extra. A gap at a page boundary of either side is reported as "rows missing between pages p and p+1".

**Step 7. Cells.** Each aligned cell gets the first result that applies:

| Result | Rule |
| --- | --- |
| Equal | Exact string equality |
| Whitespace only | Equal after Unicode NFKC, trimming, collapsing whitespace and joining hyphenated line breaks |
| Number format only | Both parse as numbers with the same value. Ignore thousands separators, currency symbols and a leading +; read (12) as −12 and the Unicode minus as -. A % sign must be on both sides. A value ambiguous between decimal comma and point follows the table's dominant style |
| Different | Anything else |
| Missing / extra | Present on one side only, from missing rows or columns |

**Merged cells.** When both sides have spans, compare the span lists after column mapping and report spans found on one side only. Cells filled by span expansion (`spanFill`) are compared once, as the span's anchor cell. When either side has `spans: null`, merged cells are reported as "unknown for \<engine>".

**Step 8. Structure.** For each match: rows, columns, header rows, column header differences, row header (first column) differences, merged cells, empty cells per side, repeated headers removed, orientation (from the page's rotation; "unknown" when neither engine reports it) and alignment problems (column shift, rows off by one).

**Step 9. Four separate measures, never combined into one accuracy figure.**

| Measure | Meaning |
| --- | --- |
| Engine agreement | Share of compared cells that are equal, whitespace only or number format only |
| Structural similarity | Row, column, header and span agreement from step 8 |
| Content similarity | Multiset overlap of all values |
| Text-layer check | Per engine: share of non-empty cells whose normalized tokens appear in the PDF's own text inside the table's box (PyMuPDF words); "not verifiable" on pages without a text layer |

The screen states: "Agreement between Docling and MinerU is not proof that either is correct." Only the text-layer check is called verification, and only for digital pages.

**`compare.json`**

```json
{"summary": {"docling_tables": 0, "mineru_tables": 0, "matched": 0, "split": 0, "merged": 0,
             "uncertain": 0, "only_docling": 0, "only_mineru": 0},
 "pages": [{"page": 1, "docling_tables": 0, "mineru_tables": 0,
            "docling_text_kept": 0, "mineru_text_kept": 0}],
 "continuations": {"docling": [{"from": "t3", "to": "t4", "score": 0, "signals": {}}], "mineru": []},
 "matches": [{"id": "m1", "type": "one_to_many", "docling": ["t3"], "mineru": ["t5", "t6"],
   "score": 0, "uncertain": false, "signals": {}, "pages": {"docling": "3-4", "mineru": "3-4"},
   "structure": {}, "columns": {"mapping": [[0, 0]], "missing": [], "extra": [], "shifted": false},
   "rows": {"missing_in_mineru": [], "missing_in_docling": [], "repeated_headers": {"docling": 0, "mineru": 1},
            "page_boundary_gaps": []},
   "cells": {"equal": 0, "whitespace": 0, "number_format": 0, "different": 0, "missing": 0, "extra": 0,
             "diffs": [{"docling": [0, 0], "mineru": [0, 0], "kind": "different", "docling_value": "", "mineru_value": ""}]},
   "spans": {"only_docling": [], "only_mineru": [], "unknown": []},
   "measures": {"agreement": 0, "structure": 0, "content": 0,
                "text_layer": {"docling": 0, "mineru": 0, "verifiable": true}}}],
 "unmatched": {"docling": [], "mineru": []}}
```

**Compare screen (`/jobs/:id/compare`, Both jobs only)**

- **Document view:** tables per engine, matched, split, merged, uncertain, only Docling, only MinerU; a strip with each page's table count per engine and text kept; the list of matches with type badge, pages and agreement, each with Go to page.
- **Table view**, with the PDF page beside it showing both engines' boxes in two colours (M3 boxes; page only before M3), and three tabs:
  - **Cells:** Docling and MinerU grids side by side with rows aligned. No mark = equal; light amber = whitespace or number format only; red = different; grey hatching = missing or extra; repeated headers dimmed. A legend explains the colours.
  - **Structure:** rows, columns, headers, row headers, merged cells, empty cells, orientation, column mapping and shifts.
  - **Pages:** page ranges per engine, continuation evidence with its signals and score, repeated headers removed, rows missing at page boundaries, and how the table was split or merged.
- Wording stays neutral: "differs", never "wrong".

### 8.7 Tests

**Adapter** (`tests/ui/test_mineru_adapter.py`, committed fixture, runs without MinerU installed)

- [ ] Run MinerU `basic` once on `Doc/sample-tables.pdf` and commit its raw output under `tests/ui/fixtures/mineru/`; the adapter turns it into the expected folder shape
- [ ] HTML with `rowspan` and `colspan` → `cells` keep the spans, `data` is rectangular, and `spanFill` lists the copied positions
- [ ] bbox conversion: a 0–1000 box maps to PDF points on a known page size

**Comparison** (`tests/ui/test_compare.py`, synthetic tables from `tests/ui/fixtures/compare/make.py`, no PDFs or MinerU needed)

- [ ] Identical tables → `one_to_one`, all cells equal
- [ ] Same table with boxes that barely overlap (one includes the caption) → still matched
- [ ] Docling: one table over pages 3–4. MinerU: two tables, the second repeating the header → `one_to_many`; the repeated header is left out; agreement 100 %
- [ ] A continuation without a repeated header → `one_to_many`, found from column types and position
- [ ] Docling split, MinerU merged → `many_to_one`
- [ ] Two unrelated tables on consecutive pages with the same column count → not grouped
- [ ] A missing row in the middle and one at a page boundary → both reported, the second with its pages
- [ ] An extra column and shifted columns → mapping correct, extra column and shift reported
- [ ] Merged cells on one side only → reported; `spans: null` on one side → "unknown"
- [ ] Numbers: `1,234.50` vs `1234.5` and `(12)` vs `-12` → number format only; `50%` vs `0.5` → different; `1.234,5` in a decimal-comma table vs `1234.5` → number format only
- [ ] Inputs unchanged: table files hash the same before and after comparison
- [ ] Randomized, seeded: 200 tables split at random page boundaries, with and without repeated headers and with random box offsets → the right grouping in at least 95 %, and no exception in any case
- [ ] Runs with Ollama unreachable and imports nothing from `ollama`
- [ ] Text-layer check: a cell changed in the fixture is not found in the PDF text; a page without a text layer reports "not verifiable"

**MinerU integration** (`@pytest.mark.mineru`, skipped when MinerU is missing)

- [ ] A MinerU job on `Doc/embedded-images-tables.pdf` finishes
- [ ] Cancel during the parse removes the MinerU process tree within `CANCEL_GRACE_S`
- [ ] Both on `Doc/sample-tables.pdf` finishes with every table either matched or listed as unmatched
- [ ] Playwright: that Both job opens the Compare screen, and a table's Cells tab shows the colour legend

### Done when

- [ ] `uv run pytest tests/` passes with MinerU installed and without it
- [ ] Docling-only jobs give the same `document.json` as before M4
- [ ] Without MinerU, the New run page shows the install commands and Docling runs normally
- [ ] Comparison handles one-to-one, one-to-many and many-to-one matches, multi-page tables and repeated headers, and never changes a cell value (tests above)
- [ ] The Compare screen separates engine agreement from the text-layer check and shows the "not proof" statement
- [ ] `arch/decisions.md` records the licence change and why MinerU is now included

### MinerU results log

| Case | Engine and tier | Expected | Actual | Run time | Result | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `sample-tables.pdf` | MinerU, basic | Tables found, text kept per page shown |  |  | Not run |  |
| `table_structures_test.pdf` | Both, basic | Compare screen: 23 Docling tables matched or listed |  |  | Not run |  |
| `embedded-images-tables.pdf` | MinerU, standard | Table and image extracted |  |  | Not run |  |
| MinerU not installed | Docling | Install commands shown; Docling run unaffected |  |  | Not run |  |
| Cancel during MinerU parse | MinerU, basic | Process tree gone within 5 s; next job runs |  |  | Not run |  |

## 9. Testing and results

The build is done when every command below passes and the UI reproduces the repo's published results on its three test PDFs.

### 9.1 Test commands

| Level | Command | Added in |
| --- | --- | --- |
| Pipeline regression | `uv run python test_extract_pdfs.py` | exists |
| Accuracy score | `uv run python evaluate_extraction.py Doc/table_structures_test.pdf <output folder>` | exists |
| Pipeline hooks, models, metadata | `uv run pytest tests/test_hooks.py` | M1 (add pytest first: `uv add --dev pytest`) |
| API, worker, system check | `uv run pytest tests/ui -m "not mineru"` | M2 |
| Memory | `uv run pytest tests/ui/test_memory.py` | M2 |
| Cancellation | `uv run pytest tests/ui/test_cancel.py` | M2 |
| MinerU adapter and comparison | `uv run pytest tests/ui/test_mineru_adapter.py tests/ui/test_compare.py` | M4 |
| MinerU integration | `uv run pytest -m mineru` | M4, needs MinerU |
| Frontend build | `cd ui/web && npm run build` | M2 |
| End to end | `cd ui/web && npx playwright test` | M2, extended in M3 and M4 |
| Preflight | uv run python tools/preflight.py | M0, and again before M4 |

### 9.2 Baseline results

These are the repo's published results ([README](https://github.com/rghvgrv/pdf-extract#results-on-the-test-pdfs)). Runs through the UI must match them.

| PDF | Pages | Tables | Table accuracy | Text kept | Charts |
| --- | --- | --- | --- | --- | --- |
| `table_structures_test.pdf` | 11 | 23 / 23 | 23 / 23 structurally correct, 99.76 % of table words | 99.98 % | none in file |
| `sample-tables.pdf` | 11 | 29 | all high confidence | 100 % | no false charts |
| `embedded-images-tables.pdf` | 1 | 1 / 1 | 42 / 42 cells exact | 99.60 % | vector chart exact; raster chart needs the vision model |

Run time on CPU, from `arch/README.md`: 1 to 3 min per 10 pages without Ollama, plus 3 to 12 min per document with the LLM. Target: a UI run takes at most 10 % longer than the CLI on the same machine.

### 9.3 Results log

Fill one row per case before each release, on the target laptop (2.1), plugged in and on Best performance; put the output folder and free RAM at start in Notes.

| Case | Preset | Expected | Actual | Run time | Result | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| `table_structures_test.pdf` | Fast | 23 / 23 tables, text kept 99.98 % |  |  | Not run |  |
| `table_structures_test.pdf` | Full | Same tables as Fast, analysis filled |  |  | Not run |  |
| `sample-tables.pdf` | Standard | 29 tables, all high confidence, text kept 100 % |  |  | Not run |  |
| `embedded-images-tables.pdf` | Full | 42 / 42 cells, raster chart read by the vision model |  |  | Not run |  |
| UI vs CLI output | Fast | `document.json` identical apart from `processing` |  |  | Not run |  |
| Ollama stopped | Fast | Setup panel shows it; run finishes |  |  | Not run |  |
| Cancel during stage 4 | Full | Cancelled within 60 s; next job runs |  |  | Not run |  |
| Password-protected PDF | Fast | `422` with a clear message; worker stays up |  |  | Not run |  |

## 10. Risks

Memory is the main risk: Docling, PaddleOCR and a 7B vision model together can exceed a laptop's RAM.

| Risk | Effect | Handled by |
| --- | --- | --- |
| RAM for models plus Ollama vision | Vision calls fail or the machine swaps | Fast as the default preset on the 15.5 GB target laptop, RAM re-checked at Start, memory gate and monitoring (5.7), Ollama models unloaded and the worker recycled after jobs (5.2), one job at a time |
| Long runs (15 min or more with the LLM) | User thinks it hung | Per-stage progress, counts, time left |
| Cancel waits for the current item | A long LLM call delays cancel | Checkpoints at every stage, scanned page, table, picture and LLM call; forced stop CANCEL\_GRACE\_S after the request (5.8) |
| PaddleOCR slow on CPU (oneDNN off, see README) | Scanned PDFs take long | Shown in time estimate; no change in this build |
| AGPL-3 licence of PyMuPDF | Serving the UI to others brings AGPL duties | Local-only binding; decide licensing before any shared deployment |
| Non-Qwen models | Broken JSON, weaker answers | Qwen stays the default; other models allowed by choice |
| MinerU CLI or output format changes within 4.x | Adapter breaks after an upgrade | Pin the exact version; adapter tests on the committed fixture; record the version in every output |
| MinerU standard and advanced tiers on CPU | Very slow runs; Both doubles the time | Default tier basic; RAM check before standard; time estimate per engine |
| MinerU licence conditions | Attribution needed if the UI is ever offered as an online service | Label MinerU output in the UI; re-check the licence before any shared deployment |
| Memory estimates wrong for some PDFs | A job is held needlessly, or starts and runs short of memory | Calibration from recorded peaks; Start anyway; low-memory stop at stage boundaries (5.7) |
| Table matching wrong on unusual layouts | Misleading comparison | Uncertain band flagged for review; randomized tests; thresholds in ui/config.py; agreement never shown as accuracy (8.6) |

## 11. Assumptions, limitations and open issues

These are known limits of this design. Record any new ones found during the build in `ui/NOTES.md`.

| Area | Assumption or limitation | Handling |
| --- | --- | --- |
| Memory estimates | `MEMORY_NEED_GB` values are starting guesses, not measurements | Calibrated from recorded peaks (5.7); used as guidance only |
| RSS figures | On Windows RSS is the working set and counts shared pages; on Linux shared libraries count in each process | Diagnostics are approximate; compare runs on the same machine only |
| Ollama memory | Found by process names starting with `ollama`; names differ between Ollama versions and access can be denied | Reported as "unknown" when not found |
| Native code | One Docling conversion, OCR call, LLM call or MinerU parse cannot be interrupted from Python, and can hold the GIL so the heartbeat stalls | Forced cancel after `CANCEL_GRACE_S`; only an exited process counts as a crash |
| Low-memory stop | Checked at stage boundaries only | One long stage can still push the machine into swapping |
| Model names | Read from `pdf_extract/config.py`; changes need an app restart | No model selection in the UI, by design |
| Docling spans | Tables from the "Docling's own reading" fallback have no grid | Merged cells reported as "unknown" |
| Multi-page parts | Part row ranges can be uncertain after a joined split row | `rowStart` and `rowCount` are `null`; comparison falls back to content alignment |
| MinerU output | CLI flags, Content List version and bbox scale vary across 4.x | Check on the installed version, pin it, record it in `ui/NOTES.md`; adapter tests on a committed fixture |
| MinerU Python | MinerU needs Python 3.11+; the repo allows 3.10 | Separate `.mineru` environment |
| Number parsing | A value like `1.234` is ambiguous between decimal styles | Follows the table's dominant style; a wrong guess shows as a difference, and no value is ever changed |
| Text-layer check | Needs a text layer | Scanned pages show "not verifiable" |
| Agreement | Both engines can agree and both be wrong | Agreement is never presented as accuracy |
| Orientation | Neither engine may report table rotation | Shown as unknown |
| Probes | `psutil.sensors_battery()` is `None` on desktops; some probes need permissions | Fields become "unknown" |

**Review decisions (16 Dec 2026)**

- Starting memory estimates: accepted until the first measurements on the reference laptop.
- `CANCEL_GRACE_S = 20`: accepted.
- Build order: M4 (MinerU and comparison) before M3 (review tools).
- Python, uv, Ollama and the other tools: checked by the M0 preflight (1.1); the build stops on any problem until the user decides.
