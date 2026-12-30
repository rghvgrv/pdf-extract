# Pipeline flowchart

`pipeline.process_pdf()` runs seven steps per PDF. Each step is logged with its time and result, and saved under `processing.steps` in `document.json`.

| Step | Module(s) in `pdf_extract/` |
|---|---|
| 1. Parse | `scans.py`, `models.py`, `facts.py` |
| 2. Clean text | `watermarks.py`, `checkboxes.py`, `cleanup.py` |
| 3. Tables | `tables/` (`extract.py` -> `read.py` -> `lines.py`, `words.py`, `grid.py`, `meaning.py`; `output.py`, `merge.py`, `recover.py`) |
| 4. Images + charts | `images.py`, `charts.py`, `signatures.py`, `llm.py` |
| 5. Markdown + contacts | `markdown.py`, `facts.py` |
| 6. Analysis | `analysis.py`, `llm.py`, `prompts.py` |
| 7. Accuracy | `accuracy.py`, `ai_score.py` |

## Overall flow

```mermaid
flowchart TD
    A([extract_pdfs.py inputs]) --> B{Inputs given?}
    B -- no --> B1[INPUT_PDF from config.py,<br/>or Doc/ if it is None]
    B -- yes --> B2[Files / folders, -r for sub-folders]
    B1 --> C[Find PDFs]
    B2 --> C
    C --> D[Load models once:<br/>Docling, OCR on first need]
    D --> E[[For each PDF]]

    E --> S1[1. PARSE]
    S1 --> S2[2. CLEAN TEXT]
    S2 --> S3[3. TABLES]
    S3 --> S4[4. IMAGES + CHARTS]
    S4 --> S5[5. MARKDOWN + CONTACTS]
    S5 --> S6{6. ANALYSIS<br/>--no-llm?}
    S6 -- no --> S6a[qwen2.5:7b type, title,<br/>one-sentence summary, key facts]
    S6 -- yes --> S7
    S6a --> S7[7. ACCURACY CHECK]
    S7 --> W[Write document.md, document.json,<br/>analysis.json, tables/, charts/,<br/>images/, table_chunks.jsonl,<br/>text_chunks.jsonl]
    W --> E
    E -- all done --> Z([batch_summary.json])
```

## 1. Parse

```mermaid
flowchart TD
    P0[Open with PyMuPDF] --> P1{Encrypted?}
    P1 -- yes --> PX[Stop: error for this PDF]
    P1 -- no --> P1a[Turned and sideways pages set upright;<br/>a page whose font has no letter map counts as a scan]
    P1a --> P2{Page has fewer than<br/>50 characters of text,<br/>and is not blank or a short text page?}
    P2 -- no, digital page --> P5
    P2 -- yes, scanned page --> P3{--scan-ocr}
    P3 -- paddle, default --> P4[Render 300 dpi -> dark page turned over -> deskew -> flatten lighting<br/>-> denoise -> best rotation -> RapidOCR<br/>-> invisible text layer -> scans_cleaned.pdf]
    P4 -. clean-up fails .-> P4c[Original page kept,<br/>listed in quality.toCheck]
    P4c --> P5
    P3 -- docling --> P4b[Docling page OCR]
    P4 --> P5
    P4b --> P5[Docling: layout model, reading order,<br/>TableFormer boxes, picture classifier]
    P5 -. refuses a damaged file .-> P5a[File drawn anew from what can be read,<br/>listed in quality.toCheck]
    P5a --> P5
    P5 --> P6[PDF facts: metadata, outline, links,<br/>form fields, comments, attachments]
```

## 2. Clean text

```mermaid
flowchart LR
    C0[Docling text items] --> C1[Watermarks:<br/>rotated / faint / tiled / repeated spans removed;<br/>a lone grey PAID is kept, to check]
    C1 --> C1a[Checkboxes as ☑ / ☐, lines to write on as ____<br/>and form field values their labels, by place on the page]
    C1a --> C2[Headers, footers, page numbers:<br/>repeated in the same place -> out of the body;<br/>one line of a repeated amount stays]
    C2 --> C3[Paragraphs split across<br/>columns or pages joined]
    C3 --> C3a[Formulas kept as plain text, to check;<br/>two-column order: gaps from paragraphs only,<br/>a heading goes with the full-width text under it]
    C3a --> C4[Characters: ligatures, hyphens,<br/>letter-spacing, line-break compounds]
```

