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
