"""Answer a question from a run's chunks with a local Ollama model, and check the answer.

    .venv\\Scripts\\python.exe -m rag.ask output\\<run> "a question"

Run `python -m rag.embed output\\<run>` first. The model sees only the closest
chunks, numbered, and must cite them as [1], [2]...; every number in its answer
is then looked up in the excerpts it cites, and any it cannot find there is flagged.
When no chunk is close enough to the question, the model is not asked at all. An
excerpt the extraction had doubts about (an unsure table, a scan) is named with the
reason: the answer can be true to the excerpt and still wrong.
"""
import re
import sys

import ollama

from pdf_extract.config import LLM_CONTEXT_TOKENS, LLM_TEMPERATURE
from pdf_extract.prompts import ANSWER_PROMPT
from rag.embed import TOP_K, search

ANSWER_MODEL = "qwen2.5:3b"       # 7B models need 6 to 10 GB free, often too much on a laptop
CITATION = r"\[(\d+(?:\s*,\s*\d+)*)\]"          # [2] or [1, 3]
# below this best score the documents most likely do not hold the answer, and a small model
# would still find something to say (a table's "Staff costs" given as the CEO's salary)
MIN_SCORE = 0.60    # ponytail: set from 6 test questions (answerable 0.66-0.75, not 0.57); re-measure on a real question set
NOT_FOUND = "The documents do not say."


def numbers(text):
    return {n.replace(",", "") for n in re.findall(r"\d(?:[\d,.]*\d)?", text)}


def check(answer, excerpts):
    """The excerpts the answer cites (1-based), and its numbers found in none of them."""
    cited = sorted({int(n) for group in re.findall(CITATION, answer) for n in group.split(",")
                    if 1 <= int(n) <= len(excerpts)})
    known = set().union(*(numbers(excerpts[i - 1]) for i in cited))
    return cited, sorted(numbers(re.sub(CITATION, " ", answer)) - known)


def doubts(hits, cited):
    """[(excerpt number, its chunk, why)] of the cited excerpts the extraction was not sure of."""
    return [(i, hits[i - 1][1], why) for i in cited for why in hits[i - 1][1]["metadata"].get("toCheck", [])]


def ask(run, question, k=TOP_K):
    hits = search(run, question, k)
    if hits[0][0] < MIN_SCORE:
        return NOT_FOUND, hits, [], []
    excerpts = [c["text"] for _, c in hits]
    prompt = ANSWER_PROMPT.replace("<<EXCERPTS>>", "\n\n".join(f"[{i}]\n{t}" for i, t in enumerate(excerpts, 1))) \
                          .replace("<<QUESTION>>", question)
    reply = ollama.chat(model=ANSWER_MODEL, messages=[{"role": "user", "content": prompt}],
                        options={"temperature": LLM_TEMPERATURE, "num_ctx": LLM_CONTEXT_TOKENS})
    answer = reply["message"]["content"].strip()
    cited, unchecked = check(answer, excerpts)
    return answer, hits, cited, unchecked


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    answer, hits, cited, unchecked = ask(sys.argv[1], sys.argv[2])
    print(f"\n{answer}\n")
    for i, (score, c) in enumerate(hits, 1):
        print(f"[{i}] {'cited ' if i in cited else '      '}{c['id']} (page {c['metadata']['pages']}, score {score:.3f})")
    if answer == NOT_FOUND:
        print(f"\nCHECK: no chunk scores {MIN_SCORE} or more, so the model was not asked")
    elif not re.sub(CITATION, "", answer).strip(" ."):
        print("\nCHECK: the answer is only a citation - no answer")
    elif not cited:
        print("\nCHECK: the answer cites no excerpt - treat it as unverified")
    elif unchecked:
        print(f"\nCHECK: not found in the cited excerpts: {', '.join(unchecked)}")
    else:
        print("\nCHECK: every number in the answer is in the excerpts it cites")
    for i, c, why in doubts(hits, cited):
        print(f"CHECK THE PDF: excerpt [{i}], page {c['metadata']['pages']}: {why}")
