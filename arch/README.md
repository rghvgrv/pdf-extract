# Architecture

| Document | What it answers |
|---|---|
| [flowchart.md](flowchart.md) | How a PDF flows through the pipeline, step by step, with every branch |
| [decisions.md](decisions.md) | Why each library was chosen over the alternatives, and the design rules behind the pipeline |
| [llm-usage.md](llm-usage.md) | Where an LLM is used, what it is allowed to decide, and the maximum tokens it can consume |

## In one paragraph

`extract_pdfs.py` is a local, single-process batch pipeline. **Docling** finds the layout (where the text blocks, tables and pictures are, and in which order). **PyMuPDF** gives the PDF's own characters, lines and vector drawings, so every table value and every vector-chart number comes straight from the file, never from OCR or a model. **PaddleOCR** reads scanned pages and pictures. **Ollama** runs two local models, used only where the PDF itself cannot answer: `qwen2.5:7b` for the summary / key facts and `qwen2.5vl:7b` for picture descriptions, raster charts and table layouts the rules are unsure of. Every optional part fails soft: without OCR or Ollama the text, tables and vector charts are the same. Each run ends with a self-check of how much of the PDF reached the output.

## Components

```mermaid
flowchart LR
    PDF[(PDF files)] --> CLI[extract_pdfs.py<br/>CLI + batch loop]
    CLI --> DL[Docling<br/>layout, reading order,<br/>TableFormer, picture classifier]
    CLI --> MU[PyMuPDF<br/>chars, fonts, colours,<br/>lines, vector drawings, render]
    CLI --> CV[OpenCV<br/>scan clean-up, QR / barcodes]
    CLI --> PO[PaddleOCR<br/>scans + picture text]
    CLI -. optional .-> OL[Ollama, local<br/>qwen2.5:7b text<br/>qwen2.5vl:7b vision]
    CLI --> OUT[(output/date-time/Doc_name<br/>document.md / .json, tables, charts,<br/>images, table_chunks.jsonl)]
    OUT --> RAG[RAG index<br/>outside this project]
```

## Runtime facts

| Item | Value |
|---|---|
| Process model | one process, PDFs one after another; models loaded once per batch |
| Network | none at run time (Docling and PaddleOCR download their models on first use; Ollama is `localhost`) |
| Input | PDF files or folders as arguments; default `Doc/` next to the script |
| Output | `output/<date-time>/` next to the script, one folder per PDF plus `batch_summary.json` |
| Configuration | `CONFIG` block at the top of `extract_pdfs.py`, plus CLI flags |
| Tests | `test_extract_pdfs.py` (regression), `evaluate_extraction.py` (scores a run against `Doc/table_structures_test.pdf`) |
| Time, CPU only | 1 to 3 min per 10 pages without Ollama; the LLM adds 3 to 12 min per document |
