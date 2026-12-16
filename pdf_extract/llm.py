"""Calls to the local Ollama models, and their token usage."""
import io
import json
import re

from pdf_extract.config import (LLM_ANSWER_TOKENS, LLM_CONTEXT_TOKENS, LLM_TEMPERATURE, TEXT_MODEL, VISION_ANSWER_TOKENS,
    VISION_MAX_SIDE_PX, VISION_MODEL)
from pdf_extract.prompts import VISION_PROMPT


LLM_USAGE = {}   # tokens per use of the models (analysis / pictures / tables), reset for every PDF


def count_usage(use, response):
    u = LLM_USAGE.setdefault(use, {"calls": 0, "input": 0, "output": 0})
    u["calls"] += 1
    u["input"] += getattr(response, "prompt_eval_count", 0) or 0
    u["output"] += getattr(response, "eval_count", 0) or 0


def parse_json_reply(content):
    content = (content or "").strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", content, re.S)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
    return {"error": "the model did not return valid JSON", "raw": content}


def close_cut_json(content):
    """An answer cut at the token limit, kept up to its last complete value:
    '{"a": 1, "b": [{"x": 2}, {"y"' -> {"a": 1, "b": [{"x": 2}]}. None if nothing fits."""
    start = content.find("{")
    if start < 0:
        return None
    text, ends = content[start:], []
    stack, in_str, esc = [], False, False
    for i, ch in enumerate(text):          # where each object / list closes, and what is open there
        if in_str:
            esc, in_str = (not esc and ch == "\\"), in_str and (esc or ch != '"')
            continue
        if ch == '"':
            in_str = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]" and stack:
            stack.pop()
            ends.append((i, "".join(reversed(stack))))
    for i, closers in reversed(ends):
        try:
            data = json.loads(text[: i + 1] + closers)
            return data if isinstance(data, dict) else None
        except json.JSONDecodeError:
            continue
    return None


def ask_vision(image, hint, model=VISION_MODEL):
    from ollama import chat
    small = image.convert("RGB")
    small.thumbnail((VISION_MAX_SIDE_PX, VISION_MAX_SIDE_PX))
    buffer = io.BytesIO()
    small.save(buffer, format="PNG")
    response = chat(
        model=model, format="json",
        messages=[{"role": "user", "content": VISION_PROMPT.replace("<<HINT>>", hint),
                   "images": [buffer.getvalue()]}],
        options={"temperature": LLM_TEMPERATURE, "num_ctx": LLM_CONTEXT_TOKENS,
                 "num_predict": VISION_ANSWER_TOKENS})
    count_usage("pictures", response)
    data = parse_json_reply(response.message.content)
    return data if isinstance(data, dict) else {"error": "unexpected reply", "raw": str(data)}


# ======================================================================
# ANALYSIS (text model)
# ======================================================================

def ask_llm_json(prompt, run, model=TEXT_MODEL):
    from ollama import chat
    try:
        r = chat(model=model, format="json", messages=[{"role": "user", "content": prompt}],
                 options={"temperature": LLM_TEMPERATURE, "num_ctx": LLM_CONTEXT_TOKENS,
                          "num_predict": LLM_ANSWER_TOKENS})
    except Exception as ex:
        run.error(f"LLM call failed ({model}): {ex} - is Ollama running?")
        return {"error": str(ex)}, 0, 0
    count_usage("analysis", r)
    tin, tout = getattr(r, "prompt_eval_count", 0) or 0, getattr(
        r, "eval_count", 0) or 0
    if tin + LLM_ANSWER_TOKENS > LLM_CONTEXT_TOKENS:
        run.warn(
            "prompt larger than planned, its end may be cut - lower CHARS_PER_TOKEN")   # ponytail: estimate, not the tokenizer
    data = parse_json_reply(r.message.content)
    if not isinstance(data, dict):
        data = {"error": "unexpected reply", "raw": str(data)}
    # only here: a cut table-layout answer must fail (it is cached), not come back with keys missing
    if "raw" in data and (cut := close_cut_json(r.message.content)) is not None:
        data = cut
    if "raw" in data:
        cut = f" (answer cut at the {LLM_ANSWER_TOKENS}-token limit)" if tout >= LLM_ANSWER_TOKENS else ""
        run.warn(f"the text model did not return valid JSON{cut} - reply skipped")
    elif tout >= LLM_ANSWER_TOKENS:
        run.warn(f"the text model's answer was cut at the {LLM_ANSWER_TOKENS}-token limit - its complete part is kept")
    return data, tin, tout
