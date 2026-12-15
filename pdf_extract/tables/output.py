"""Table cells, Docling's own reading, markdown and RAG chunks."""
import re

from pdf_extract.text import fix_chars, page_range


# ----------------------------------------------------------------------
# Docling's own reading - kept only when no grid can be built
# ----------------------------------------------------------------------

def cell_text(value):
    if value is None or (isinstance(value, float) and value != value):   # NaN
        return ""
    return re.sub(r"\s+", " ", fix_chars(str(value))).strip()


def is_generic_header(name, index=None):
    """Docling names header-less columns 0, 1, 2... A number is generic only
    when it is the column's own position, so real headers such as "2024" stay."""
    name = cell_text(name)
    if not name or re.fullmatch(r"col(?:umn)?\s*\d+|none|nan", name, re.I):
        return True
    return index is not None and name.isdigit() and int(name) in (index, index + 1)


def clean_table(columns, rows):
    columns = [cell_text(c) for c in columns]
    width = max([len(columns)] + [len(r) for r in rows]) if (columns or rows) else 0
    columns += [""] * (width - len(columns))
    rows = [[cell_text(c) for c in r] + [""] * (width - len(r)) for r in rows]
    rows = [r for r in rows if any(r)]
    keep = [j for j in range(width) if not is_generic_header(columns[j], j) or any(r[j] for r in rows)]
    columns, rows = [columns[j] for j in keep], [[r[j] for j in keep] for r in rows]
    columns = [c if not is_generic_header(c, j) else f"Column {j + 1}" for j, c in enumerate(columns)]
    return columns, rows


def docling_table(item, doc):
    grid = item.data.grid
    if not grid:
        return [], []

    def text_of(cell):
        try:
            return cell._get_text(doc=doc)
        except Exception:
            return cell.text or ""

    header_rows = 0
    for row in grid:
        if row and any(getattr(c, "column_header", False) for c in row) and \
                all(getattr(c, "column_header", False) or not (c.text or "").strip() for c in row):
            header_rows += 1
        else:
            break
    width = max(len(r) for r in grid)
    columns = []
    for j in range(width):
        parts = []
        for i in range(header_rows):
            if j < len(grid[i]):
                t = cell_text(text_of(grid[i][j]))
                if t and (not parts or parts[-1] != t):
                    parts.append(t)
        columns.append(" / ".join(parts))
    return columns, [[text_of(c) for c in row] for row in grid[header_rows:]]


def table_to_markdown(columns, rows):
    def esc(t):
        return str(t).replace("|", "\\|").replace("\n", " ")
    lines = ["| " + " | ".join(esc(c) for c in columns) + " |",
             "|" + "|".join("---" for _ in columns) + "|"]
    return "\n".join(lines + ["| " + " | ".join(esc(c) for c in r) + " |" for r in rows])


TABLE_CHUNK_CHARS = 2000         # one RAG chunk; a longer table is split by rows, header repeated


def table_chunks(tables, source):
    """RAG chunks, one per table (or per run of rows of a long one): caption,
    where it is from, the table as markdown with its header, and its notes -
    each chunk readable on its own."""
    out = []
    for i, t in enumerate(tables, 1):
        pages = page_range([t["page"], t["pageEnd"]])
        head = f"{t['caption'] or f'Table {i}'}\n(table from {source}, page {pages})"
        notes = "\n".join(t.get("footnotes", []))
        notes = f"\n\nNotes:\n{notes}" if notes else ""
        # room for " - part 12 of 34" and the blank line after the heading
        budget = TABLE_CHUNK_CHARS - len(head) - 20 - len(notes) - len(table_to_markdown(t["columns"], []))
        parts, size = [[]], 0
        for r in t["rows"]:
            line = len(" | ".join(map(str, r))) + 5          # this row's markdown line
            if parts[-1] and size + line > budget:
                parts.append([])
                size = 0
            parts[-1].append(r)
            size += line
        for k, rows in enumerate(parts, 1):
            more = f" - part {k} of {len(parts)}" if len(parts) > 1 else ""
            out.append({"id": f"{source}#table-{i}" + (f"-{k}" if len(parts) > 1 else ""),
                        "text": f"{head}{more}\n\n{table_to_markdown(t['columns'], rows)}{notes}",
                        "metadata": {"source": source, "type": "table", "tableNumber": i, "caption": t["caption"],
                                     "pages": pages, "part": k, "parts": len(parts), "columns": t["columns"],
                                     "rows": len(rows), "confidence": t["confidence"]}})
    return out


CONFIDENCE_ORDER = {"low": 0, "medium": 1, "high": 2}
