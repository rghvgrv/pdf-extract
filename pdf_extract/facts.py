"""PDF facts (metadata, outline, links, form fields, attachments) and contacts."""
import re
import unicodedata
from collections import Counter

import pymupdf

from pdf_extract.config import TEXT_LAYER_MIN_CHARS
from pdf_extract.checkboxes import ticked
from pdf_extract.text import file_sha256, fix_chars, safe_name


# ======================================================================
# PDF FACTS (PyMuPDF, on the original file)
# ======================================================================

def no_letter_map(text):
    """The page's font does not say which letters its shapes are: control and private characters
    come out ("6WDWHPHQW\\x03" for "Statement ") where the page shows good text."""
    chars = [c for c in text if c not in "\n\r\t \f\u00ad"]
    odd = sum(1 for c in chars if c == "\ufffd" or unicodedata.category(c) in ("Cc", "Co", "Cn"))
    return odd >= 10 and odd >= 0.1 * len(chars)


def needs_ocr(page, text):
    """A page with (almost) no text: is there anything on it to read? A blank page has nothing;
    a page with a few words of its own only when a picture covers most of it, or its text is
    drawn as outlines."""
    pictures = page.get_image_info()
    if not text.strip():
        return bool(pictures or page.get_drawings())
    covered = max((abs(pymupdf.Rect(i["bbox"]) & page.rect) for i in pictures), default=0)
    return covered >= 0.5 * abs(page.rect) or len(page.get_drawings()) >= 100


def pdf_date(value):
    m = re.match(r"D?:?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?([Zz]|[+-]\d{2}'?\d{2}'?)?",
                 value or "")
    if not m:
        return value or None
    y, mo, d, h, mi, s, tz = m.groups()
    text = f"{y}-{mo or '01'}-{d or '01'}"
    if h:
        text += f"T{h}:{mi or '00'}:{s or '00'}"
        if tz:
            text += "Z" if tz.upper(
            ) == "Z" else f"{tz[:3]}:{tz.replace(chr(39), '')[3:5]}"
    return text


def pdf_facts(pdf, pdf_path, attachments_dir, run):
    """File, properties, bookmarks, links, form fields, comments, embedded
    files, watermark annotations, and which pages are scans."""
    meta = {k: v for k, v in (pdf.metadata or {}).items() if v}
    for key in ("creationDate", "modDate"):
        if key in meta:
            meta[key] = pdf_date(meta[key])
    sizes = Counter((round(p.rect.width), round(p.rect.height)) for p in pdf)
    facts = {
        "fileName": pdf_path.name, "filePath": str(pdf_path.resolve()),
        "fileSizeBytes": pdf_path.stat().st_size, "sha256": file_sha256(pdf_path),
        "pageCount": len(pdf),
        "pageSizes": [{"widthPt": w, "heightPt": h, "pages": n,
                       "orientation": "landscape" if w > h else "portrait"}
                      for (w, h), n in sizes.most_common()],
        "properties": meta,
        "outline": [{"level": lvl, "title": title, "page": page}
                    for lvl, title, page, *_ in pdf.get_toc()],
        "scannedPages": [], "links": [], "pageTexts": {},
        "formFields": [], "comments": [], "attachments": [], "watermarkAnnotations": [],
    }
    links = {}
    for page in pdf:
        n = page.number + 1
        text = page.get_text()
        facts["pageTexts"][n] = text
        if no_letter_map(text):
            run.warn(f"page {n}: its font has no letter map, the page is read by OCR")
            facts["scannedPages"].append(n)
        elif len(text.strip()) < TEXT_LAYER_MIN_CHARS and needs_ocr(page, text):
            facts["scannedPages"].append(n)
        for link in page.get_links():
            if link.get("uri"):
                links.setdefault(link["uri"], set()).add(n)
        for w in page.widgets() or []:
            value = w.field_value
            if w.field_type in (pymupdf.PDF_WIDGET_TYPE_CHECKBOX, pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON):
                value = ticked(page, w)
            facts["formFields"].append({"page": n, "name": w.field_name, "label": w.field_label or "",
                                        "type": w.field_type_string, "value": value})
        for annot in page.annots() or []:
            content = (annot.info or {}).get("content", "").strip()
            if annot.type[0] == pymupdf.PDF_ANNOT_WATERMARK:
                facts["watermarkAnnotations"].append(
                    {"page": n, "text": content})
                continue
            if annot.type[1] in ("Link", "Widget", "Popup") or not content:
                continue
            facts["comments"].append({"page": n, "type": annot.type[1],
                                      "author": annot.info.get("title", ""), "content": content})
    facts["links"] = [{"uri": u, "pages": sorted(p)} for u, p in links.items()]
    for name in pdf.embfile_names():
        try:
            info = pdf.embfile_info(name)
            attachments_dir.mkdir(parents=True, exist_ok=True)
            target = first = attachments_dir / safe_name(info.get("filename") or name)
            k = 2
            while target.exists():              # another attachment of that name: both are kept
                target, k = first.with_name(f"{first.stem}_{k}{first.suffix}"), k + 1
            target.write_bytes(pdf.embfile_get(name))
            facts["attachments"].append({"name": name, "file": f"attachments/{target.name}",
                                         "sizeBytes": info.get("size"),
                                         "description": info.get("description", "")})
        except Exception as ex:
            run.warn(f"embedded file '{name}' could not be saved: {ex}")
    return facts