## 3. Tables

Every value is the PDF's own text. Docling only says *where* a table is; the grid and its meaning come from the PDF's words, lines and fills.

```mermaid
flowchart TD
    T0[Docling table boxes] --> T1[Grow box to the whole ruled area<br/>if Docling cut it short]
    T1 --> T2{Two tables side by side<br/>in one box?}
    T2 -- yes --> T2a[Split at the empty column band]
    T2 -- no --> T3
    T2a --> T3[Words from PyMuPDF:<br/>watermarks / faint text out, superscripts,<br/>math minus, rotated headers]
    T3 --> T4{Drawn rules?}
    T4 -- yes --> T5[Columns and rows from lines;<br/>merged cells where lines stop]
    T4 -- no --> T6[Columns from white space and number columns,<br/>currency signs with their number,<br/>rows from text lines]
    T5 --> T7[Rules decide meaning:<br/>title rows, header rows, field list,<br/>wrapped rows, from bold / fills / rules / types]
    T6 --> T7
    T7 --> T8{Rules unsure and<br/>--table-llm auto?}
    T8 -- no --> T10
    T8 -- yes --> T9[qwen2.5vl:7b sees the table image +<br/>grid text, answers only: title rows,<br/>header rows, field list, wrapped rows]
    T9 --> T9a{Answer fits the grid?}
    T9a -- yes --> T10
    T9a -- no --> T9b[Keep the rules' decision,<br/>flag low confidence]
    T9b --> T10[Assemble columns + rows;<br/>caption, notes, footnotes]
    T3 -. no grid of 2x2 .-> TD[Fall back to Docling's own<br/>TableFormer cells]
    TD --> T10
    T10 --> T11[Recover tables Docling missed:<br/>ruled areas, column-aligned text,<br/>form fields on lines or in boxes;<br/>not in figures, prose or author blocks;<br/>words outside the table stay as text]
    T11 --> T12[Merge tables continuing on the next page,<br/>unless there is text between them<br/>(not: continued captions, carried-forward lines)]
    T12 --> T13[CSV + JSON per table,<br/>RAG chunks <= 2000 chars, header repeated]
```

## 4. Images and charts

```mermaid
flowchart TD
    I0[Docling picture] --> I1{Shorter side < 64 px<br/>and not logo / signature / code?}
    I1 -- yes --> IS[status tiny, not saved]
    I1 -- no --> I2{Background, scan of the page,<br/>repeated or decorative?}
    I2 -- yes --> IK[images/skipped/]
    I2 -- no --> I3[Save images/image_N.png]
    I3 --> I4{Drawn as vectors?<br/>axes, bars, wedges, markers}
    I4 -- yes --> I5[Read chart from the drawing:<br/>axis fit from tick labels, bars, stacks,<br/>pie slice areas, line / scatter points]
    I4 -- no --> I6
    I5 --> I6[Text: the PDF's own words of a drawn figure,<br/>else OCR; QR / barcodes]
    I6 --> I7{--no-vision?}
    I7 -- yes --> I9
    I7 -- no --> I8[qwen2.5vl:7b: description, kind;<br/>chart data only if no vector chart]
    I8 --> I9[Chart CSV + JSON, chart RAG chunk]
```

## 5 to 7. Markdown, analysis, accuracy

```mermaid
flowchart TD
    M0[Docling markdown per page] --> M1[Swap in our tables,<br/>image descriptions, chart data]
    M1 --> M2[document.md + e-mails / URLs]
    M2 --> A0{Text <= 13,402 characters<br/>or --fast?}
    A0 -- yes --> A2[1 call: analysis prompt]
    A0 -- no --> A1[Key facts: 1 call per page group<br/>of <= 13,402 characters]
    A1 --> A2b[1 final call with outline<br/>and the start of the text]
    A2 --> Q0
    A2b --> Q0[Accuracy: PDF words found in document.md per page,<br/>OCR confidence, table confidence,<br/>key facts found in the text]
    Q0 -- AI output --> Q2[AI score: numbers and names looked up,<br/>key facts with their label beside the value]
    Q2 --> Q1
    Q0 --> Q1[quality.toCheck list<br/>in document.json and the console]
    Q1 --> Q3[Doubts about a page, table or chart<br/>into the metadata of its RAG chunks]
```
