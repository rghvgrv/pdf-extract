"""Synthetic tables for the comparison tests: no PDFs and no MinerU needed."""
import random

from ui.engines.compare import make_unit

W, H = 612.0, 792.0
TOP, BOTTOM = 50.0, 750.0


def page_info(pages=range(1, 30)):
    return {p: {"width": W, "height": H, "top": TOP, "bottom": BOTTOM} for p in pages}


def table(engine, uid, page, header, rows, box=(72, 100, 540, 300), spans=None):
    """One table on one page."""
    return make_unit(engine, uid, [{"page": page, "bbox": list(box), "rowStart": 0, "rowCount": len(rows)}],
                     header, rows, 1, spans)


def merged(engine, uid, header, rows, pieces):
    """One table over several pages; pieces: [(page, row_count, box)]."""
    parts, start = [], 0
    for page, n, box in pieces:
        parts.append({"page": page, "bbox": list(box), "rowStart": start, "rowCount": n})
        start += n
    return make_unit(engine, uid, parts, header, rows, 1, [])


def split(engine, prefix, header, rows, pieces, repeat_header=True, first=1):
    """The same table as one table per page. Without a repeated header, a later table's first row
    is a data row (read as its header, as both engines do)."""
    out, start = [], 0
    for k, (page, n, box) in enumerate(pieces):
        chunk = rows[start:start + n]
        start += n
        if k == 0 or repeat_header:
            out.append(table(engine, f"{prefix}{first + k}", page, header, chunk, box, []))
        else:
            out.append(table(engine, f"{prefix}{first + k}", page, chunk[0], chunk[1:], box, []))
    return out


def rows(n, seed=0, cols=3):
    """n data rows: a text column, then number columns."""
    rnd = random.Random(seed)
    return [[f"Item {seed}-{i}"] + [f"{rnd.randint(10, 99999):,}" for _ in range(cols - 1)] for i in range(n)]


BOTTOM_BOX = (72, 420, 540, 740)      # a table reaching the bottom of the text area
TOP_BOX = (72, 55, 540, 380)          # a table starting at the top of the next page
