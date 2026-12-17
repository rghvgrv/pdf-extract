"""MinerU output -> the Docling pipeline's folder shape (8.4), so Results and Export work unchanged.

Reads raw/middle_json.json (MinerU 4.4.6 writes docvortex.middle 2.0): pages of blocks with boxes
on a 0-1 scale and table bodies as HTML. Writes document.md, tables/table_N.json|csv, images/ and
document.json. Table values are MinerU's own (read by its models); nothing here changes a value
apart from turning HTML markup into text.
"""
import csv
import html
import json
import re
import shutil
import time
from html.parser import HTMLParser
from pathlib import Path

from ui import config

MINERU_NOTE = "values read by MinerU models"


# ---------------------------------------------------------------- HTML tables

class TableParser(HTMLParser):
    """rows of {text, rowspan, colspan, header}; <th> or <thead> marks a header cell."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows, self.cell, self.head, self.sup = [], None, False, 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "thead":
            self.head = True
        elif tag == "tr":
            self.rows.append([])
        elif tag in ("td", "th"):
            if not self.rows:
                self.rows.append([])
            self.cell = {"text": "", "rowspan": max(1, int(a.get("rowspan") or 1)),
                         "colspan": max(1, int(a.get("colspan") or 1)), "header": tag == "th" or self.head}
        elif tag == "sup" and self.cell is not None:
            self.cell["text"] += " ["            # footnote marker, written as the Docling pipeline does
            self.sup += 1
        elif tag == "br" and self.cell is not None:
            self.cell["text"] += " "

    def handle_endtag(self, tag):
        if tag == "thead":
            self.head = False
        elif tag in ("td", "th") and self.cell is not None:
            self.cell["text"] = re.sub(r"\s+", " ", self.cell["text"]).strip()
            self.rows[-1].append(self.cell)
            self.cell = None
        elif tag == "sup" and self.cell is not None and self.sup:
            self.cell["text"] = self.cell["text"].rstrip() + "]"
            self.sup -= 1

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"] += data


def parse_table(body_html):
    """{cells, spans, spanFill, grid, headerRows, headerFrom} from one HTML table body.
    cells keep the original structure; grid expands every span with its anchor's text."""
    p = TableParser()
    p.feed(body_html or "")
    taken, cells = {}, []
    for r, row in enumerate(p.rows):
        c = 0
        for cell in row:
            while (r, c) in taken:
                c += 1
            cells.append({"row": r, "col": c, **cell})
            for dr in range(cell["rowspan"]):
                for dc in range(cell["colspan"]):
                    taken[(r + dr, c + dc)] = len(cells) - 1
            c += cell["colspan"]
    n_rows = max((r for r, _ in taken), default=-1) + 1
    n_cols = max((c for _, c in taken), default=-1) + 1
    grid = [[cells[taken[(r, c)]]["text"] if (r, c) in taken else "" for c in range(n_cols)] for r in range(n_rows)]
    span_fill = sorted([r, c] for (r, c), i in taken.items() if (cells[i]["row"], cells[i]["col"]) != (r, c))
    spans = [[x["row"], x["col"], x["rowspan"], x["colspan"]] for x in cells if x["rowspan"] > 1 or x["colspan"] > 1]
    header_rows = 0
    for r in range(n_rows):
        if all(cells[taken[(r, c)]]["header"] for c in range(n_cols) if (r, c) in taken):
            header_rows += 1
        else:
            break
    header_from = "th"
    if header_rows == 0 and n_rows > 1:
        header_rows, header_from = 1, "first row"   # MinerU marks no <th>: take the first row, as Docling does
    return {"cells": cells, "spans": spans, "spanFill": span_fill, "grid": grid,
            "headerRows": header_rows, "headerFrom": header_from}


def header_names(grid, header_rows):
    names = []
    for c in range(len(grid[0]) if grid else 0):
        parts = []
        for r in range(header_rows):
            if grid[r][c] and grid[r][c] not in parts:
                parts.append(grid[r][c])
        names.append(" ".join(parts) or f"Column {c + 1}")
    return names


