# Decisions: why these libraries, and the design rules

## Requirements that drove every choice

| # | Requirement | Consequence |
|---|---|---|
| R1 | Numbers in tables and charts must be exact (RAG answers are quoted back to users) | Values come from the PDF's own text layer and drawings, never from OCR or a model when the PDF has them |
| R2 | Documents stay on the machine | No cloud APIs; local models only |
| R3 | Works on a CPU-only Windows laptop | Small models (7B, 4-bit), everything optional degrades gracefully |
| R4 | Digital and scanned PDFs, tables of every shape, charts, pictures | A layout model + low-level PDF access + OCR + a vision model |
| R5 | Output must be checkable | Self-check of text kept, per-table confidence, key facts verified against the text |

## Library decision tree

```mermaid
flowchart TD
    Q1{Must the documents<br/>stay on the machine? R2} -- yes --> Q2
    Q1 -- no --> X1[Azure Document Intelligence,<br/>AWS Textract, Google Document AI:<br/>rejected, data leaves, cost per page]

    Q2{Layout + reading order +<br/>table locations, open licence?} --> L1[Docling: MIT, layout model,<br/>TableFormer, reading order,<br/>picture classifier, runs on CPU]
    Q2 -.-> L2[Marker: GPL-3 code,<br/>model weights restricted for commercial use]
    Q2 -.-> L4[Unstructured hi_res:<br/>heavier, weaker tables]
    Q2 -.-> L5[Nougat: academic papers only,<br/>slow, can hallucinate]

    L1 --> Q3{Exact characters, fonts, colours,<br/>ruling lines and vector paths? R1}
    Q3 --> M1[PyMuPDF: fast C core,<br/>rawdict chars, get_drawings, render]
    Q3 -.-> M2[pdfplumber / pdfminer.six:<br/>pure Python, much slower, no rendering]
    Q3 -.-> M3[pypdf: no positions, no drawings]

    M1 --> Q4{Table values exact? R1}
    Q4 --> T1[Own grid builder on PyMuPDF words + lines,<br/>Docling only locates the table]
    Q4 -.-> T2[Camelot / Tabula: lattice / stream only,<br/>Ghostscript or Java, no merged headers]
    Q4 -.-> T3[TableFormer cells alone: cell text matched<br/>by position, errors on spans and multi-level headers]

    T1 --> Q5{Scanned pages and<br/>text inside pictures? R4}
    Q5 --> O1[RapidOCR: PP-OCRv6 small on PyTorch,<br/>14-18 s a page on CPU, Apache-2.0]
    Q5 -.-> O2[Tesseract: needs a system install,<br/>weaker on noisy scans and tables]
    Q5 -.-> O3[EasyOCR / docTR: slower or less accurate]
    Q5 -.-> O4[PaddleOCR: minutes a page on CPU without oneDNN]

    O1 --> Q6{Language understanding<br/>where the PDF can't answer?}
    Q6 --> LL1[Ollama: one-line install on Windows / macOS / Linux,<br/>model pulls, JSON mode, local HTTP API]
    Q6 -.-> LL2[llama.cpp direct: more setup, same engine]
    Q6 -.-> LL3[vLLM: Linux + GPU server]
    Q6 -.-> LL4[Cloud LLM APIs: better quality,<br/>but break R2 and cost per token]

    LL1 --> Q7{Which models fit R3?}
    Q7 --> MD1[qwen2.5:7b: strong structured JSON output,<br/>multilingual, 32k native context, ~4.7 GB]
    Q7 --> MD2[qwen2.5vl:7b: strong on documents,<br/>charts and tables in images]
    Q7 -.-> MD3[llama3.1:8b / mistral:7b:<br/>less consistent structured JSON output]
    Q7 -.-> MD4[llava / llama3.2-vision:11b:<br/>weaker on documents / larger]
```

Solid arrows: chosen. Dotted arrows: considered and rejected.

## Comparison tables