# ======================================================================
# CONTACTS - e-mail addresses and URLs from every source
# ======================================================================

# Common top-level domains, for web addresses written without www / https
# ("acme.com"). A fixed list, so "report.pdf" or "e.g." are not taken for one.
BARE_TLDS = ("com|org|net|edu|gov|mil|int|info|biz|io|co|ai|app|dev|eu|de|at|ch|li|uk|fr|es|it|"
             "nl|be|lu|se|no|dk|fi|is|ie|pt|pl|cz|sk|hu|ro|bg|gr|hr|si|rs|lt|lv|ee|us|ca|mx|br|ar|"
             "cl|au|nz|in|jp|cn|kr|sg|hk|tw|ae|sa|qa|tr|il|za|ru|ua|tv|online|shop|store|site|"
             "tech|cloud|global|group|company|xyz|email|digital|solutions|services")
EMAIL_RE = re.compile(
    r"(?<![\w.+%-])[A-Za-z0-9][\w.+%-]*@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}(?![\w-])")
URL_RE = re.compile(r"(?:\b(?:https?|ftp)://|\bwww\.)[^\s<>\"'{}|\\^`]+", re.I)
BARE_URL_RE = re.compile(r"(?<![\w@./:-])(?:[a-z0-9][a-z0-9-]*[a-z0-9]\.)+(?:" + BARE_TLDS +
                         r")(?:/[^\s<>\"']*)?(?![\w@-])", re.I)
# "name [at] firm [dot] com", "name(at)firm.de", "name {at} firm (punkt) de"
OBFUSCATED_AT_RE = re.compile(r"\s*[\[({<]\s*(?:at|@|ät)\s*[\])}>]\s*", re.I)
OBFUSCATED_DOT_RE = re.compile(
    r"\s*[\[({<]\s*(?:dot|punkt|point|punto)\s*[\])}>]\s*", re.I)
SPACED_AT_RE = re.compile(r"(?<=[\w.+-])[ \t]*@[ \t]*(?=[A-Za-z0-9-]+\.)")
WRAP_CHARS = "./-_@=&?#%~+"


def unwrap_contacts(text):
    """Re-join an e-mail address or URL that a line break cut in two:
    the line's last word is a started address (has ://, www. or @) and the
    break falls on a character such as / . - @ = &, or the address has no
    domain ending yet ("name@" / "subsidiary-example.co.uk")."""
    lines = text.split("\n")
    out = lines[0] if lines else ""
    for nxt in lines[1:]:
        last = out.rsplit(None, 1)[-1] if out.strip() else ""
        first = nxt.lstrip()
        started = bool(re.search(r"://|www\.|@", last)
                       ) and not out[-1:].isspace()
        # "...api)." or "...com." ending a sentence is not a cut: a full stop only
        # continues an address when the next line goes on in lower case
        sentence_end = bool(re.search(r"[)\]}>\"'»”’][.,;:!?]$", last)) or \
            (last.endswith(".") and not first[:1].islower())
        if started and first and not sentence_end and (
                last[-1] in WRAP_CHARS or first[0] in WRAP_CHARS
                or ("@" in last and not re.search(r"@.+\.[A-Za-z]{2,}$", last))):
            out += first
        else:
            out += "\n" + nxt
    return out


def clean_url(url):
    """Strip sentence punctuation and unbalanced brackets from the end."""
    url = url.rstrip(".,;:!?'\"»”’")
    while url and url[-1] in ")]}" and url.count({")": "(", "]": "[", "}": "{"}[url[-1]]) < url.count(url[-1]):
        url = url[:-1].rstrip(".,;:!?'\"")
    return url


