"""Score of the AI output: how much of what the models wrote can be confirmed in the PDF.

No model is asked. Checked are the numbers and names in the summary and the picture
descriptions, and every key fact: its value AND its label beside it. Not checked:
whether a sentence draws the right conclusion, or leaves something important out."""
import re
from bisect import bisect_right

from pdf_extract.accuracy import SIGN_IN_WORDS, find_text, in_text
from pdf_extract.markdown import image_markdown
from pdf_extract.text import normalize_text, tokenize

NUMBER = r"(?:(?<![\w)])[-−])?[$€£₹]?[-−]?\d(?:[\d.,/:-]*\d)?%?"
NAME = r"[^\W\d_]*[A-Z](?:[\w&'’/-]*\w)?"
TITLES = r"\b(?:Dr|Mr|Mrs|Ms|Prof)\.?\s+(?=[A-Z])"         # "Dr. Victor Lindgren": no sentence ends there
BULLET = r"[-*•] |[☐☑☒]"
# an empty box, and what may stand between it and its option: "☐ $50", "☐ (a) Weekly", and "| ☐ | Weekly" at the
# start of a row. Further right in a row, "☐ |" is the tick of the cell before
EMPTY_BOX = r"(?:☐|(?:^|\n)\|\s*☐\s*\|)\s*(?:\(?\w{1,2}[.)]\s*)?[^\w☐☑☒|]*$"
FILLER = set("a an and at by for from in is no of on or per the to with".split())
PER_PART = 10       # entries in quality.toCheck for each of summary, key facts, pictures


def claims(text):
    """The numbers and names in a text, each once. Left out: a lone digit (it is found in any
    document) and the first word of a sentence, unless it is written in capitals (SEM, ID7)."""
    return list(dict.fromkeys(c for c, _ in signed_claims(text)))


def signed_claims(text):
    """[(claim, must its sign be the PDF's?)]: not where words say it, as in "a credit of $15.00"."""
    text = re.sub(TITLES, "", text)
    numbers, names = [], []
    for sentence in re.split(r"(?<=[.!?:;])\s+|\n+", text):
        sign = not SIGN_IN_WORDS.search(sentence)
        for m in re.finditer(rf"(?<![\w.,]){NUMBER}(?!\w)", sentence):
            if len(m[0]) > 1:       # in brackets it can be a minus or an aside
                numbers.append((m[0], sign and not (sentence[:m.start()].endswith("(") and sentence[m.end():m.end() + 1] == ")")))
        first = True
        for run in re.finditer(rf"{NAME}(?: {NAME})*", sentence):
            words = [re.sub(r"['’]s$", "", w) for w in run[0].split()]
            if first and not sentence[:run.start()].strip(" -*•\"'(") and not re.match(r"[A-Z0-9]{2}", words[0]):
                words = words[1:]
            first = False
            if words and len("".join(words)) > 1:
                names.append((" ".join(words), sign))
    return numbers + names


def confirmed(claim, text, sign=True):
    """Is it in the text (normalized)? The words of a name must stand together: "John Doe" and
    "Alice Smith" are no John Smith. Between them only one more name or initial (Jane Q. Sample)."""
    claim = normalize_text(claim)
    if in_text(claim, text, sign):
        return True
    words = tokenize(claim)
    if not claim[:1].isalpha() or not words:
        return False
    # plural or not: PDFs = PDF, but US is not u
    words = [re.escape(w.removesuffix("s")) + "s?" if len(w) > 3 else re.escape(w) for w in words]
    between = r"(?:[\W_]+|[ .]+[^\W\d_]+\.? +)"
    return re.search(rf"(?<![^\W_]){between.join(words)}(?![^\W_])", text) is not None


def check_claims(text, source):
    source = normalize_text(source)
    # "First name: Asha | Last name: Rao" is Asha Rao
    source += "\n" + re.sub(r"[|:\s]*\b(?:middle|last|family|sur) ?name\b[|:\s]*", " ", source)
    found = dict(reversed(signed_claims(text)))
    return len(found), [c for c in claims(text) if not confirmed(c, source, found[c])]


