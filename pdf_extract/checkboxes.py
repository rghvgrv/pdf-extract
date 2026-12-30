"""Checkboxes and form fields: where each box is, whether it is ticked, and every
filled-in value beside its own label in the text."""
import pymupdf
from docling_core.types.doc import DocItemLabel, TableItem, TextItem

from pdf_extract.geometry import item_rect, walk
from pdf_extract.runlog import plural
from pdf_extract.text import fix_chars, word_recall
from pdf_extract.tables.lines import _centre_in, _is_white, collect_segments, page_fills
from pdf_extract.tables.words import TWord, table_words, text_lines

ON, OFF = "☑", "☐"
TICK_TYPES = (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON)
VALUE_TYPES = (pymupdf.PDF_WIDGET_TYPE_TEXT, pymupdf.PDF_WIDGET_TYPE_COMBOBOX, pymupdf.PDF_WIDGET_TYPE_LISTBOX)
TICK_LETTERS = set("xX×✓✔✕✖✗✘☑☒")
BOX_SIDE = 5, 16                    # pt: smaller is a bullet, larger a cell
LABEL_GAP = 25                      # pt between a box and its label
QUOTES = str.maketrans("“”‘’", "\"\"''")          # as Docling writes them
VALUE_GAP = 150                     # pt between a label and the field after it


def ticked(page, widget):
    """The state this very box shows: buttons of one group share their value."""
    kind, state = page.parent.xref_get_key(widget.xref, "AS")
    if kind == "name":
        return state != "/Off"
    return widget.field_value not in (None, "", "Off", False)


def form_fields(page):
    """[(Rect, text)] of the page's fillable fields: a tick box as ☑ / ☐, the others by value."""
    out = []
    for w in page.widgets() or []:
        if w.field_type in TICK_TYPES:
            out.append((pymupdf.Rect(w.rect), ON if ticked(page, w) else OFF))
        elif w.field_type in VALUE_TYPES:
            v = w.field_value
            v = " ".join(map(str, v)) if isinstance(v, (list, tuple)) else str(v or "")
            out.append((pymupdf.Rect(w.rect), fix_chars(" ".join(v.split()))))
    return out


def _square(r):
    return BOX_SIDE[0] <= r.width <= BOX_SIDE[1] and 0.8 <= r.width / max(r.height, 0.1) <= 1.25


def _item_rect(it):
    if it[0] in ("re", "qu"):
        return pymupdf.Rect(it[1] if it[0] == "re" else it[1].rect).normalize()
    pts = it[1:]
    return pymupdf.Rect(min(p.x for p in pts), min(p.y for p in pts), max(p.x for p in pts), max(p.y for p in pts))


