# Where the LLM is used, and how many tokens it can consume

Two local models run through Ollama. Prompts: `pdf_extract/prompts.py`; calls and token counting: `pdf_extract/llm.py` (the table call is in `pdf_extract/tables/meaning.py`). There are **three places** that call them, and each one is optional. Everything else is deterministic code: text, table values, vector-chart numbers, OCR and the accuracy check never pass through a language model.

| # | Where (function) | Model | When it runs | What it may decide | What it may **not** do |
|---|---|---|---|---|---|
| 1 | Step 6, `analysis.analyse()` -> `llm.ask_llm_json()` | `qwen2.5:7b` | every PDF, unless `--no-llm` | title, type (one of `prompts.DOCUMENT_TYPES`), issuer, date, one-sentence summary, key facts | change the extracted text; every key fact is checked against the text and flagged if the value is not found or does not stand beside its label; numbers and names of the summary are looked up too (`ai_score.py`) |
| 2 | Step 4, `images.process_images()` -> `llm.ask_vision()` | `qwen2.5vl:7b` | every kept picture (not tiny, background, repeated or decorative), unless `--no-vision`; not for a picture already read without a model: a vector chart, a decoded QR / barcode, a logo with OCR text (`images.vision_not_needed()`) | picture description and kind; chart data **only for raster charts** (a vector chart is read from its drawing) | overwrite vector-chart data; raster-chart values are marked as estimated |
| 3 | Step 3, `tables/read.read_table()` -> `tables/meaning.ask_table_meaning()` | `qwen2.5vl:7b` | only tables the rules are unsure of (`--table-llm auto`, default); every table with `always`; never with `off` or `--no-vision` | how many title rows and header rows, field list or not, which rows are wrapped text | write or change a cell; the answer is a few integers, rejected if it doesn't fit the grid |

```mermaid
flowchart LR
    subgraph det[Deterministic, no LLM]
        T[Text + cleaning]
        V[Table values]
        C[Vector charts]
        O[OCR]
        Q[Accuracy check]
    end
    subgraph llm[LLM, optional]
        A[1. Analysis<br/>qwen2.5:7b]
        P[2. Pictures<br/>qwen2.5vl:7b]
        S[3. Unsure table layouts<br/>qwen2.5vl:7b]
    end
    T --> A
    P -. raster charts only .-> C
    S -. integers, checked .-> V
    A -. key facts, numbers, names verified .-> Q
    P -. descriptions verified .-> Q
```

## Token limits per call

All calls use `num_ctx = 8192` (`LLM_CONTEXT_TOKENS`): **no single call can go above 8,192 tokens** (input + output). Temperature is 0, so the same input gives the same answer.

| Call | Input | Output cap | Max per call |
|---|---|---|---|
| 1. Analysis (`qwen2.5:7b`) | document text <= **6,092** estimated tokens (`MAX_PROMPT_TOKENS`) + prompt template ~170 to 330 | **1,500** (`LLM_ANSWER_TOKENS`) | ~7,900, hard cap 8,192 |
| 2. Picture (`qwen2.5vl:7b`) | image <= 1024 px long side = **<= ~1,370** image tokens (Qwen2.5-VL: one token per 28 x 28 px) + prompt ~400 | **2,000** (`VISION_ANSWER_TOKENS`) | ~3,800 |
| 3. Table layout (`qwen2.5vl:7b`) | image <= 1280 px long side = **<= ~2,120** image tokens (500 to 900 for a wide table) + prompt ~300 + grid text, <= 40 rows | **300** | typically 1,500 to 5,000, hard cap 8,192 |

### How the analysis stays inside the context

Ollama does not fail when a prompt is too long: it silently cuts it. So the text is budgeted before each call.

- **Token estimate** (`text.token_estimate()`): Qwen's tokenizer makes every digit, and most non-ASCII characters (✓, €, ²), a token of its own. Estimate = digits + non-ASCII + other characters / 3.0. Measured on `table_structures_test.pdf`, this was **within 1 %** of Ollama's own count (22,782 estimated vs 22,745 counted). The old rule of "3.5 characters per token" was off by 2.5x on table-heavy text, which cut 3 of 3 prompts and made the model answer "type: unknown".
- **Padding removed** (`markdown.llm_text()`): padded markdown table cells (`|    345 |`) are collapsed before sending, because spaces cost tokens and carry no meaning.
- **Page groups** (`analysis.group_pages()`): pages are packed into groups of <= 6,092 estimated tokens. A page larger than that is split at paragraphs.
- **Calls per document**:
  - text <= 6,092 tokens, or `--fast`: **1 call**
  - longer: **1 call per page group + 1 final call**. A group call gives key facts only. The final call sees the outline, PDF properties / logos / bookmarks and the start of the text, trimmed to fit by `text.fit_tokens()`; title, type and the one-sentence summary come from it.
