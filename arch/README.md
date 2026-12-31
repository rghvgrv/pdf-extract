# Architecture

| Document | What it answers |
|---|---|
| [flowchart.md](flowchart.md) | How a PDF flows through the pipeline, step by step, with every branch |
| [decisions.md](decisions.md) | Why each library was chosen over the alternatives, and the design rules behind the pipeline |
| [llm-usage.md](llm-usage.md) | Where an LLM is used, what it is allowed to decide, and the maximum tokens it can consume |
| [site/index.html](site/index.html) | One-page explainer: decisions with why / why not, tokens and how to cut them, verification and evals, pending work and flaws, interview questions. Hosted at https://rghvgrv.github.io/pdf-extract/ (published from `main` by `.github/workflows/pages.yml`). Locally, open it in a browser or serve it: `.venv\Scripts\python.exe -m http.server 8090 --bind 127.0.0.1 --directory arch/site` |

**Keep these in step.** A change to the architecture (a pipeline step, library, model, LLM call, token budget, cache, test or eval process, design rule, known limit or listed flaw) updates the documents above and `site/index.html` in the same pull request; the merge to `main` republishes the site.

## In one paragraph

`extract_pdfs.py` (command line) and the `pdf_extract` package form a local, single-process batch pipeline. **Docling** finds the layout (where the text blocks, tables and pictures are, and in which order). **PyMuPDF** gives the PDF's own characters, lines and vector drawings, so every table value and every vector-chart number comes straight from the file, never from OCR or a model. **RapidOCR** (PP-OCRv6 small on PyTorch) reads scanned pages and pictures. **Ollama** runs two local models, used only where the PDF itself cannot answer: `qwen2.5:7b` for the summary / key facts and `qwen2.5vl:7b` for picture descriptions, raster charts and table layouts the rules are unsure of. Every optional part fails soft: without OCR or Ollama the text, tables and vector charts are the same. Each run ends with a self-check of how much of the PDF reached the output.

## Components

```mermaid
flowchart LR
    PDF[(PDF files)] --> CLI[extract_pdfs.py + pdf_extract<br/>CLI, batch loop, pipeline]
    CLI --> DL[Docling<br/>layout, reading order,<br/>TableFormer, picture classifier]
    CLI --> MU[PyMuPDF<br/>chars, fonts, colours,<br/>lines, vector drawings, render]
    CLI --> CV[OpenCV<br/>scan clean-up, QR / barcodes]
    CLI --> PO[RapidOCR<br/>scans + picture text]
    CLI -. optional .-> OL[Ollama, local<br/>qwen2.5:7b text<br/>qwen2.5vl:7b vision]
    CLI --> OUT[(output/date-time/Doc_name<br/>document.md / .json, tables, charts,<br/>images, table_chunks.jsonl, text_chunks.jsonl)]
    OUT --> RAG[RAG index<br/>outside this project]
```

## Modules

| Path | What it does |
|---|---|
| `extract_pdfs.py` | command line: find the PDFs, run each one, batch summary |
| `pdf_extract/config.py` | every tunable value, and the per-run Settings |
| `pdf_extract/prompts.py` | the prompts sent to the local models |
| `pdf_extract/pipeline.py` | the seven steps for one PDF |
| `pdf_extract/models.py` | Docling and the OCR engine, loaded once |
| `pdf_extract/llm.py` | Ollama calls and their token usage |
| `pdf_extract/figures.py` | which pictures are figures (caption or picture class): their words are labels, not tables or body text |
| `pdf_extract/scans.py` | scanned pages: clean-up, OCR text layer, and the checkboxes, blank lines and table borders seen in the image; a page that fails keeps its original |
| `pdf_extract/watermarks.py` | text watermarks |
| `pdf_extract/checkboxes.py` | checkboxes (drawn squares, Wingdings boxes, form fields) as ☑ / ☐, lines to write on as `____`, and each form field's value beside its label |
| `pdf_extract/cleanup.py` | headers / footers, split paragraphs, hyphens, captions |
| `pdf_extract/tables/` | lines -> words -> grid -> meaning -> read -> output / merge / recover -> extract |
| `pdf_extract/images.py` | pictures: classify, skip, OCR, codes, vision |
| `pdf_extract/charts.py` | charts read from vector drawings, vision chart JSON as a table |
| `pdf_extract/signatures.py` | signatures found by their surroundings |
| `pdf_extract/markdown.py` | document.md |
| `pdf_extract/analysis.py` | type, title, one-sentence summary and key facts with the text model |
| `pdf_extract/accuracy.py` | self-check: text kept, table confidence, key facts |
| `pdf_extract/ai_score.py` | AI score: numbers, names and key facts of the models looked up in the PDF, no model asked |
| `pdf_extract/facts.py, text.py, geometry.py, runlog.py` | PDF metadata and contacts, text helpers, boxes, console output |

Dependencies only point down this list's layers: `config` / `prompts` / `text` at the bottom, `tables/*`, `images`, `charts` in the middle, `pipeline` on top, `extract_pdfs.py` above it. There are no import cycles.

## Runtime facts

| Item | Value |
|---|---|
| Process model | one process, PDFs one after another; models loaded once per batch |
| Network | none at run time (Docling and RapidOCR download their models on first use; Ollama is `localhost`). The web UI listens on `127.0.0.1`, checks `Host` and refuses changes from other websites |
| Input | PDF files or folders as arguments; with none, `INPUT_PDF` in `config.py` (one PDF), or `Doc/` when it is `None` |
| Output | `output/<date-time>/` next to the script, one folder per PDF plus `batch_summary.json` |
| Configuration | `pdf_extract/config.py`, prompts in `pdf_extract/prompts.py`, plus CLI flags |
| Tests | `test_extract_pdfs.py` (regression), `tests/` (pytest: pipeline, page breaks, text loss, watermarks, scans, accuracy, UI), `evaluate_extraction.py` (scores a run against `Doc/table_structures_test.pdf`), `evaluate_answers.py` (20 questions with known answers for `rag/ask.py`) |
| Time, CPU only | 1 to 3 min per 10 pages without Ollama; the LLM adds 3 to 12 min per document |