### Layout and reading order

| Option | Licence | Tables | Reading order | Local, CPU | Verdict |
|---|---|---|---|---|---|
| **Docling** | MIT | TableFormer boxes and cells | yes, multi-column | yes | **chosen** |
| Marker | GPL-3 code, restricted weights | good | yes | yes, slow on CPU | licence |
| Unstructured (hi_res) | Apache-2.0 | basic | basic | yes, heavy | table quality |
| PyMuPDF4LLM | AGPL-3 | basic | basic | yes, fast | no layout model |
| Cloud document AI | commercial | good | yes | no | breaks R2 |

### Low-level PDF access

| Option | Speed | Characters with font / colour / flags | Vector drawings | Render | Verdict |
|---|---|---|---|---|---|
| **PyMuPDF** | fastest (C) | yes | yes (`get_drawings`) | yes | **chosen** |
| pdfplumber | slow (Python) | yes | lines and rects | via other libs | speed |
| pdfminer.six | slow | yes | partial | no | speed, no render |
| pypdf | fast | no positions | no | no | not enough |

### OCR

| Option | Accuracy on real scans | Install | Languages | Verdict |
|---|---|---|---|---|
| **RapidOCR 3 (PP-OCRv6 small, PyTorch)** | high: all 90 decimals right on the two scanned test pages | pip, already there with Docling | Latin script, Chinese, Japanese | **chosen**: 14-18 s a page on a laptop CPU |
| PaddleOCR 3 | high | pip | 80+ | over 10 minutes for one scanned page without oneDNN |
| Tesseract 5 | medium | system binary | 100+ | weaker on noisy pages |
| EasyOCR | medium | pip, PyTorch | 80+ | slower |
| docTR | high | pip, PyTorch / TF | Latin mostly | languages |

### LLM runtime and models

| Option | Privacy | Setup | Cost | Verdict |
|---|---|---|---|---|
| **Ollama + qwen2.5:7b / qwen2.5vl:7b** | local | one installer, `ollama pull` | free, CPU time | **chosen** |
| llama.cpp | local | build / binaries, model files by hand | free | more setup |
| vLLM | local | Linux + GPU | free | no CPU / Windows |
| Cloud LLM APIs (GPT, Gemini...) | data leaves | API key | per token | breaks R2 |

Models are one constant each (`TEXT_MODEL`, `VISION_MODEL`); any Ollama model can be swapped in.

### Smaller choices

| Need | Chosen | Why not the others |
|---|---|---|
| Scan clean-up, QR / barcodes | OpenCV (headless) | already a dependency of Docling; scikit-image has no barcode reader |
| CSV / data frames | pandas | already a dependency of Docling |
| Packaging | uv + `uv.lock` | exact, reproducible installs in seconds; pip has no lock file, Poetry is slower |
| Code layout | a thin command line (`extract_pdfs.py`) over the `pdf_extract` package, one module per step / concern, settings and prompts in their own files | one 5,000-line file was hard to read and review; a package per step keeps each part small and testable, with no framework or plugin layer |

## Design rules (and the decision behind each)

