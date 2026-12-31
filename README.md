# PDF Extract

Accurate, local PDF extraction: text, tables, charts, images and a short analysis, written as Markdown, JSON, CSV and RAG-ready chunks.

Built on [Docling](https://github.com/docling-project/docling) (layout and reading order), [PyMuPDF](https://pymupdf.readthedocs.io/) (the PDF's own words, lines and drawings), [RapidOCR](https://github.com/RapidAI/RapidOCR) (scanned pages and pictures) and [Ollama](https://ollama.com/) (optional local LLMs: `qwen2.5:7b` for analysis, `qwen2.5vl:7b` for pictures). Everything runs on your machine.

**Architecture explainer:** https://rghvgrv.github.io/pdf-extract/ (decisions with why / why not, token budget, verification and evals, known flaws).

## Features

- **Text**: reading order (multi-column too: a page in two columns is read column by column, band by band, with a heading over both columns in its place), page headers / footers / page numbers moved out of the body (a line whose numbers change from page to page other than as page numbers, such as a closing balance, stays in the text; of a line repeating the same amount one stays), text watermarks removed (a grey word such as PAID that could be a badge is kept and listed under `quality.toCheck`), a page Docling returns empty filled from the PDF's text layer (with a warning), paragraphs split across columns or pages joined, ligatures, soft hyphens and letter-spaced words fixed.
- **Tables**: every value comes from the PDF's own text, not from OCR or a model.
  - Ruled, partly ruled and borderless tables; merged cells; multi-level headers; title rows; field lists; wrapped rows; a table going on over the page joined into one, also when a column is empty on the next page.
  - Tables Docling misses are recovered from ruling lines or from column-aligned text.
  - Two tables side by side are split; tables continuing on the next page are merged, unless there is other text between them (a "continued" caption, a carried-forward line or a page total at the page foot does not count).
  - Captions, footnotes and notes kept; superscripts (`cm²`, footnote markers) and math-font minus signs handled.
  - Doubtful tables are flagged for review.
- **Charts drawn as vectors**: data read straight from the drawing, exact to the axis.
  - Line and scatter charts (linear and log axes).
  - Bar charts: grouped, stacked and horizontal.
  - Pie charts: shares from slice areas, names from the legend or slice labels, printed values kept.
  - Several charts inside one picture are separated and titled.
- **Pictures**: saved and classified; text by OCR (the words of a drawn figure come from the PDF itself and stay with the figure, out of the body text and the tables); description and chart data from the vision model (raster charts); QR / barcodes decoded.
- **Scanned pages**: cleaned (deskew, lighting, noise, rotation) and OCR'd into an invisible text layer, vertical text included. A page that cannot be cleaned keeps its original; that, and a page where much of the OCR was unreadable, is listed under `quality.toCheck`.
- **Analysis (LLM)**: title, type (one of a fixed list), issuer, date, a one-sentence summary, key facts from every page.
- **Accuracy report**: share of the PDF's words found in the output per page (not for scanned pages: their text comes from OCR, so only the OCR confidence is given), OCR confidence, table confidence, and whether each key fact is really in the text. Anything doubtful is listed under `quality.toCheck`.
- **AI score** (runs with a summary or picture descriptions): the share of the numbers, names and key facts written by the models that the PDF confirms. A key fact needs its value *and* its label beside it, and a ticked box if it has one; a number needs the same sign, and the words of a name must stand together. No model is asked. It does not say whether a sentence draws the right conclusion or leaves something out.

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
pip install docling pymupdf ollama pandas rapidocr opencv-python-headless
```

Docling downloads its models on the first run (internet needed once).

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
| `--no-llm` | no summary / key facts |
| `--no-vision` | no picture descriptions / raster-chart data |
| `--table-llm auto\|always\|off` | when the vision model may help decide a table's header / title / wrapped rows |
| `--no-ocr` | no OCR on pictures |
| `--scan-ocr paddle\|docling` | scanned pages: `paddle` = cleaned, then our OCR text layer (PP-OCR models, run by RapidOCR); `docling` = Docling's OCR |
| `--no-scan-cleanup` | give scans to Docling as they are |
| `--docling-ocr auto\|on\|off` | Docling page OCR (auto = only PDFs with a scanned page our OCR could not read in full) |
| `--fast` | analyse only the first part of long documents |

All tunable values (models, thresholds, chunk size...) are in `pdf_extract/config.py`; the prompts are in `pdf_extract/prompts.py`.

## Web UI

A local web app on top of the same pipeline: upload PDFs, follow each run live, and read the results next to the PDF. It listens on `127.0.0.1` only, answers only to the names `127.0.0.1` and `localhost`, and refuses changes requested by other websites open in the same browser. The built frontend (`ui/web/dist`) is committed, so running it needs no Node.

### Start it

1. Install as above (`uv sync`). Optional: Ollama, for the With summary and Full (AI + pictures) choices.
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
| `--output-root PATH` | where run folders go (default `OUTPUT_ROOT` in `pdf_ex### Try it by hand

1. **New run:** drop a PDF on the page, for example `Doc/sample-tables.pdf`.
2. Pick what to extract: **Quick (no AI)** needs no Ollama; **With summary** adds a summary and key facts, **Full (AI + pictures)** also describes pictures. The AI choices are off while Ollama is not running. **More options** holds the other settings and the check of this computer (memory, disk, Ollama, models).
3. Press **Extract**. If there is not enough free memory, a lighter choice that fits is taken and the run page says so; the question is asked only when nothing fits. **Start anyway** is then usually fine: a run that gets short of memory stops after its current step and keeps its files.
4. **Run page:** one progress bar with the current step in plain words ("Finding tables…") and the time left, and the list of steps below it. Cancel works at any time; while the PDF is being read it may take about 20 s.
5. **Results:** the PDF on the left; on the right the **Summary** first (what was found, and a list of what is worth a look: a click opens that table and its page), then tabs for Markdown, Tables, Charts, Images, Analysis and Rebuild. Form fields (a payslip's name, employee number and so on) show as a label/value list. **Go to page** outlines a table on the PDF; **Show boxes** draws every table, chart and image. **Export** downloads a zip.
6. **Rebuild:** each run draws `rebuilt.pdf` from the extracted data alone (text at its place and size, tables on their columns, form fields, pictures) and compares it with the original page by page. The tab shows the score per page (words of the original found in place; watermark words left out), the rebuilt pages, **Show differences** (red: only in the original, blue: only in the rebuilt page) and **Download rebuilt.pdf**. A low score points at a page worth checking.
7. **How good is it?** (the Quality page): headline numbers, confidence counts and per-page bars, and **Download report** as one HTML file that opens offline.
8. **History** lists earlier runs; Delete removes a run and its files.
9. **Run again:** uploading a PDF already extracted with the same settings shows that result (while its output folder is still there) with a note and a **Run again** button; every finished run has **Run again** too, to extract it fresh, for example after an update.

 job and its files.

`sample-tables.pdf` should give 29 tables and no charts.

### UI tests

```bash
uv run pytest tests/                      # backend and pipeline hooks, about 30 min (real extraction runs)
cd ui/web && npm install && npx playwright install chromium && npx playwright test   # browser tests, about 3 min
```

The Playwright tests start their own server on port 8766 with a fresh data folder under `e2e/.data/`, so they never touch `ui_data/`. Rebuild the frontend after changing `ui/web/src`: `cd ui/web && npm run build`. Run the heavy tests one at a time: each Docling worker needs about 2 GB of RAM.

## Output

One folder per PDF in `output/<date-time>/Doc_<name>/`:

| File | Content |
|---|---|
| `document.md` | the whole document as Markdown, tables and chart data in place |
| `document.json` | everything: file facts, analysis, tables, images, charts, watermarks, headers / footers, quality report, links, form fields, every text item's box and font size |
| `analysis.json` | the LLM analysis on its own |
| `table_chunks.jsonl` | one RAG chunk per table and per chart (long tables split by rows, header repeated): caption, page, markdown, notes |
| `text_chunks.jsonl` | RAG chunks of the text, tables and chart data left out (they are in `table_chunks.jsonl`): one per section, a long one split at paragraphs to at most 2000 characters, each with its section heading and pages |
| `tables/` | `table_N.csv` + `table_N.json` |
| `charts/` | `chart_N.csv` + `chart_N.json` |
| `images/` | `image_N.png` |
| `attachments/` | files embedded in the PDF (the web UI only downloads those that could run a script, such as `.html` and `.svg`) |
| `scans_cleaned.pdf` | only for scanned PDFs: cleaned pages with a searchable text layer |
| `rebuilt.pdf` | the document drawn again from the extracted data only |
| `rebuild.json`, `rebuild/` | the page-by-page comparison of `rebuilt.pdf` with the original: scores, missing / moved / extra words, and `page_N.png` difference pictures |

`output/` is created by each run and is not part of the repository.

## Search the chunks

`rag/embed.py` embeds a run's `text_chunks.jsonl` and `table_chunks.jsonl` with a local Ollama embedding model (`ollama pull nomic-embed-text`, 274 MB) and finds the chunks closest to a question:

```bash
.venv\Scripts\python.exe -m rag.embed output\<run>                # writes rag_index.npy + rag_index.jsonl in that folder
.venv\Scripts\python.exe -m rag.embed output\<run> "a question"   # the 5 closest chunks, with their pages
```

`<run>` is a run folder (every PDF in it) or one PDF's folder.

`rag/ask.py` answers a question from those chunks with a small local model (`ollama pull qwen2.5:3b`, 1.9 GB) and checks the answer:

```bash
.venv\Scripts\python.exe -m rag.ask output\<run> "a question"
```

The model sees the 5 closest chunks and cites them as `[1]`, `[2]`...; every number in its answer is then looked up in the chunks it cites, and any it cannot find there is flagged. When no chunk scores at least `MIN_SCORE` (0.60) the model is not asked and the answer is "The documents do not say." The check catches a number the model made up or took from the wrong chunk, not a right number given the wrong meaning; read the cited chunk for anything that matters. When a cited chunk comes from a page, table or chart the extraction had doubts about (little of the page's text kept, a scan, an unsure table, estimated chart values, formulas, a table or chart kept as a picture, text that may be a watermark, a damaged file), the reason and the page are printed below the answer as `CHECK THE PDF`. The doubts are in the chunk's metadata (`toCheck`); a run folder from before this needs a fresh extraction and `rag.embed` to have them.

## Code layout

| Path | What it does |
|---|---|
| `extract_pdfs.py` | command line: find the PDFs, run each one, batch summary |
| `pdf_extract/config.py` | every tunable value, and the per-run Settings |
| `pdf_extract/prompts.py` | the prompts sent to the local models |
| `pdf_extract/pipeline.py` | the seven steps for one PDF |
| `pdf_extract/models.py` | Docling and the OCR engine, loaded once |
| `pdf_extract/llm.py` | Ollama calls and their token usage |
| `pdf_extract/scans.py` | scanned pages: clean-up, OCR text layer, and the checkboxes, blank lines and table borders seen in the image |
| `pdf_extract/figures.py` | which pictures are figures: their words are labels, not tables |
| `pdf_extract/watermarks.py` | text watermarks |
| `pdf_extract/checkboxes.py` | checkboxes (drawn squares, Wingdings boxes, form fields) as ☑ / ☐, lines to write on as `____`, and each form field's value beside its label |
| `pdf_extract/cleanup.py` | headers / footers, split paragraphs, hyphens, captions |
| `pdf_extract/tables/` | lines -> words -> grid -> meaning -> read -> output / merge / recover -> extract; `form.py` reads form-style tables (payslips) section by section |
| `pdf_extract/images.py` | pictures: classify, skip, OCR, codes, vision |
| `pdf_extract/charts.py` | charts read from vector drawings, vision chart JSON as a table |
| `pdf_extract/signatures.py` | signatures found by their surroundings |
| `pdf_extract/markdown.py` | document.md |
| `pdf_extract/analysis.py` | type, title, one-sentence summary and key facts with the text model |
| `pdf_extract/accuracy.py` | self-check: text kept, table confidence, key facts |
| `pdf_extract/ai_score.py` | AI score: numbers, names and key facts of the models looked up in the PDF |
| `pdf_extract/rebuild.py` | `rebuilt.pdf` from the extracted data, and its page-by-page comparison with the original |
| `pdf_extract/facts.py, text.py, geometry.py, runlog.py` | PDF metadata and contacts, text helpers, boxes, console output |

## Architecture

Explainer site: https://rghvgrv.github.io/pdf-extract/ (source `arch/site/index.html`, published from `main` by `.github/workflows/pages.yml`). See [`arch/`](arch/README.md): the pipeline [flowchart](arch/flowchart.md), [why each library was chosen](arch/decisions.md), and [where the LLM is used and how many tokens it can consume](arch/llm-usage.md).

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
uv run python evaluate_answers.py output/<run>/Doc_table_structures_test   # question answering, needs Ollama
```

`test_extract_pdfs.py` checks table structure, captions, page continuations, RAG chunks, the embedded-PDF chart and table, a generated page of bar / stacked / horizontal / pie charts, and a made-up payslip read as a form. `tests/test_rebuild.py` checks the rebuild and its word comparison on a generated page; `tests/test_merge.py` a borderless table over two pages and running footers; `tests/test_checkboxes.py` ticks in table cells, squares that are no checkboxes, blanks drawn as lines, fillable forms. Without any model, in seconds: `tests/test_page_breaks.py` and `test_text_loss.py` (text between and next to tables, repeated amounts), `test_watermarks.py`, `test_scans.py` and `test_scan_checks.py`, `test_images.py`, `test_accuracy.py`, `test_ai_score.py`, `test_general_layouts.py` (tables with few rules, figures and author blocks that are no tables, charts side by side, formulas, turned scans, pages set sideways, three columns, damaged files). `evaluate_extraction.py` scores an output folder against `table_structures_test.pdf` (structure, table content, text retention). `evaluate_answers.py` asks `rag/ask.py` 20 questions about the same PDF, 6 of which it does not answer: last run 11 of 14 right answers, 4 of 6 right refusals, so 75 %. None of the 5 wrong answers was flagged by the number check.

## Known limits

- Only PDF files are read: turn a photo (`.jpg`, `.png`) into a PDF first.
- A form with labels over their boxes is read as fields when at least three boxes stand together and nothing else is printed between them; otherwise labels and values stay separate lines.
- Donuts drawn as ring segments (one drawn as a pie with a white middle is read), exploded and 3D charts, gradient / pattern-filled bars and bar charts without a value axis are not read from the drawing; they fall back to the vision model.
- Raster charts and picture descriptions need Ollama with enough free memory.
- English only: scans in another script (Cyrillic, Arabic, Korean...) are not read. Where hardly any text could be read, the page is listed in `quality.toCheck`.
- A page whose fonts do not say which letters they hold (`6WDWHPHQW` where the page shows `Statement`) is read by OCR like a scan. When the wrong letters look like real ones, they stay in the text; the page is listed in `quality.toCheck`.
- Values the vision model reads from a chart that is only a picture are a guess: such a chart is always listed in `quality.toCheck`, and its values are left out when every series got the same ones.
- Scanned pages are only as good as the OCR: raised digits lose their place (10²⁰ is read as 1020) and a cell with a lone dash can come out empty. A single letter or a comma alone before a blank can be missed. Every scanned page is listed in `quality.toCheck`, and so is a table that stayed a picture.
- Formulas are kept as plain text: fractions, powers and indices are not marked. Pages with formulas are listed in `quality.toCheck`.
- Tables whose cells hold several lines with large brackets, and forms such as a tax form, can come out with wrong rows or columns.
- Table rules are tuned on the test PDFs above and checked on a few others; check the `quality.toCheck` list and the text-kept score for new layouts.