- If a prompt still comes out larger than planned, the run logs `prompt larger than planned, its end may be cut`.
- **Answers cut at the 1,500-token limit** (many key facts): `llm.close_cut_json()` keeps the answer up to its last complete value instead of dropping the whole reply, and the run logs it. The prompts also ask for at most 15 key facts, one value each, so facts can be checked against the text; the 7B model doesn't always keep to the limit. The limit is per call: the merged list of a long document has none, so that no page's facts are left out silently.

## Maximum tokens per document

```
max tokens  <=  8,192 x A   +   3,800 x P   +   8,192 x T

A = analysis calls   = 1                         if text <= 6,092 tokens, or --fast
                     = page groups + 1           otherwise           (0 with --no-llm)
P = pictures kept    (not tiny / background / repeated / decorative, and not a vector chart,
                      decoded code or logo with OCR text)  (0 with --no-vision; 0 on a re-run: cached)
T = tables the rules are unsure of (all tables with --table-llm always; 0 with off or --no-vision;
    0 on a re-run: answers are cached in output/.table_llm_cache)
A is 0 on a re-run too: analysis and picture answers are cached in output/.llm_cache
(key: model + prompt + picture + options; delete the folder to ask afresh)
```

| Document | A | P | T | Upper bound | Measured |
|---|---|---|---|---|---|
| `embedded-images-tables.pdf`, 1 page, 2 pictures | 1 | 2 | 0 | ~15,800 | analysis 1,306 in + 573 out (vision could not load: memory) |
| `sample-tables.pdf`, 11 pages, 29 tables | 1 | 0 | 0 | 8,192 | 6,313 in + 672 out |
| `table_structures_test.pdf`, 11 pages, 23 tables | 5 | 1 | 1 | ~53,000 | see below |
| 100-page text report (~300k characters), 40 pictures, 5 unsure tables | 17 | 40 | 5 | ~330,000 | - |
| same report with `--fast` | 1 | 40 | 5 | ~200,000 | - |

`table_structures_test.pdf`, analysis only (the vision model could not load):

| Budget rule | Calls | Input | Output | Result |
|---|---|---|---|---|
| 3.5 characters / token (old) | 3 | 24,461 | 1,451 | every prompt cut at the context, type "unknown" |
| 2.2 characters / token | 4 | 22,745 | 4,318 | 1 prompt over budget, type "Test Document", 16 key facts |
| token estimate (current) | 5 | ~22,800 estimated, largest prompt ~6,260 | - | every prompt inside the 6,692-token input limit (prompts replayed offline; live run not timed) |

Pictures dominate long documents. For RAG ingestion where descriptions aren't needed, `--no-vision` removes P and T entirely; `--fast` keeps A at 1.

## Cost and time

- **Money: 0.** Everything runs locally. If the same calls went to a paid API, use the upper bound above times the price per token.
- **Time** is the real cost on CPU. Measured on this laptop (CPU only, 16 GB RAM): analysis 3 to 31 min per document, depending on calls and memory pressure. The vision model needs 6 to 10 GB of free RAM; when it's not available, the call fails, the run says so, and text, tables and vector charts are unaffected.
- Every run records its real usage in `document.json`:

```json
"processing": {
  "tokens": {
    "input": 22745, "output": 4318,
    "byUse": {
      "analysis": {"calls": 4, "input": 22745, "output": 4318},
      "pictures": {"calls": 0, "input": 0, "output": 0},
      "tables":   {"calls": 0, "input": 0, "output": 0}
    }
  }
}
```

(`byUse` lists only the uses that ran.)

## Settings

| Constant in `pdf_extract/config.py` | Default | Effect |
|---|---|---|
| `TEXT_MODEL`, `VISION_MODEL` | `qwen2.5:7b`, `qwen2.5vl:7b` | any Ollama model can be swapped in |
| `LLM_CONTEXT_TOKENS` | 8192 | context per call; larger = fewer analysis calls, more RAM |
| `LLM_ANSWER_TOKENS` | 1500 | analysis answer cap |
| `VISION_ANSWER_TOKENS` | 2000 | picture answer cap (chart data can be long) |
| `CHARS_PER_TOKEN` | 3.0 | non-digit ASCII characters per token in the estimate |
| `PROMPT_TEMPLATE_TOKENS` | 600 | room kept for the instructions around the text |
| `VISION_MAX_SIDE_PX` | 1024 | picture size sent to the vision model |
| `TABLE_LLM_IMAGE_MAX_SIDE`, `TABLE_LLM_MAX_ROWS` | 1280, 40 | table image size and rows shown |
