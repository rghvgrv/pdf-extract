"""Docling boxes as pymupdf.Rect (top-left origin, PDF points)."""
import pymupdf


# ======================================================================
# GEOMETRY - Docling boxes as pymupdf.Rect (top-left origin, PDF points)
# ======================================================================

def page_of(item):
    return item.prov[0].page_no if item.prov else None


def item_rect(item, doc, k=0):
    if not item.prov:
        return None, None
    prov = item.prov[k]
    page = doc.pages.get(prov.page_no)
    if page is None:
        return prov.page_no, None
    box = prov.bbox.to_top_left_origin(page.size.height)
    return prov.page_no, pymupdf.Rect(box.l, box.t, box.r, box.b)


def overlap_share(a, b):
    """Share of the smaller rect's area that overlaps the other (0-1)."""
    a, b = pymupdf.Rect(a), pymupdf.Rect(b)
    inter = a & b
    smaller = min(a.get_area(), b.get_area())
    return inter.get_area() / smaller if smaller > 0 and not inter.is_empty else 0.0


def walk(doc, traverse_pictures=True, layers=None):
    """All items in reading order; also inside pictures (text drawn on a
    background image). layers: content layers to include (default: body)."""
    kwargs = {"included_content_layers": layers} if layers else {}
    try:
        return list(doc.iterate_items(traverse_pictures=traverse_pictures, **kwargs))
    except TypeError:
        return list(doc.iterate_items(**kwargs))
