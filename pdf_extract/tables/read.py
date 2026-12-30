"""Layers 2-6 for one table."""
import re

from pdf_extract.config import TABLE_LLM_MODEL, TABLE_MIN_COLS, TABLE_MIN_ROWS
from pdf_extract.tables.lines import CONTINUED_RE
from pdf_extract.tables.words import table_words, text_lines
from pdf_extract.tables.grid import build_grid
from pdf_extract.tables.meaning import ask_table_meaning, assemble, check_meaning, decide_meaning


# ----------------------------------------------------------------------
# Layers 2-6 for one table
# ----------------------------------------------------------------------

def read_table(page, page_no, box, ctx, cols=None):
    """One table, from words and lines to columns and rows. None if no grid
    of at least 2 x 2 can be built. cols: column left edges to use (build_grid)."""
    info = ctx["page"](page_no)
    words = table_words(page, box, ctx["wm"], info["fills"], info["boxes"])
    # a "Continued" line is a page marker, not part of the table
    marker_lines = [ln for ln in text_lines(words) if CONTINUED_RE.match(" ".join(w.text for w in ln))]
    if marker_lines:
        drop = {id(w) for ln in marker_lines for w in ln}
        words = [w for w in words if id(w) not in drop]
    grid = build_grid(box, words, info["segs"], cols)
    if grid is None or grid.n_cols < TABLE_MIN_COLS or grid.n_rows < TABLE_MIN_ROWS:
        return None
    rules = decide_meaning(grid, info["fills"], info["segs"]["h"])
    decision = dict(rules)
    mode = ctx["settings"].table_llm if ctx["settings"] is not None else "off"
    llm = {"status": "not needed"}
    flags = []
    ask = mode == "always" or (mode == "auto" and rules["uncertain"])
    if ask and ctx["llm_down"]:
        llm = {"status": "unavailable", "askedBecause": rules["uncertain"] or ["always on"]}
    elif ask:
        model = ctx["settings"].vision_model if ctx["settings"] is not None else TABLE_LLM_MODEL
        reply, error = ask_table_meaning(page, grid, ctx["run"], model)
        llm = {"askedBecause": rules["uncertain"] or ["always on (--table-llm always)"], "model": model}
        if error and error.startswith("no answer"):
            ctx["llm_down"] = True
            ctx["run"].warn(f"page {page_no}: {error} - tables are decided by rules only from here "
                            f"(is Ollama running, '{model}' pulled?)")
            llm.update(status="unavailable", reasons=[error])
        elif error:
            llm.update(status="rejected", reasons=[error])
        else:
            answer, why = check_meaning(reply, grid, rules)
            llm["answer"] = reply
            if answer is None:
                llm.update(status="rejected", reasons=[f"answer doesn't fit the grid: {why}"])
            else:
                changed = [k for k in ("titleRows", "headerRows", "layout", "groups") if answer[k] != rules[k]]
                if answer["continuations"]:
                    changed.append("continuationRows")
                corrected = answer.pop("corrected", None)
                decision.update(answer)
                llm.update(status="used", changed=changed)
                if corrected:
                    llm["corrected"] = corrected
    confidence = "high"
    if rules["uncertain"]:
        if llm["status"] == "used":
            confidence = "high" if not llm.get("changed") and not llm.get("corrected") else "medium"
        else:
            confidence = "low"
            flags += rules["uncertain"]
            if llm["status"] in ("unavailable", "rejected"):
                flags.append(f"the LLM could not settle it ({'; '.join(llm.get('reasons', [llm['status']]))})")
    columns, rows, title, fields = assemble(grid, decision["titleRows"], decision["headerRows"],
                                            decision["layout"], set(decision["continuations"]),
                                            decision.get("groups", {}), keep_empty=bool(cols))
    marker = [r for r in rows if CONTINUED_RE.match(" ".join(x for x in r[1 if columns[0] == "Group" else 0:] if x))]
    rows = [r for r in rows if r not in marker]
    # a rule typed as text ("-------  ------") is not a row
    rows = [r for r in rows if not all(re.fullmatch(r"[-=_.\s]{3,}", x) for x in r if x) or not any(r)]
    marker = marker or marker_lines
    # a sentence across the columns under the last row: a note, not a row
    notes = []
    for r in range(grid.n_rows - 1, 0, -1):
        cs = [c for c in grid.cells if c.row == r and c.words]
        if not (rows and len(cs) == 1 and cs[0].colspan >= 2 and len(cs[0].words) >= 6
                and [x for x in rows[-1] if x] == [cs[0].text]):
            break
        notes.insert(0, cs[0].text)
        rows = rows[:-1]
    if len(columns) < TABLE_MIN_COLS or not rows:
        return None
    merged = [c for c in grid.cells if c.words and (c.rowspan > 1 or c.colspan > 1)]
    col_x = [min((c.bbox[0] for c in grid.cells if c.col == j), default=0) for j in range(grid.n_cols)]
    return {"columns": columns, "rows": rows, "title": title, "fields": fields,
            "layout": {"layout": decision["layout"], "titleRows": decision["titleRows"],
                       "headerRows": decision["headerRows"], "groupRows": len(decision.get("groups", [])),
                       "evidence": rules["evidence"],
                       **({"fields": fields} if fields else {})},
            "method": f"columns from {grid.columns_from}, rows from {grid.rows_from}",
            "continues": bool(marker), "colX": col_x,
            "grid": {"rows": grid.n_rows, "columns": grid.n_cols, "mergedCells": len(merged),
                     "wrappedLinesJoined": grid.joined_lines + len(decision["continuations"]),
                     "bbox": [round(v, 1) for v in grid.bbox]},
            "confidence": confidence, "flags": flags, "llm": llm, "notes": notes,
            # merged grid cells [row, col, rowspan, colspan] in grid rows; the first
            # gridHeaderRows grid rows became title / header rows
            "spans": [[c.row, c.col, c.rowspan, c.colspan] for c in grid.cells if c.rowspan > 1 or c.colspan > 1],
            "gridHeaderRows": decision["titleRows"] + decision["headerRows"]}
