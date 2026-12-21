"""Calls to the local Ollama models, and their token usage."""
import hashlib
import io
import json
import re

from pdf_extract.config import (LLM_ANSWER_TOKENS, LLM_CACHE, LLM_CONTEXT_TOKENS, LLM_TEMPERATURE, TEXT_MODEL,
    VISION_ANSWER_TOKENS, VISION_MAX_SIDE_PX, VISION_MODEL)
from pdf_extract.prompts import VISION_PROMPT


LLM_USAGE = {}   # tokens per use of the models (analysis / pictures / tables), reset for every PDF


def count_usage(use, response):
    u = LLM_USAGE.setdefault(use, {"calls": 0, "input": 0, "output": 0})
    u["calls"] += 1
    u["input"] += getattr(response, "prompt_eval_count", 0) or 0
    u["output"] += getattr(response, "eval_count", 0) or 0


def chat_json(use, model, prompt, options, image=None):
    """ollama.chat in JSON mode, with the answer kept in LLM_CACHE: at temperature 0 the same
    model, prompt, picture and options give the same answer, so a re-run asks nothing.
    (reply text, input tokens, output tokens, from cache); an answer that is not JSON is not kept."""
    key = hashlib.sha256(json.dumps([model, prompt, options]).encode() + (image or b""))
    path = LLM_CACHE / f"{key.hexdigest()}.json"   # ponytail: model name, not digest; a re-pulled model needs the cache deleted
    try:
        c = json.loads(path.read_text(encoding="utf-8"))
        u = LLM_USAGE.setdefault(use, {"calls": 0, "input": 0, "output": 0})
        u["cached"] = u.get("cached", 0) + 1                    # no tokens spent
        return c["content"], c["input"], c["output"], True
    except (OSError, ValueError, KeyError, TypeError):
        pass
    from ollama import chat
    message = {"role": "user", "content": prompt, **({"images": [image]} if image else {})}
    r = chat(model=model, format="json", messages=[message], options=options)
    count_usage(use, r)
    content = r.message.content or ""
    tin, tout = getattr(r, "prompt_eval_count", 0) or 0, getattr(r, "eval_count", 0) or 0
    if "raw" not in parse_json_reply(content):
        LLM_CACHE.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"content": content, "input": tin, "output": tout}), encoding="utf-8")
    return content, tin, tout, False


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
    small = image.convert("RGB")
    small.thumbnail((VISION_MAX_SIDE_PX, VISION_MAX_SIDE_PX))
    buffer = io.BytesIO()
    small.save(buffer, format="PNG")
    content, *_ = chat_json("pictures", model, VISION_PROMPT.replace("<<HINT>>", hint),
                            {"temperature": LLM_TEMPERATURE, "num_ctx": LLM_CONTEXT_TOKENS,
                             "num_predict": VISION_ANSWER_TOKENS}, buffer.getvalue())
    data = parse_json_reply(content)
    return data if isinstance(data, dict) else {"error": "unexpected reply", "raw": str(data)}


# ======================================================================
# ANALYSIS (text model)
# ======================================================================

def ask_llm_json(prompt, run, model=TEXT_MODEL):
    try:
        content, tin, tout, cached = chat_json(
            "analysis", model, prompt, {"temperature": LLM_TEMPERATURE, "num_ctx": LLM_CONTEXT_TOKENS,
                                        "num_predict": LLM_ANSWER_TOKENS})
    except Exception as ex:
        run.error(f"LLM call failed ({model}): {ex} - is Ollama running?")
        return {"error": str(ex)}, 0, 0
    if cached:
        run.info("   answer from the LLM cache (no tokens spent)")
    if tin + LLM_ANSWER_TOKENS > LLM_CONTEXT_TOKENS:
        run.warn(
            "prompt larger than planned, its end may be cut - lower CHARS_PER_TOKEN")   # ponytail: estimate, not the tokenizer
    data = parse_json_reply(content)
    if not isinstance(data, dict):
        data = {"error": "unexpected reply", "raw": str(data)}
    # only here: a cut table-layout answer must fail (it is cached), not come back with keys missing
    if "raw" in data and (cut := close_cut_json(content)) is not None:
        data = cut
    if "raw" in data:
        cut = f" (answer cut at the {LLM_ANSWER_TOKENS}-token limit)" if tout >= LLM_ANSWER_TOKENS else ""
        run.warn(f"the text model did not return valid JSON{cut} - reply skipped")
    elif tout >= LLM_ANSWER_TOKENS:
        run.warn(f"the text model's answer was cut at the {LLM_ANSWER_TOKENS}-token limit - its complete part is kept")
    return (data, 0, 0) if cached else (data, tin, tout)