def find_contacts(sources):
    """sources: [(text, page, source name)]. Returns {"emails": [...], "urls": [...]},
    each {"value", "pages", "sources"}; "obfuscated" marks a written-out
    address ("name [at] firm [dot] com")."""
    found = {"emails": {}, "urls": {}}

    def add(kind, value, page, source):
        if kind == "emails":
            value = value.strip(".-").lower()
            key = value
        else:
            value = clean_url(value)
            key = re.sub(r"^(?:https?|ftp)://", "", value.lower()).rstrip("/")
            if len(key) < 4 or "." not in key:
                return
        e = found[kind].setdefault(
            key, {"value": value, "pages": set(), "sources": set()})
        if kind == "urls" and "://" in value and "://" not in e["value"]:
            # prefer the written-out https:// form
            e["value"] = value
        if page:
            e["pages"].add(page)
        e["sources"].add(source)

    for text, page, source in sources:
        if not text:
            continue
        text = unwrap_contacts(fix_chars(text))
        for m in EMAIL_RE.finditer(text):
            add("emails", m.group(0), page, source)
        joined = SPACED_AT_RE.sub("@", text)
        if joined != text:
            for m in EMAIL_RE.finditer(joined):
                add("emails", m.group(0), page, source)
        plain = OBFUSCATED_DOT_RE.sub(".", OBFUSCATED_AT_RE.sub("@", text))
        if plain != text:
            for m in EMAIL_RE.finditer(plain):
                if m.group(0).lower() not in found["emails"]:
                    add("emails", m.group(0), page, f"{source} (obfuscated)")
        for m in URL_RE.finditer(text):
            if "@" not in m.group(0).split("/")[0] or "://" in m.group(0):
                add("urls", m.group(0), page, source)
        # web addresses without www / https, once every kind of e-mail address
        # is taken out (so "kontakt(at)firma.de" doesn't also give "firma.de")
        no_emails = EMAIL_RE.sub(" ", SPACED_AT_RE.sub("@", plain))
        for m in BARE_URL_RE.finditer(URL_RE.sub(" ", no_emails)):
            add("urls", m.group(0), page, source)

    return {kind: [{"value": e["value"], "pages": sorted(e["pages"]), "sources": sorted(e["sources"])}
                   for e in sorted(entries.values(), key=lambda e: (min(e["pages"] or {0}), e["value"]))]
            for kind, entries in found.items()}


def contact_sources(facts, work_pdf, pages_md, entries):
    """Every place an address can hide: the PDF's text (headers and footers
    included), the OCR text of scanned pages, link targets, text read from
    images, form fields and comments."""
    sources = [(t, n, "text") for n, t in facts["pageTexts"].items()
               if n not in facts["scannedPages"]]
    for n in facts["scannedPages"]:
        if n <= len(work_pdf):
            sources.append((work_pdf[n - 1].get_text(), n, "scan OCR"))
        sources.append((pages_md.get(n, ""), n, "scan OCR"))
    for link in facts["links"]:
        uri = link["uri"]
        if uri.lower().startswith("mailto:"):
            for address in uri[7:].split("?")[0].split(","):
                sources += [(address.strip(), p, "link")
                            for p in link["pages"]]
        else:
            sources += [(uri if "://" in uri or uri.lower().startswith("www.") else "https://" + uri, p, "link")
                        for p in link["pages"]]
    for e in entries:
        if e["status"] == "ok":
            sources.append((e["ocrText"], e["page"], "image OCR"))
            if not e["ocrText"]:
                sources.append((e["visibleText"], e["page"],
                               "image (vision model, unverified)"))
            sources += [(c["value"], e["page"], "QR / barcode")
                        for c in e["codes"]]
    sources += [(str(f["value"]), f["page"], "form field") for f in facts["formFields"]
                if isinstance(f["value"], str)]
    sources += [(c["content"], c["page"], "comment")
                for c in facts["comments"]]
    return sources


def form_fields_markdown(fields):
    """One line per field, unticked and empty ones too. Left out: buttons, the options not chosen
    of a group with one chosen, and empty fields with only an internal name ("form1[0].f1_01[0]")."""
    lines = []
    chosen = {f["name"] for f in fields if f["value"] is True}
    for f in fields:
        value = f["value"]
        if isinstance(value, (list, tuple)):          # a list with several choices
            value = ", ".join(map(str, value))
        value = "yes" if value is True else "no" if value is False else value or "(empty)"
        if f["type"] in ("Button", "Signature") and f["value"] in (None, "") \
                or f["value"] is False and f["name"] in chosen \
                or f["value"] in (None, "", False) and not f["label"] and "[" in f["name"]:
            continue
        lines.append(f"- {f['label'] or f['name']}: {value}")
    return "\n".join(lines)
