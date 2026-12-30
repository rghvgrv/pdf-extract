"""Document analysis with the text model: type, title, one-sentence summary, key facts."""
import re
import unicodedata

from pdf_extract.config import MAX_PROMPT_TOKENS
from pdf_extract.prompts import ANALYSIS_PROMPT, DOCUMENT_TYPES, SECTION_PROMPT
from pdf_extract.text import fit_tokens, normalize_text, page_range, split_text, token_estimate
from pdf_extract.llm import ask_llm_json
from pdf_extract.markdown import llm_text


def group_pages(page_texts, max_tokens):
    parts, pages, current = [], [], ""
    for page, text in page_texts:
        tokens = token_estimate(text)
        if tokens > max_tokens:
            if current.strip():
                parts.append((pages, current))
                pages, current = [], ""
            max_chars = int(len(text) * max_tokens / tokens * 0.9)   # density varies inside a page
            parts += [([page], piece) for piece in split_text(text, max_chars)]
            continue
        if current and token_estimate(current) + tokens + 1 > max_tokens:
            parts.append((pages, current))
            pages, current = [], ""
        current += text + "\n\n"
        pages.append(page)
    if current.strip():
        parts.append((pages, current))
    return parts


def merge_facts(replies):
    merged, index = [], {}
    for data in replies:
        for item in (data.get("keyFacts") if isinstance(data, dict) else None) or []:
            if not isinstance(item, dict):
                continue
            field, value = str(item.get("field") or "").strip(), str(
                item.get("value") or "").strip()
            if not value:
                continue
            try:
                page = int(item.get("page") or 0) or None
            except (TypeError, ValueError):
                page = None
            key = (normalize_text(field), normalize_text(value))
            if key in index:
                if page and page not in index[key]["pages"]:
                    index[key]["pages"] = sorted(index[key]["pages"] + [page])
                continue
            index[key] = {"field": field, "value": value,
                          "pages": [page] if page else []}
            merged.append(index[key])
    return merged


def document_type(answer):
    """The model's documentType as one of DOCUMENT_TYPES ("Pay Slip" -> payslip, "Tax Invoice" ->
    invoice): the longest one named in the answer, else "other". Empty stays empty."""
    plain = re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFKD", str(answer or "").lower()))      # résumé
    words = re.sub(r"ies\b", "y", " ".join(re.findall(r"[a-z]+", plain)))
    if not words:
        return ""
    joined = words.replace(" ", "")
    named = [t for t in DOCUMENT_TYPES if t.replace(" ", "") in (joined, joined.removesuffix("s")) or re.search(rf"\b{t}s?\b", words)]
    return max(named, key=len, default="other")


def analyse(pages_md, entries, facts, settings, run):
    page_texts = [(n, llm_text(f"<!-- page {n} -->\n{md}"))
                  for n, md in sorted(pages_md.items())]
    full_text = "\n\n".join(t for _, t in page_texts)
    outline = "\n".join(ln for ln in full_text.splitlines()
                        if ln.startswith("#"))
    outline = fit_tokens(outline, MAX_PROMPT_TOKENS // 7)
    context = [f"{k}: {facts['properties'][k]}" for k in ("title", "author", "subject", "keywords")
               if facts["properties"].get(k)]
    context += [f"logo (page {e['page']}): {(e['ocrText'] or e['description'])[:200]}"
                for e in entries if e["status"] == "ok" and e["kind"] == "logo"
                and (e["ocrText"] or e["description"])]
    context += [
        f"bookmark: {'  ' * (o['level'] - 1)}{o['title']}" for o in facts["outline"]][:40]

    parts = group_pages(page_texts, MAX_PROMPT_TOKENS)
    replies, tin, tout = [], 0, 0
    loop = len(parts) > 1 and settings.full_analysis
    planned = len(parts) + 1 if loop else 1
    if loop:
        for i, (pages, text) in enumerate(parts, 1):
            run.info(
                f"part {i}/{len(parts)} (pages {page_range(pages)}, {len(text):,} characters) ...")
            data, a, b = ask_llm_json(
                SECTION_PROMPT.replace("<<TEXT>>", text), run, settings.text_model)
            replies.append(data)
            tin, tout = tin + a, tout + b
            run.progress(i, planned, "LLM calls")

    header = [f"DOCUMENT OUTLINE:\n{outline}"] if outline else []
    if context:
        header.append("PDF PROPERTIES / LOGOS / BOOKMARKS:\n" +
                      fit_tokens("\n".join(context), MAX_PROMPT_TOKENS // 10))
    header = "\n\n".join(header) + "\n\nDOCUMENT TEXT (start):\n"
    sample = fit_tokens(header + full_text, MAX_PROMPT_TOKENS)
    analysis, a, b = ask_llm_json(
        ANALYSIS_PROMPT.replace("<<TEXT>>", sample), run, settings.text_model)
    run.progress(planned, planned, "LLM calls")
    analysis["keyFacts"] = merge_facts(replies + [analysis])
    analysis["documentType"] = document_type(analysis.get("documentType"))
    return analysis, tin + a, tout + b
