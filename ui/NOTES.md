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
