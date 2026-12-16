# UI build notes

## Preflight

Run 2026-12-16 22:10 by `tools/preflight.py` on Windows-10-10.0.26300-SP0.

| # | Check | Result | Found | Fix |
| --- | --- | --- | --- | --- |
| 1 | Python | PASS | python 3.10.11 64bit; uv run python 3.10.11 64-bit | - |
| 2 | uv | PASS | uv 0.13.14 (4cfccfead 2026-12-10 x86_64-pc-windows-msvc); uv lock --check: Resolved 213 packages in 2ms | - |
| 3 | Project environment | PASS | exit 0: Checked 145 packages in 11ms | - |
| 4 | Baseline tests | PASS | exit 0: all checks passed | - |
| 5 | Ollama installed | PASS | ollama version is 0.40.22 | - |
| 6 | Ollama running | PASS | answered, 3 models | - |
| 7 | Models | PASS | found: qwen2.5:7b, qwen2.5vl:7b | - |
| 8 | Node.js | PASS | node v24.15.0; npm 11.12.1 | - |
| 9 | Disk | PASS | 232 GB free on D:\ | - |
| 10 | Git | FAIL | 2 uncommitted: IMPLEMENTATION_PLAN.md, tools/; on default branch `main` | Commit or stash; create a branch (`git switch -c ui-build`) |