class Lines:
    """document.md by line, to see what stands beside a value."""

    def __init__(self, markdown):
        markdown = markdown.replace("\\|", "/").replace("**", "").replace("[ ]", "☐")
        markdown = re.sub(r"\[x\]", "☑", markdown, flags=re.I)
        self.lines = [ln for ln in map(normalize_text, markdown.splitlines()) if not re.fullmatch(r"\|[|\s:-]+", ln)]
        self.text = "\n".join(self.lines)
        self.starts, at = [], 0
        for ln in self.lines:
            self.starts.append(at)
            at += len(ln) + 1

    def above(self, i, skip=r"(?!)"):
        """Number of the closest line above line i that is not empty (nor matches skip), or None."""
        return next((k for k in range(i - 1, -1, -1) if self.lines[k] and not re.match(skip, self.lines[k])), None)

    def labels(self, at, label):
        """The texts that can be the label of the value at this place: [(text, is a label of its own)].
        None at all when the label sought is the header of another column."""
        i = bisect_right(self.starts, at) - 1
        line, before = self.lines[i], self.lines[i][:at - self.starts[i]]
        found, top = [], i
        if line.startswith("|"):
            while top and self.lines[top - 1].startswith("|"):
                top -= 1
            column = before.count("|") - 1
            row, head, over = ([c.strip() for c in self.lines[k].strip("|").split("|")] for k in (i, top, max(top, i - 1)))
            left = [c for c in row[:column] if tokenize(c)]
            if left and left[-1].endswith(":"):             # a form: "First name:" | Asha | "Last name:" | Rao
                return [(left[-1], True)]
            # another column's header fits the label better: "bc (V/dec)" and "ba (V/dec)", or "Q1" over
            # "Sales" and "Q2" over "Sales" - unless the label is in this row ("Invoice total" | $5)
            fit = [len(label & set(tokenize(c))) for c in head]
            other = top < i and column < len(fit) and max(fit) > fit[column] and not any(names_it(label, c, True) for c in left)
            if other and max(fit) == len(label):
                return []
            found = [(c, True) for c in left[-1:] + left[:1] + [
                r[column] for k, r in ((top, head), (i - 1, over)) if k != i and column < len(r) and not other]]
            found.append((before.rsplit("|", 1)[-1], False))
        elif tokenize(own := before.rpartition(":")[0]) and not tokenize(before.rpartition(":")[2]):
            # right after "Phone:", so that is its label; "Manager: Lena Due date: ..." has two on the line
            return [(own.rpartition(":")[2] or own, True)]
        else:
            found.append((line, False))
        # the line above (above the whole table or list, for one), and the heading
        near = self.above(top, BULLET if re.match(BULLET, line) else r"(?!)")
        heading = self.above(top, r"(?!#)")
        return found + [(self.lines[k], False) for k in (near, heading) if k is not None]


def names_it(label, text, own=False, whole=False):
    """Does the text name the label (a set of words)? A label of its own (own: a cell, or what stands
    before a colon) may be shorter, "Plan" for "Selected plan", but not have another word instead:
    "First shipping date" is not "First billing date". whole: a shorter one is not enough."""
    label, words = (w - FILLER or w for w in (label, set(tokenize(text))))
    if label <= words:
        return True
    if own:
        return not whole and words <= label and any(len(w) > 2 for w in words)
    return len(label) > 3 and len(label & words) >= len(label) * 0.75       # a sentence may reword a long label


def fact_problem(field, value, doc):
    """Why a key fact is not confirmed, or None. A list ("a, b, c") may be confirmed value by value."""
    value, label = normalize_text(value), set(tokenize(field))
    sign = not SIGN_IN_WORDS.search(field)
    # where the PDF has the full label somewhere, a shorter one is another field's: "Date" beside "Due date"
    whole = in_text(normalize_text(field), doc.text)
    problems = [next(filter(None, (value_problem(label, p, doc, sign, whole) for p in parts)), None)
                for parts in ([value], [p for p in re.split(r"[,;]\s+", value) if p.strip()])]
    if None in problems:
        return None
    problem = BESIDE if BESIDE in problems else problems[-1]
    if problem == BESIDE and not whole:
        return "value in the PDF, but this label is not: the model's own wording, or made up"
    return problem


