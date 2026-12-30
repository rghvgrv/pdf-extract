"""Score of the AI output: how much of what the models wrote can be confirmed in the PDF.

No model is asked. Checked are the numbers and names in the summary and the picture
descriptions, and every key fact: its value AND its label beside it. Not checked:
whether a sentence draws the right conclusion, or leaves something important out."""
import re
from bisect import bisect_right

from pdf_extract.accuracy import find_text, in_text
from pdf_extract.markdown import image_markdown
from pdf_extract.text import normalize_text, tokenize

NUMBER = r"[$€£₹]?\d(?:[\d.,/:-]*\d)?%?"
NAME = r"[^\W\d_]*[A-Z](?:[\w&'’/-]*\w)?"
BULLET = r"[-*•] |[☐☑☒]"


def claims(text):
    """The numbers and names in a text, each once. Left out: a lone digit (it is found in any
    document) and the first word of a sentence, unless it is written in capitals (SEM, ID7)."""
    found = [n for n in re.findall(rf"(?<![\w.,]){NUMBER}(?!\w)", text) if len(n) > 1]
    for sentence in re.split(r"(?<=[.!?:;])\s+|\n+", text):
        first = True
        for run in re.finditer(rf"{NAME}(?: {NAME})*", sentence):
            words = run[0].split()
            if first and not sentence[:run.start()].strip(" -*•\"'(") and not re.match(r"[A-Z0-9]{2}", words[0]):
                words = words[1:]
            first = False
            if words and len("".join(words)) > 1:
                found.append(" ".join(words))
    return list(dict.fromkeys(found))


def confirmed(claim, text, words):
    """Is it in the text (normalized), or, for a name, is each of its words?"""
    claim = normalize_text(claim)
    return in_text(claim, text) or (claim[:1].isalpha() and all(
        w in words or w.removesuffix("s") in words for w in tokenize(claim)))


def check_claims(text, source):
    source = normalize_text(source)
    words, found = set(tokenize(source)), claims(text)
    return len(found), [c for c in found if not confirmed(c, source, words)]


class Lines:
    """document.md by line, to see what stands beside a value."""

    def __init__(self, markdown):
        markdown = markdown.replace("\\|", "/").replace("**", "").replace("[ ]", "☐").replace("[x]", "☑")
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
            same = [k for k, c in enumerate(head) if set(tokenize(c)) == label]
            if top < i and same and column not in same:     # "bc (V/dec)" and "ba (V/dec)" differ in one word only
                return []
            found = [(c, True) for c in left[-1:] + left[:1] + [
                r[column] for k, r in ((top, head), (i - 1, over)) if k != i and column < len(r)]]
            found.append((before.rsplit("|", 1)[-1], False))
        elif tokenize(own := before.rpartition(":")[0]) and not tokenize(before.rpartition(":")[2]):
            # right after "Phone:", so that is its label; "Manager: Lena Due date: ..." has two on the line
            return [(own.rpartition(":")[2] or own, False)]
        else:
            found.append((line, False))
        # the line above (above the whole table or list, for one), and the heading
        near = self.above(top, BULLET if re.match(BULLET, line) else r"(?!)")
        heading = self.above(top, r"(?!#)")
        return found + [(self.lines[k], False) for k in (near, heading) if k is not None]


def names_it(label, text, own=False):
    words = set(tokenize(text))
    # a cell "Plan" is enough for "Selected plan"; "First name" is not for "Last name"
    return len(label & words) > len(label) / 2 or bool(own and words and words <= label)


def fact_problem(field, value, doc):
    """Why a key fact is not confirmed, or None. A list ("a, b, c") may be confirmed value by value."""
    value, label = normalize_text(value), set(tokenize(field))
    problems = [next(filter(None, (value_problem(label, p, doc) for p in parts)), None)
                for parts in ([value], [p for p in re.split(r"[,;]\s+", value) if p.strip()])]
    if None in problems:
        return None
    problem = BESIDE if BESIDE in problems else problems[-1]
    if problem == BESIDE and not in_text(normalize_text(field), doc.text):
        return "value in the PDF, but this label is not: the model's own wording, or made up"
    return problem


BESIDE = "value in the PDF, but not beside this label"


def value_problem(label, value, doc):
    places = [m.start() for m in find_text(value, doc.text)]
    if not places:
        return "value not in the PDF's text"
    ticked = [p for p in places if not doc.text[:p].rstrip().endswith("☐")]
    if not ticked:
        return "its box is not ticked"
    if not label or names_it(label, value) or any(names_it(label, *c) for p in ticked for c in doc.labels(p, label)):
        return None
    return BESIDE


def ai_score(analysis, pages_md, entries, properties=""):
    """({score, checked, confirmed, summary, keyFacts, pictures}, to_check); (None, []) without AI output.
    score = share of the checked numbers, names and key facts that the PDF confirms."""
    pages = dict(pages_md)
    described = [e for e in entries if e["status"] == "ok" and e.get("description")]
    for e in described:             # what the vision model wrote cannot confirm the text model
        own_text = e.get("ocrText") or e.get("labels")
        from_model = e.get("chart") and e["chart"].get("source", "vision") == "vision"
        if e["page"] in pages:
            pages[e["page"]] = pages[e["page"]].replace(
                e["description"] if own_text and not from_model else image_markdown(e), "")
    markdown = "\n\n".join(md for _, md in sorted(pages.items()))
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
        checked, missing = check_claims(text, markdown + "\n" + properties)
        add("summary", checked, missing)
        to_check += [{"what": f"summary: '{c}'", "why": "not found in the PDF's text"} for c in missing]
    if analysis.get("keyFacts"):
        doc = Lines(markdown + "\n" + properties)
        for f in analysis["keyFacts"]:
            f["problem"] = fact_problem(f["field"], f["value"], doc)
            add("keyFacts", 1, [f"{f['field']}: {f['value']}"] if f["problem"] else [])
            if f["problem"] and f.get("foundInText"):       # the others are listed by accuracy_report
                to_check.append({"what": f"key fact '{f['field']}: {f['value']}'", "why": f["problem"]})
    for e in described:
        own_text = "\n".join([e.get("ocrText") or "", *map(str, e.get("labels") or [])])
        if own_text.strip():        # a picture without text: nothing to compare with
            checked, missing = check_claims(e["description"], own_text + "\n" + pages.get(e["page"], ""))
            add("pictures", checked, missing)
            to_check += [{"what": f"{e['file']} (page {e['page']})",
                          "why": f"'{c}' in its description is not in the picture's text or on the page"} for c in missing]
    if not parts:
        return None, []
    checked, right = (sum(p[k] for p in parts.values()) for k in ("checked", "confirmed"))
    return {"score": round(right / checked * 100, 1) if checked else None, "checked": checked, "confirmed": right,
            **parts}, to_check[:20]
