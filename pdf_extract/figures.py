"""Which pictures are figures (charts, diagrams): what is drawn in them is not page content."""
import re

from pdf_extract.config import CHART_KINDS, CLASSIFICATION_MIN_CONFIDENCE, DIAGRAM_KINDS

FIGURE_CAPTION_RE = re.compile(r"\s*(?:fig(?:ure|\.)?|abb(?:ildung|\.)?|diagram|chart|graph)\s*\.?\s*[A-Z]?\d", re.I)


def picture_class(item):
    meta = getattr(item, "meta", None)
    preds = list(getattr(getattr(meta, "classification", None),
                 "predictions", None) or [])
    if not preds:
        for ann in getattr(item, "annotations", None) or []:
            preds += list(getattr(ann, "predicted_classes", None) or [])
    if not preds:
        return None, None
    best = max(preds, key=lambda p: getattr(p, "confidence", 0) or 0)
    return str(best.class_name), round(float(best.confidence or 0), 3)


def is_table_picture(item):
    """A picture the classifier is sure is a table."""
    kind, confidence = picture_class(item)
    return kind == "table" and confidence >= CLASSIFICATION_MIN_CONFIDENCE


def is_figure(item, doc):
    """A picture with a figure caption, or one the classifier is sure is a chart or diagram."""
    try:
        caption = item.caption_text(doc) or ""
    except Exception:
        caption = ""
    kind, confidence = picture_class(item)
    return bool(FIGURE_CAPTION_RE.match(caption)) or \
        (kind in CHART_KINDS | DIAGRAM_KINDS and confidence >= CLASSIFICATION_MIN_CONFIDENCE)