BESIDE = "value in the PDF, but not beside this label"


def value_problem(label, value, doc, sign, whole):
    places = [m.start() for m in find_text(value, doc.text, sign)]
    if not places:
        return "value not in the PDF's text"
    ticked = [p for p in places if not re.search(EMPTY_BOX, doc.text[max(0, p - 30):p])]
    if not ticked:
        return "its box is not ticked"
    if not label or names_it(label, value) or any(names_it(label, *c, whole) for p in ticked for c in doc.labels(p, label)):
        return None
    return BESIDE


def ai_score(analysis, pages_md, entries, properties=""):
    """({score, checked, confirmed, summary, keyFacts, pictures}, to_check); (None, []) without AI output.
    score = share of the checked numbers, names and key facts that the PDF confirms."""
    pages = dict(pages_md)
    pictures = [e for e in entries if e["status"] == "ok"]
    for e in pictures:              # what the vision model wrote cannot confirm anything: only the PDF's own part stays
        block, vision = image_markdown(e), (e.get("chart") or {}).get("source", "vision") == "vision"
        if block and e["page"] in pages:
            pages[e["page"]] = pages[e["page"]].replace(block, image_markdown(
                {**e, "title": "", "description": "", "visibleText": "", "chart": None if vision else e["chart"]}), 1)
    # under a heading of their own, or the last page's heading would be their label
    markdown = "\n\n".join([md for _, md in sorted(pages.items())] + [f"# PDF properties\n\n{properties}"] * bool(properties))
    parts, to_check = {}, []

    def add(name, checked, problems):
        part = parts.setdefault(name, {"checked": 0, "confirmed": 0, "notConfirmed": []})
        part["checked"] += checked
        part["confirmed"] += checked - len(problems)
        part["notConfirmed"] += problems

    if analysis.get("summary") or analysis.get("shortSummary"):
        # a full stop after each part, so that each starts a new sentence
        text = "\n".join(str(t) for t in [analysis.get("shortSummary"), analysis.get("summary"),
                                          *(analysis.get("keyPoints") or [])] if t)
        checked, missing = check_claims(text, markdown)
        add("summary", checked, missing)
        to_check += [{"what": f"summary: '{c}'", "why": "not found in the PDF's text"} for c in missing[:PER_PART]]
    if analysis.get("keyFacts"):
        doc, listed = Lines(markdown), []
        for f in analysis["keyFacts"]:
            f["problem"] = fact_problem(f["field"], f["value"], doc)
            add("keyFacts", 1, [f"{f['field']}: {f['value']}"] if f["problem"] else [])
            if f["problem"] and f.get("foundInText"):       # the others are listed by accuracy_report
                listed.append({"what": f"key fact '{f['field']}: {f['value']}'", "why": f["problem"]})
        to_check += listed[:PER_PART]
    listed = []
    for e in (e for e in pictures if e.get("description")):
        # visibleText is left out: the vision model wrote it, like the description itself
        own_text = "\n".join([e.get("ocrText") or "", *map(str, e.get("labels") or [])])
        if own_text.strip():        # a picture without text: nothing to compare with
            checked, missing = check_claims(e["description"], own_text + "\n" + pages.get(e["page"], ""))
            add("pictures", checked, missing)
            listed += [{"what": f"{e['file']} (page {e['page']})",
                        "why": f"'{c}' in its description is not in the picture's text or on the page"} for c in missing]
    if not parts:
        return None, []
    checked, right = (sum(p[k] for p in parts.values()) for k in ("checked", "confirmed"))
    return {"score": round(right / checked * 100, 1) if checked else None, "checked": checked, "confirmed": right,
            **parts}, to_check + listed[:PER_PART]