def check_boxes(page):
    """[(Rect, ☑ or ☐)] of every checkbox: form fields and squares drawn on the page, ticked when
    something is drawn or typed in them. Not a box: a cell (it shares an edge with a line or
    another square), a plain coloured square (a legend, a bullet), a square with other text."""
    fields = form_fields(page)
    out = [(r, t) for r, t in fields if t in (ON, OFF)]
    squares, edges, marks = [], [], []
    for path in page.get_drawings():
        kind, fill = path.get("type") or "", path.get("fill")
        dark = "f" in kind and fill is not None and not _is_white(fill)
        stroked = "s" in kind and path.get("color") is not None and not _is_white(path["color"])
        rects = [(it[0], _item_rect(it)) for it in path["items"]]
        whole = pymupdf.Rect(path["rect"])
        # a square drawn as its sides (its corners may be round), not as a rectangle
        sides = [r for op, r in rects if op == "l" and min(r.width, r.height) <= 0.5
                 and max(r.width, r.height) >= 0.5 * whole.width]
        by_sides = stroked and _square(whole) and len(sides) >= 3
        if by_sides:
            squares.append((whole, dark))
            rects = [(op, r) for op, r in rects if r not in sides]
        for op, r in rects:
            if op in ("re", "qu"):
                if stroked and _square(r):
                    squares.append((r, dark))
                elif stroked:
                    edges.append(r)
                if dark:
                    marks.append((r, 0.85))           # a smaller square in it, not its own filling
            elif min(r.width, r.height) <= 0.5:
                edges.append(r)
            else:
                marks.append((r, 1.8))                # a stroke may run out of the box
        if not by_sides and any(op in "lc" for op, _ in rects):
            marks.append((whole, 1.8))                # a tick made of many short curves
    seen = [r for r, _ in fields]
    words = page.get_text("words") if squares else []
    for r, dark in squares:
        if any(_centre_in(r, s) or _centre_in(s, r) for s in seen):
            continue                                  # a field's own frame, or the square drawn twice
        seen.append(r)
        if any(_touch(r, o) for o in edges) or any(o != r and _touch(r, o) for o, _ in squares):
            continue
        inside = [w[4] for w in words if _centre_in(w[:4], r)]
        if any(t not in TICK_LETTERS for t in inside):
            continue
        on = bool(inside) or any(_centre_in(m, r) and 0.3 * r.width <= max(m.width, m.height) <= most * r.width
                                 for m, most in marks)
        if on or not dark:
            out.append((r, ON if on else OFF))
    return out


def _touch(r, o):
    """o (a line, a box) runs along an edge of r, and past it or on its other side."""
    across = min(r.x1, o.x1) - max(r.x0, o.x0) >= 0.6 * r.width
    down = min(r.y1, o.y1) - max(r.y0, o.y0) >= 0.6 * r.height
    level = any(abs(a - b) <= 1 for a in (r.y0, r.y1) for b in (o.y0, o.y1))
    beside = any(abs(a - b) <= 1 for a in (r.x0, r.x1) for b in (o.x0, o.x1))
    if min(o.width, o.height) > 1 and (across and (abs(o.y0 - r.y1) <= 1 or abs(o.y1 - r.y0) <= 1)
                                       or down and (abs(o.x0 - r.x1) <= 1 or abs(o.x1 - r.x0) <= 1)):
        return True                                      # side by side: cells, or one letter per square
    return across and level and o.width >= 1.5 * r.width or down and beside and o.height >= 1.5 * r.height


def page_lines(page, boxes):
    """collect_segments without the sides of the checkboxes and the frames of form fields: neither
    is a table's border."""
    if page.first_widget:
        with pymupdf.open() as bare:                  # the page as printed, its fields left out
            bare.insert_pdf(page.parent, from_page=page.number, to_page=page.number, annots=False, widgets=False)
            segs = collect_segments(bare[0])
    else:
        segs = collect_segments(page)

    def own(pos, a, b, across):
        return any((r.y0 if across else r.x0) - 1 <= pos <= (r.y1 if across else r.x1) + 1
                   and a >= (r.x0 if across else r.y0) - 1 and b <= (r.x1 if across else r.y1) + 1
                   for r, _ in boxes)
    return {"h": [s for s in segs["h"] if not own(*s, True)], "v": [s for s in segs["v"] if not own(*s, False)]}