| Rule | Decided because | Trade-off accepted |
|---|---|---|
| **Every table value is PDF text** | R1: OCR and models change digits; the text layer is exact | Values of tables on scanned pages are OCR text (the grid is ours; Docling's TableFormer cells only when no grid can be built) |
| **Rules first, LLM only for doubts** (`--table-llm auto`) | Rules are fast, repeatable and testable; in the test PDFs 1 of 53 tables needed a second opinion | Rules are tuned on the test PDFs; new layouts may need new rules |
| **The LLM answers questions, it never writes values** | A table LLM answer is a few integers (header rows, title rows...) checked against the grid; a wrong answer is rejected | Less help from the model on badly broken grids |
| **Vector charts read from the drawing before the vision model** | Exact numbers from the axis fit, no model memory needed | Ring-segment donuts, 3D, gradient bars not covered; they fall back to vision |
| **Everything optional fails soft** | OCR, Ollama, classifier can be missing or broken; text, tables and vector charts must still come out | Warnings instead of hard failures; read the `toCheck` list |
| **Self-check every run** | Silent loss is the worst failure in RAG | A few seconds per document |
| **The AI output is scored by looking it up, not by another model** (`ai_score.py`) | A second model costs minutes and memory, gives another answer each time, and can be wrong the same way. Numbers, names and labels can be looked up in the PDF in seconds | Wrong conclusions and things left out are not seen; a label in the model's own words counts as not confirmed; nothing the vision model wrote (description, title, its reading of a picture's text) can confirm anything, so a picture without OCR text is not scored |
| **When in doubt, keep the text and list it** | A grey PAID badge looks like a watermark, a repeated total like a running footer; text removed by mistake is lost silently, text kept is seen in `toCheck` | A small grey watermark printed once on the page stays in the text |
| **Tables merge over a page only with nothing between them** | Two invoices with the same header became one table | A sentence that really interrupts one table splits it (unless Docling linked the parts). What a page break brings with it does not: "continued" captions (English, German, French, Spanish and a few more), a short label with an amount (above the next part: an amount printed on the page before), a few words at the page foot. A label with a number of its own ("Invoice 1002", "2. Orders") is text; a short heading without one at the very foot of a page is still taken for such words |
| **The local web app trusts neither other websites nor files from a PDF** | Any page open in the browser can send requests to `127.0.0.1`, and an `.html` attached to a PDF would run its script as the app. So: only local host names, changes only from the app's own pages, and every file type not on a short list is downloaded, not shown | A tool on another site or port cannot drive the API from a browser; command-line tools can. Other programs on the same computer are not kept out: there is no login |
| **A figure's words are its labels** (`figures.py`) | Axis numbers and box labels lined up like cells: in two research papers 12 of 31 tables found were not tables | A real table that has a "Figure" caption, or that is classified as a chart, stays a picture with its text |
| **White areas do not join charts** | Two charts drawn side by side on white boxes were read as one, with each other's legend names | Parts of one chart that do not touch are joined only when none of them reads as a chart of its own |
| **Formulas kept as plain text, and listed** | Docling leaves `formula-not-decoded` in their place; lost text is worse than flat text | Fractions, powers and indices are not marked |
| **Every scanned page is listed to check** | OCR confidence does not show a lost power: 10²⁰ is read as 1020 with a high score | Each scanned PDF has at least one entry in `toCheck` |
| **English only: one OCR engine, no language option** | The documents are English. Other scripts needed PaddleOCR next to RapidOCR (a second engine, up to 10.3 GB for one page, a process of its own) and a language given for every run | Scans in Cyrillic, Arabic, Korean and other scripts are not read; where hardly any text comes out, the page is listed to check |
| **A page whose font has no letter map is read by OCR** | Its text layer is nonsense (`6WDWHPHQW` for `Statement`) and was passed on as good text, tables included | OCR accuracy instead of exact text on those pages; only noticed when control or private characters come out |
| **Chart values from the vision model are always to check; the same values for every series are refused** | In a live run the model gave six different curves the same four values and did not call them estimates | A real chart with identical series, as a picture, loses its data |
| **A model cannot shorten a header the PDF draws** | In a live run with `--table-llm always` it answered 1 header row where the rule under the header shows 2; half the column names became a data row | The rules' count stands even where the drawing misleads |
| **A scanned table Docling takes for a picture is read from the OCR words** | On two of twelve test scans the second table came out as loose lines, with no warning, though the picture classifier called it a table | Only where three or more columns line up; a table that stays a picture is listed to check |
| **A dark page with light text is turned over before OCR** | The shadow clean-up left smudges on it and the table was lost | Its cleaned copy is dark on light; only when one dark tone fills more than 60 % of the page |
| **Pages set sideways are turned before anything else** | A wide table printed sideways came out with rows and columns swapped | Only when 90 % of the page's text runs that way |
| **Checkboxes are read from the drawing and the form fields** (`checkboxes.py`) | A drawn box is no text: ticked table cells came out empty, with no warning. A ticked form field in a cell would be read as "3", the letter its font uses for the tick | Squares of 5 to 16 pt with an outline, not touching another cell. Round option buttons only as form fields |
| **Boxes, blank lines and table borders of a scan are found in the cleaned image** (`scans.page_marks`), and the OCR line is read again piece by piece beside them | OCR reads "made on ______ between" as one line without the blank, and a box as a letter or not at all. With the borders known, a scanned table gets its cells from its lines, like a digital one | Squares of 6 to 18 pt; an underlined blank with writing on it is text, not a blank; round option buttons are not found |
| **Docling's own OCR runs only when ours left a gap** (a page failed, lines left out, hardly anything read) | It ran on every scan and replaced what our text layer said with its own reading: "4 Outlook" became "uttlok0k", "Alpha4 The" one word, "Power of attorney" lost its order | A line our OCR does not see at all is not noticed as a gap |
| **A line drawn to write on is `____` in the text** | "Full name:" alone does not say that something is to be filled in, and "I, declare" is not the sentence on the page | Only lines of 20 pt and more with nothing written on them and a word beside them; a rule across the page stays out |
| **A table found from its lines takes the place of its loose words** | The table was right in `tables/`, but the text still held its cells in the order Docling had read them | - |
| **A form field's value goes beside its own label** | Docling reads field values after the page's text, so they stood beside another label (`Full name: Employee no: Asha Rao`) | By place on the page: the label on the same line before the value; without one, the value stays where Docling put it |
| **A damaged file is drawn anew, only when Docling refuses it** | Docling gives up on a cut-off file; most of its pages can still be read. A file Docling does read lost text in a repaired copy | Links and form fields of such a file are lost |
| **A label over a box is a form field** (`form.boxed_fields`) | Docling reads label and value as separate texts and joined the label of an empty box with the next one ("Blood group Father's name"), so a value could go to the wrong label, with no warning. A border around the whole section was read as a table with the first two labels as its header | Three or more boxes together, one short label right over each, no other words between; other forms stay text |
| **No long summary, no part summaries** | Nothing used them but one paragraph in the UI, and on long PDFs only about 20 part summaries fitted the final call: later pages were left out silently | Type, title and the one-sentence summary come from the headings and the first pages; key facts still from every page |
| **The document type is one of a fixed list** | The same PDF was "Research Paper" in one run and "scientific report" in another | A type that is not on the list becomes `other` |
| **Doubts travel with the chunk** (`accuracy.mark_chunks`) | An answer can be true to its chunk and still wrong, when the chunk was read from a scan, an unsure table, a page with formulas or a picture that was only partly read | Chunks are marked, not left out, by page: an answer from another part of that page is marked too. Only what the extraction itself doubts is marked: of 5 wrong answers in `evaluate_answers.py` none came from a marked chunk |
| **Default paths next to the script** (`Doc/`, `output/`) | Runs from any folder or machine without editing the code | Use arguments for other locations |

## Docling only: MinerU removed

MinerU 4.4.6 ran for a while as an optional second engine in the local UI, with a screen that compared its tables with Docling's. It was removed: its table values come from its models rather than the PDF's text layer, so they never met R1, and a second environment (Python 3.12, about 2 GB of models) cost more than the comparison gave. The UI and the pipeline now use Docling only.

## Licence note

PyMuPDF is **AGPL-3.0**. Internal use is fine; shipping this tool inside a closed-source product or service needs a commercial licence from Artifex, or a switch to pdfplumber / pypdfium2 for the low-level layer. Docling (MIT), RapidOCR (Apache-2.0), Ollama (MIT) and Qwen2.5 7B (Apache-2.0) have no such restriction.
