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
    Q2 -.-> L3[MinerU: AGPL-3 until 2026,<br/>now a second engine in the UI, see below]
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
    Q5 --> O1[PaddleOCR PP-OCRv5:<br/>best open accuracy on real documents,<br/>angle classifier, 80+ languages, Apache-2.0]
    Q5 -.-> O2[Tesseract: needs a system install,<br/>weaker on noisy scans and tables]
    Q5 -.-> O3[EasyOCR / docTR: slower or less accurate]
    Q5 -.-> O4[RapidOCR: same Paddle models on ONNX,<br/>lighter; the fallback if Paddle breaks]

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
| MinerU | AGPL-3 then; now Apache-2.0 + conditions | good | yes | 4.x basic tier on CPU | rejected for the CLI; **second engine in the local UI** (below) |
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
| **PaddleOCR 3 (PP-OCRv5)** | high | pip | 80+ | **chosen** |
| RapidOCR | high (same models, ONNX) | pip | fewer | fallback option |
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
| Scan clean-up, QR / barcodes | OpenCV (headless) | already a dependency of Docling / Paddle; scikit-image has no barcode reader |
| CSV / data frames | pandas | already a dependency of Docling |
| Packaging | uv + `uv.lock` | exact, reproducible installs in seconds; pip has no lock file, Poetry is slower |
| Code layout | a thin command line (`extract_pdfs.py`) over the `pdf_extract` package, one module per step / concern, settings and prompts in their own files | one 5,000-line file was hard to read and review; a package per step keeps each part small and testable, with no framework or plugin layer |

## Design rules (and the decision behind each)

| Rule | Decided because | Trade-off accepted |
|---|---|---|
| **Every table value is PDF text** | R1: OCR and models change digits; the text layer is exact | Tables on scanned pages fall back to Docling's TableFormer cells |
| **Rules first, LLM only for doubts** (`--table-llm auto`) | Rules are fast, repeatable and testable; in the test PDFs 1 of 53 tables needed a second opinion | Rules are tuned on the test PDFs; new layouts may need new rules |
| **The LLM answers questions, it never writes values** | A table LLM answer is a few integers (header rows, title rows...) checked against the grid; a wrong answer is rejected | Less help from the model on badly broken grids |
| **Vector charts read from the drawing before the vision model** | Exact numbers from the axis fit, no model memory needed | Donut, 3D, gradient bars not covered; they fall back to vision |
| **Everything optional fails soft** | OCR, Ollama, classifier can be missing or broken; text, tables and vector charts must still come out | Warnings instead of hard failures; read the `toCheck` list |
| **Self-check every run** | Silent loss is the worst failure in RAG | A few seconds per document |
| **PaddleOCR with oneDNN off** (`PADDLE_ONEDNN = False`) | PaddlePaddle 3.x's new executor fails with oneDNN on CPU (`ConvertPirAttribute2RuntimeAttribute not support`) | Slower OCR on CPU; turn on with a Paddle build where it works |
| **Default paths next to the script** (`Doc/`, `output/`) | Runs from any folder or machine without editing the code | Use arguments for other locations |

## MinerU as a second engine (UI, M4)

MinerU was rejected for the pipeline for two reasons: the AGPL-3 licence and its preference for a GPU. Both have changed.

- **Licence.** MinerU 4.x uses the MinerU Open Source License, checked in the installed package (`mineru-4.4.6.dist-info/licenses/LICENSE.md`). It is Apache License 2.0 with two added conditions:
  - A separate commercial licence is needed above 100 million monthly active users or USD 20 million monthly revenue.
  - An online service for third parties that is based on MinerU must state, in its interface or public documentation, that MinerU is used.

  Neither condition applies to this local tool. A breach of either ends the licence automatically.
- **CPU.** The 4.x `basic` tier runs small ONNX models on CPU and needs about 2 GB of RAM. On the reference laptop it parsed `sample-tables.pdf` (11 pages, 29 tables) in about 40 s.

**How it is included, and what does not change:**
- MinerU runs only from the local UI (`python -m ui`), as an engine chosen per job: Docling, MinerU or Both. The command-line pipeline and Docling's output do not change.
- MinerU lives in its own environment (`.mineru`, Python 3.12) and is called as a separate program (`mineru-kit parse -f zip`). Its model runtimes therefore never touch the Docling and PaddleOCR dependencies.
- Rule 5 still holds. The UI never passes `--remote`, and it sets `MINERU_TELEMETRY_DISABLED=1` and `MINERU_UPDATE_CHECK_ENABLED=false` (no PyPI version check).
- MinerU's table values come from its models, not from the PDF's text layer, so they do not meet R1 (values from the PDF itself). The UI labels them "values read by MinerU models". For Both jobs it compares the two engines' tables, and it calls only the text-layer check a verification. Agreement between the engines is not proof.
- Version in use: MinerU 4.4.6 (pinned in the README and `ui/NOTES.md`; written into every MinerU `document.json`).

## Licence note

PyMuPDF is **AGPL-3.0**. Internal use is fine; shipping this tool inside a closed-source product or service needs a commercial licence from Artifex, or a switch to pdfplumber / pypdfium2 for the low-level layer. Docling (MIT), PaddleOCR (Apache-2.0), Ollama (MIT) and Qwen2.5 7B (Apache-2.0) have no such restriction. MinerU (optional UI engine) is Apache-2.0 with the two conditions above.