def place_fields(doc, pdf, wm, scanned, run):
    """Docling reads the values of fillable fields after the page's own text, so they land beside
    another label, and it can miss a drawn checkbox. Each text item with a field or a checkbox is
    read again in the order seen on the page."""
    changed = 0
    for page in pdf:
        n = page.number + 1
        fields = [] if n in scanned else [f for f in form_fields(page) if f[1] not in (ON, OFF)] + check_boxes(page)
        if not fields:
            continue
        items, tables = [], []
        for it, _ in walk(doc):
            p, r = item_rect(it, doc)
            if p == n and r is not None:
                if isinstance(it, TableItem):
                    tables.append(r)                  # read with its fields by the table layers
                elif isinstance(it, TextItem) and it.text:
                    items.append((it, r + (-1, -1, 1, 1)))
        fields = [(r, t) for r, t in fields if not any(_centre_in(r, b) for b in tables)]

        def holder(rect):
            return min(((r.get_area(), k) for k, (_, r) in enumerate(items) if _centre_in(rect, r)),
                       default=(0, None))[1]
        # the page's own words, each with the item it is in
        words = [(w, holder(w.rect)) for w in table_words(page, page.rect, wm, page_fills(page))
                 if not any(_centre_in(w.rect, r) for r, _ in fields)]
        words = [(w, k) for w, k in words if k is not None]
        own = {k: [w for w, j in words if j == k] for k in {k for _, k in words}}
        placed, touched = {}, set()
        for r, text in fields:
            if not text:
                continue
            at = holder(r)
            line = [(w, k) for w, k in words
                    if r.y0 - 2 <= (w.rect.y0 + w.rect.y1) / 2 <= r.y1 + 2]
            after = [(w.rect.x0 - r.x1, k) for w, k in line if -2 <= w.rect.x0 - r.x1 <= LABEL_GAP]
            before = [(r.x0 - w.rect.x1, k) for w, k in line if -2 <= r.x0 - w.rect.x1 <= VALUE_GAP
                      and not any(w.rect.x1 - 2 <= o.x0 and o.x1 <= r.x0 + 2 and o.y0 < r.y1 and o.y1 > r.y0
                                  for o, _ in fields)]        # (another field between: its label)
            near = min(before, default=None)
            if text in (ON, OFF) and after and (near is None or 2 * near[0] >= min(after)[0]):
                near = min(after)                     # a tick box mostly stands before its label
            owner = near[1] if near else at if at in own else None
            if owner is None:
                continue
            placed.setdefault(owner, []).append(TWord(text, r, r.height, False))
            touched |= {owner} | ({at} if at in own else set())
        texts = {}
        for k in touched:
            item, fs = items[k][0], placed.get(k, [])
            boxes = [f for f in fs if f.text in (ON, OFF)]
            state = item.label in (DocItemLabel.CHECKBOX_SELECTED, DocItemLabel.CHECKBOX_UNSELECTED) and len(boxes) == 1
            shown = [f for f in fs if not (state and f is boxes[0])]
            new, last = "", False
            for ln in text_lines(own[k] + shown):
                here = any(any(w is f for f in shown) for w in ln)
                new += ("\n" if here or last else " ") * bool(new) + " ".join(w.text for w in ln)
                last = here
            texts[k] = new.translate(QUOTES), state and boxes[0].text
        # every word stays: in its text, or as a value beside its label in another one. A text that
        # would lose some is left as it is, and so are those that count on it
        while True:
            moved = [f for k in texts for f in placed.get(k, [])]
            values = " ".join(f.text for f in moved)
            lost = [k for k, (new, _) in texts.items()
                    if (word_recall(items[k][0].text, new + " " + values) or 100) < 100]
            if not lost:
                break
            for k in lost:
                del texts[k]
                run.warn(f"page {n}: a text with form fields could not be matched to the page - "
                         "check its values against the list of form fields")
        for k, (new, state) in texts.items():
            item = items[k][0]
            if state:
                item.label = DocItemLabel.CHECKBOX_SELECTED if state == ON else DocItemLabel.CHECKBOX_UNSELECTED
            if new != item.text:
                item.text, changed = new, changed + 1
        # an item of nothing but values that now stand beside their labels (two of them can be one
        # item, with the place of the first)
        gone = [it for k, (it, r) in enumerate(items) if k not in own and any(f.rect.intersects(r) for f in moved)
                and word_recall(it.text, " ".join(f.text for f in moved)) == 100]
        if gone:
            doc.delete_items(node_items=gone)
    if changed:
        run.info(f"{plural(changed, 'text')} with form fields read again: each value beside its label")
    return changed