# ---------------------------------------------------------------- boxes and text

def bbox_scale(blocks):
    """MinerU 4.4.6 writes 0-1 boxes; older versions documented 0-1000."""
    values = [v for b in blocks for v in (b.get("bbox") or [])]
    return 1.0 if values and max(values) <= 1.0 else 1000.0


def to_points(bbox, width, height, scale):
    x0, y0, x1, y1 = bbox
    return [round(x0 / scale * width, 1), round(y0 / scale * height, 1),
            round(x1 / scale * width, 1), round(y1 / scale * height, 1)]


def block_text(block):
    """All text of a block and its children, table HTML stripped to its cell text."""
    content = block.get("content")
    if isinstance(content, str):
        if "<table" in content:
            return " ".join(" ".join(row) for row in parse_table(content)["grid"])
        return html.unescape(re.sub(r"<[^>]+>", " ", content))
    if isinstance(content, list):
        return " ".join(block_text(c) for c in content if isinstance(c, dict))
    return ""


def children(block, kind):
    return [c for c in block.get("content") or [] if isinstance(c, dict) and c.get("type") == kind]


# ---------------------------------------------------------------- convert

def write_csv(path, columns, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(columns)
        w.writerows(rows)


def convert(raw_dir, out_dir, pdf_path, tier, mineru_version=None):
    """Write the Docling folder shape into out_dir from MinerU's raw output; returns document.json."""
    import pymupdf
    from pdf_extract.text import make_unique, page_range

    raw_dir, out_dir = Path(raw_dir), Path(out_dir)
    middle = json.loads((raw_dir / "middle_json.json").read_text(encoding="utf-8"))
    version = mineru_version or middle.get("metadata", {}).get("producer", {}).get("version")
    for sub in ("tables", "images"):
        (out_dir / sub).mkdir(parents=True, exist_ok=True)

    with pymupdf.open(pdf_path) as pdf:
        sizes = [(p.rect.width, p.rect.height) for p in pdf]
    blocks = [b for p in middle["pages"] for b in p["blocks"]]
    scale = bbox_scale(blocks)

    tables, images = [], []
    for page in middle["pages"]:
        number = page["page_idx"] + 1
        w, h = sizes[page["page_idx"]]
        for block in page["blocks"]:
            if block.get("type") == "table":
                bodies = children(block, "table_body")
                if not bodies:
                    continue
                body = bodies[0]
                t = parse_table(body.get("content") if isinstance(body.get("content"), str) else "")
                if not t["grid"]:
                    continue
                n = len(tables) + 1
                box = to_points(body.get("bbox") or block["bbox"], w, h, scale)
                columns = header_names(t["grid"], t["headerRows"])
                keys = make_unique(columns)
                rows = t["grid"][t["headerRows"]:]
                caption = " ".join(block_text(c) for c in children(block, "table_caption")).strip()
                footnotes = [block_text(c).strip() for c in children(block, "table_footnote")]
                part = {"page": number, "bbox": box, "rowStart": 0, "rowCount": len(rows)}
                (out_dir / "tables" / f"table_{n}.json").write_text(json.dumps({
                    "tableNumber": n, "page": number, "pageEnd": number, "caption": caption,
                    "source": "mineru", "note": MINERU_NOTE, "headerRows": t["headerRows"],
                    "gridHeaderRows": t["headerRows"], "headerFrom": t["headerFrom"], "confidence": None,
                    "flags": [], "footnotes": footnotes, "columns": keys, "rowCount": len(rows),
                    "data": [dict(zip(keys, r)) for r in rows], "cells": t["cells"], "spans": t["spans"],
                    "spanFill": t["spanFill"], "bbox": box, "parts": [part]}, indent=2, ensure_ascii=False),
                    encoding="utf-8")
                write_csv(out_dir / "tables" / f"table_{n}.csv", keys, rows)
                tables.append({"tableNumber": n, "pages": page_range([number]), "page": number, "pageEnd": number,
                               "caption": caption, "columns": columns, "rows": len(rows), "source": "mineru",
                               "note": MINERU_NOTE, "headerRows": t["headerRows"], "confidence": None,
                               "flags": [], "csv": f"tables/table_{n}.csv", "json": f"tables/table_{n}.json",
                               "bbox": box, "parts": [part]})
            for img in [block] + [c for c in block.get("content") or [] if isinstance(c, dict)]:
                src = img.get("image_path")
                if src and (raw_dir / src).is_file():
                    dest = out_dir / "images" / Path(src).name
                    shutil.copyfile(raw_dir / src, dest)
                    images.append({"file": f"images/{dest.name}", "page": number, "status": "ok",
                                   "kind": "table" if block.get("type") == "table" else block.get("type"),
                                   "description": "", "ocrText": "", "title": "",
                                   "bbox": to_points(img.get("bbox") or block["bbox"], w, h, scale)})

    md = (raw_dir / "markdown.md").read_text(encoding="utf-8") if (raw_dir / "markdown.md").exists() else ""
    md = re.sub(r"(!\[[^\]]*\]\()([^)\s]+)", lambda m: m.group(1) + rewrite_link(m.group(2)), md)
    md = re.sub(r'(<img[^>]*\bsrc=")([^"]+)', lambda m: m.group(1) + rewrite_link(m.group(2)), md)
    (out_dir / "document.md").write_text(md, encoding="utf-8")

    doc = {"engine": "mineru", "mineruVersion": version, "tier": tier,
           "file": {"fileName": Path(pdf_path).name, "pageCount": len(sizes)},
           "note": f"Table values and text are {MINERU_NOTE}.",
           "quality": None, "tables": tables, "charts": [], "images": images, "issues": [],
           "processing": {"processedAt": time.strftime("%Y-%m-%dT%H:%M:%S"),
                          "command": "mineru-kit parse <pdf> -o <raw> --tier " + tier + " -f zip"}}
    save(out_dir, doc)
    return doc


def rewrite_link(path):
    if re.match(r"^[a-z]+:", path) or path.startswith("images/"):
        return path
    return "images/" + Path(path).name


def save(out_dir, doc):
    (Path(out_dir) / "document.json").write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")


def add_quality(raw_dir, out_dir, pdf_path):
    """Text kept per page: PyMuPDF page words found in MinerU's text for that page (8.4)."""
    import pymupdf
    from pdf_extract.text import recall_counts, word_recall

    middle = json.loads((Path(raw_dir) / "middle_json.json").read_text(encoding="utf-8"))
    mineru_text = {p["page_idx"] + 1: " ".join(block_text(b) for b in p["blocks"]) for p in middle["pages"]}
    pages, kept_all, total_all = [], 0, 0
    with pymupdf.open(pdf_path) as pdf:
        for i, page in enumerate(pdf, 1):
            source = page.get_text("text")
            kept, total = recall_counts(source, mineru_text.get(i, ""))
            if total == 0:
                pages.append({"page": i, "source": "no text layer", "words": 0, "retention": None})
                continue
            kept_all, total_all = kept_all + kept, total_all + total
            pages.append({"page": i, "source": "text layer", "words": total,
                          "retention": word_recall(source, mineru_text.get(i, ""))})
    to_check = [{"what": f"page {p['page']}", "why": f"text kept {p['retention']} %"}
                for p in pages if p["retention"] is not None and p["retention"] < config.MINERU_TO_CHECK_PCT]
    quality = {"textRetention": round(kept_all / total_all * 100, 2) if total_all else None,
               "pages": pages, "toCheck": to_check}
    doc = json.loads((Path(out_dir) / "document.json").read_text(encoding="utf-8"))
    doc["quality"] = quality
    save(out_dir, doc)
    return doc
