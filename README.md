# PDF Extract

Accurate, local PDF extraction: text, tables, charts, images and a short analysis, written as Markdown, JSON, CSV and RAG-ready chunks.

Built on [Docling](https://github.com/docling-project/docling) (layout and reading order), [PyMuPDF](https://pymupdf.readthedocs.io/) (the PDF's own words, lines and drawings), [PaddleOCR](https://github.com/PaddlePaddle/PaddleOCR) (scanned pages and pictures) and [Ollama](https://ollama.com/) (optional local LLMs: `qwen2.5:7b` for analysis, `qwen2.5vl:7b` for pictures). Everything runs on your machine.

## Features

- **Text**: reading order (multi-column too), page headers / footers / page numbers moved out of the body, text watermarks removed, paragraphs split across columns or pages joined, ligatures, soft hyphens and letter-spaced words fixed.
- **Tables**: every value comes from the PDF's own text, not from OCR or a model.
  - Ruled, partly ruled and borderless tables; merged cells; multi-level headers; title rows; field lists; wrapped rows.
  - Tables Docling misses are recovered from ruling lines or from column-aligned text.
  - Two tables side by side are split; tables continuing on the next page are merged.
  - Captions, footnotes and notes kept; superscripts (`cm²`, footnote markers) and math-font minus signs handled.
  - Doubtful tables are flagged for review.
- **Charts drawn as vectors**: data read straight from the drawing, exact to the axis.
  - Line and scatter charts (linear and log axes).
  - Bar charts: grouped, stacked and horizontal.
  - Pie charts: shares from slice areas, names from the legend or slice labels, printed values kept.
  - Several charts inside one picture are separated and titled.
- **Pictures**: saved and classified; PaddleOCR text; description and chart data from the vision model (raster charts); QR / barcodes decoded.
- **Scanned pages**: cleaned (deskew, lighting, noise, rotation) and OCR'd into an invisible text layer.
- **Analysis (LLM)**: title, type, issuer, date, summary, key facts.
- **Accuracy report**: share of the PDF's words found in the output per page, OCR confidence, table confidence, and whether each key fact is really in the text. Anything doubtful is listed under `quality.toCheck`.

## Requirements

- Python 3.10+
- [uv](https://docs.astral.sh/uv/) (or pip)
- Optional: [Ollama](https://ollama.com/) with the two models below, for the summary, key facts, picture descriptions and raster-chart data. Needs about 6 to 10 GB of free RAM. Without it, use `--no-llm --no-vision`: text, tables and vector charts are the same.

## Install

```bash
git clone https://github.com/rghvgrv/pdf-extract.git
cd pdf-extract
uv sync                      # creates .venv with all dependencies

# optional, for the LLM features
ollama pull qwen2.5:7b
ollama pull qwen2.5vl:7b
```

With pip instead of uv:

```bash
pip install docling pymupdf ollama pandas paddleocr paddlepaddle opencv-python-headless
```

Docling downloads its models on the first run (internet needed once).

### Optional: MinerU as a second engine (local UI only)

The local UI (`python -m ui`) can also run [MinerU](https://github.com/opendatalab/MinerU) and compare its tables with Docling's. MinerU stays in its own environment, so the project's dependencies do not change. Tested version: **MinerU 4.4.6** (basic tier, CPU).

```bash
uv venv .mineru --python 3.12
uv pip install --python .mineru "mineru==4.4.6"
.mineru\Scripts\mineru-kit models download --tier basic     # Linux: .mineru/bin/mineru-kit
.mineru\Scripts\mineru-kit models verify --tier basic
```

The UI finds `.mineru\Scripts\mineru-kit.exe` (Linux: `.mineru/bin/mineru-kit`) and runs it locally only: no `--remote`, no telemetry, no update check. MinerU's table values come from its own models, not from the PDF's text layer; the UI says so on every MinerU table.

## Usage

```bash
uv run python extract_pdfs.py report.pdf                  # one file
uv run python extract_pdfs.py Doc                         # every PDF in a folder
uv run python extract_pdfs.py D:\docs -r                  # a folder and its sub-folders
uv run python extract_pdfs.py report.pdf --no-llm --no-vision   # fast, no Ollama
```

With no argument, the script reads the one PDF set in `INPUT_PDF` in `pdf_extract/config.py` as a full path, e.g. `INPUT_PDF = r"D:\docs\report.pdf"` (keep the `r` so the backslashes stay as typed). Set `INPUT_PDF = None` to read every PDF in `Doc/` instead. Output goes to `output/` next to the script, from whatever folder you run it in.

| Option | Meaning |
|---|---|
| `-r`, `--recursive` | also search sub-folders |
| `--lang de` | OCR language (`en`, `de`, `fr`, ...) |
| `--no-llm` | no summary / key facts |
| `--no-vision` | no picture descriptions / raster-chart data |
| `--table-llm auto\|always\|off` | when the vision model may help decide a table's header / title / wrapped rows |
| `--no-ocr` | no PaddleOCR on pictures |
| `--scan-ocr paddle\|docling` | OCR engine for scanned pages |
| `--no-scan-cleanup` | give scans to Docling as they are |
| `--docling-ocr auto\|on\|off` | Docling page OCR (auto = only PDFs with scanned pages) |
| `--fast` | analyse only the first part of long documents |

All tunable values (models, thresholds, chunk size...) are in `pdf_extract/config.py`; the prompts are in `pdf_extract/prompts.py`.

## Web UI

A local web app on top of the same pipeline: upload PDFs, follow each run live, read the results next to the PDF, and compare Docling with MinerU. It listens on `127.0.0.1` only. The built frontend (`ui/web/dist`) is committed, so running it needs no Node.

### Start it

1. Install as above (`uv sync`). Optional: Ollama for the Standard and Full presets, and MinerU for the MinerU and Both engines.
2. Start the server from the repository folder:
   ```bash
   uv run python -m ui                 # or: .venv\Scripts\python.exe -m ui
   ```
3. Open http://127.0.0.1:8765 in a browser.
4. Stop it with Ctrl+C in that terminal.

| Option | Meaning |
|---|---|
| `--port N` | another port (default 8765) |
| `--data-dir PATH` | where jobs, uploads and events are kept (default `ui_data/`) |
| `--output-root PATH` | where run folders go (default `OUTPUT_ROOT` in `pdf_extract/config.py`) |

### Try it by hand

1. **New run:** the setup panel at the top shows whether Ollama and MinerU are found. Upload a PDF, for example `Doc/sample-tables.pdf`.
2. Pick a preset. **Fast** needs no Ollama; Standard and Full add the LLM features and are disabled while Ollama is not running.
3. Pick an engine: **Docling** (default), **MinerU** or **Both**. MinerU and Both need MinerU installed; otherwise the page shows the install commands.
4. Press **Start**. If the memory dialog opens, **Start anyway** is usually fine: the estimate stays cautious until a preset has run 3 times, and a run that runs short of memory stops at the next stage and keeps its files.
5. **Run page:** follow the stages, the progress bar and the time left. Cancel works at any time; during stage 1 (reading the PDF) it may end with the worker stopped by force after about 20 s.
6. **Results:** the PDF on the left, with tabs for Markdown, Tables, Charts, Images and Analysis. **Go to page** outlines a table on the PDF; **Show boxes** draws every table, chart and image. **Export** downloads a zip.
7. **Compare** (Both jobs only): Docling's tables in solid blue and MinerU's in dashed green, with matches, splits and cells that differ.
8. **Quality:** headline numbers, confidence counts and per-page bars, and **Download report** as one HTML file that opens offline.
9. **History** lists earlier jobs; Delete removes a job and its files.

`sample-tables.pdf` should give 29 tables and no charts, and a Both job matches all 29.

### UI tests

```bash
uv run pytest tests/                      # backend and pipeline hooks, about 30 min (real extraction runs)
cd ui/web && npm install && npx playwright install chromium && npx playwright test   # browser tests, about 5 min
```

The Playwright tests start their own server on port 8766 with a fresh data folder under `e2e/.data/`, so they never touch `ui_data/`. Rebuild the frontend after changing `ui/web/src`: `cd ui/web && npm run build`. Run the heavy tests one at a time: each Docling worker needs about 2 GB of RAM, MinerU about 2 GB more.

## Output

One folder per PDF in `output/<date-time>/Doc_<name>/`:

| File | Content |
|---|---|
| `document.md` | the whole document as Markdown, tables and chart data in place |
| `document.json` | everything: file facts, analysis, tables, images, charts, watermarks, headers / footers, quality report, links, form fields |
| `analysis.json` | the LLM analysis on its own |
| `table_chunks.jsonl` | one RAG chunk per table and per chart (long tables split by rows, header repeated): caption, page, markdown, notes |
| `tables/` | `table_N.csv` + `table_N.json` |
| `charts/` | `chart_N.csv` + `chart_N.json` |
| `images/` | `image_N.png` |
| `attachments/` | files embedded in the PDF |
| `scans_cleaned.pdf` | only for scanned PDFs: cleaned pages with a searchable text layer |

`output/` is created by each run and is not part of the repository.

## Code layout

| Path | What it does |
|---|---|
| `extract_pdfs.py` | command line: find the PDFs, run each one, batch summary |
| `pdf_extract/config.py` | every tunable value, and the per-run Settings |
| `pdf_extract/prompts.py` | the prompts sent to the local models |
| `pdf_extract/pipeline.py` | the seven steps for one PDF |
| `pdf_extract/models.py` | Docling and PaddleOCR, loaded once |
| `pdf_extract/llm.py` | Ollama calls and their token usage |
| `pdf_extract/scans.py` | scanned pages: clean-up and OCR text layer |
| `pdf_extract/watermarks.py` | text watermarks |
| `pdf_extract/cleanup.py` | headers / footers, split paragraphs, hyphens, captions |
| `pdf_extract/tables/` | lines -> words -> grid -> meaning -> read -> output / merge / recover -> extract |
| `pdf_extract/images.py` | pictures: classify, skip, OCR, codes, vision |
| `pdf_extract/charts.py` | charts read from vector drawings, vision chart JSON as a table |
| `pdf_extract/signatures.py` | signatures found by their surroundings |
| `pdf_extract/markdown.py` | document.md |
| `pdf_extract/analysis.py` | summary and key facts with the text model |
| `pdf_extract/accuracy.py` | self-check: text kept, table confidence, key facts |
| `pdf_extract/facts.py, text.py, geometry.py, runlog.py` | PDF metadata and contacts, text helpers, boxes, console output |

## Architecture

See [`arch/`](arch/README.md): the pipeline [flowchart](arch/flowchart.md), [why each library was chosen](arch/decisions.md), and [where the LLM is used and how many tokens it can consume](arch/llm-usage.md).

## Results on the test PDFs

| PDF | Tables | Table accuracy | Text kept | Charts |
|---|---|---|---|---|
| `Doc/table_structures_test.pdf` (11 pages, 23 table layouts) | 23 / 23 | 23 / 23 structurally correct, 99.76 % of table words | 99.98 % | - |
| `Doc/sample-tables.pdf` (11 pages) | 29 | all high confidence | 100 % | no false charts |
| `Doc/embedded-images-tables.pdf` (1 page) | 1 / 1 | 42 / 42 cells exact | 99.60 % | vector chart exact; raster chart needs the vision model |

## Tests

```bash
uv run python test_extract_pdfs.py                                   # regression checks, prints "all checks passed"
uv run python evaluate_extraction.py Doc/table_structures_test.pdf output/<run>/Doc_table_structures_test
```

`test_extract_pdfs.py` checks table structure, captions, page continuations, RAG chunks, the embedded-PDF chart and table, and a generated page of bar / stacked / horizontal / pie charts. `evaluate_extraction.py` scores an output folder against `table_structures_test.pdf` (structure, table content, text retention).

## Known limits

- Donut, exploded and 3D charts, gradient / pattern-filled bars and bar charts without a value axis are not read from the drawing; they fall back to the vision model.
- Raster charts and picture descriptions need Ollama with enough free memory.
- PaddleOCR runs with oneDNN off (`PADDLE_ONEDNN = False`): PaddlePaddle 3.x fails with it on CPU (`ConvertPirAttribute2RuntimeAttribute not support`). OCR is correct but slower; switch it on only with a Paddle build where it works.
- Table rules are tuned on the test PDFs above; check the `quality.toCheck` list and the text-kept score for new layouts.
