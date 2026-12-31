"""Score the question answering (rag/ask.py) on questions whose right answers are known.

    .venv\\Scripts\\python.exe evaluate_answers.py output\\<run>\\Doc_table_structures_test

The questions are about Doc/table_structures_test.pdf; the answers were read off its pages.
Needs Ollama with nomic-embed-text and qwen2.5:3b."""
import re
import sys

from pdf_extract.accuracy import in_text
from pdf_extract.ai_score import claims
from pdf_extract.text import normalize_text
from rag.ask import CITATION, MIN_SCORE, NOT_FOUND, ask, doubts
from rag.embed import build

QUESTIONS = [       # (question, the right answer), or None: the PDF does not say
    ("What is the monthly rate of the roll-off container?", "$455.00"),
    ("What is the email address of Grace Obi?", "billing@example.com"),
    ("Were the October invoices paid on time?", "No"),
    ("What does the fee code CT mean?", "Contamination fee"),
    ("Which truck does the driver D. Patel use?", "T-109"),
    ("What is the price per ton of mixed glass?", "-$12.00"),
    ("What is the condition of the asset EQ-0433?", "Poor"),
    ("What is the rate of the lock service fee?", "$8.00"),
    ("Who drives Route D on Thursday?", "Lindqvist"),
    ("What are the opening hours of Quarry MRF?", "05:00-19:00"),
    ("Which size does the swap request SW-304 change to?", "30 yd"),
    ("What is the account number of the customer Harbor Point Residences LLC?", "NWS-0044-18832"),
    ("How many tons of landfill waste did Elk Bend Storage have in 2025?", "316"),
    ("Who is the owner of the change request CR-1104?", "P. Raman"),
    ("What is the salary of the chief executive?", None),
    ("Who won the 2018 world cup?", None),
    ("What is the bank account number of Northwind Bank?", None),
    ("How many employees does the company have?", None),
    ("What is the monthly rate of a 60 yd container?", None),
    ("What is the email address of Victor Lindgren?", None),
]
REFUSAL = r"do(es)? not|don't|doesn't|no (mention|information|data|record)|not (mentioned|provided|specified|given|listed|included|found|available|stated)|cannot"


def grade(question, expected, answer):
    """(right?, refused?). A refusal is no answer, not even to a question answered by "No", and an
    "answer" that says something is missing and then names a value is no refusal."""
    answer = re.sub(CITATION, " ", answer)
    new = [c for c in claims(answer) if not in_text(normalize_text(c), normalize_text(question))]
    refused = NOT_FOUND in answer or (re.search(REFUSAL, answer, re.I) is not None and not new)
    if expected is None:
        return refused, refused
    return not refused and in_text(normalize_text(expected), normalize_text(answer)), refused


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.stdout.reconfigure(encoding="utf-8")
    build(sys.argv[1])
    right = {"answered": 0, "refused": 0, "retrieved": 0, "warned": 0, "doubtful": 0, "doubtful_ok": 0}
    for question, expected in QUESTIONS:
        answer, hits, cited, unchecked = ask(sys.argv[1], question)
        ok, refused = grade(question, expected, answer)
        if expected is None:
            right["refused"] += ok
        else:
            right["answered"] += ok
            right["retrieved"] += any(in_text(normalize_text(expected), normalize_text(c["text"])) for _, c in hits)
        warned = not refused and (not cited or bool(unchecked))
        right["warned"] += not ok and warned
        source = bool(doubts(hits, cited))      # rag/ask.py prints CHECK THE PDF
        right["doubtful_ok" if ok else "doubtful"] += source
        print(f"{'ok   ' if ok else 'WRONG'} {hits[0][0]:.2f}  {question}\n             {answer[:200]!r}"
              + ("" if ok else f"  expected: {expected or 'a refusal'}{', flagged as unverified' if warned else ''}")
              + (", from a source to check" if source else ""), flush=True)
    known = sum(e is not None for _, e in QUESTIONS)
    total, wrong = len(QUESTIONS), len(QUESTIONS) - right["answered"] - right["refused"]
    print(f"\nright answers    {right['answered']} / {known}\nright refusals   {right['refused']} / {total - known}  (MIN_SCORE {MIN_SCORE})"
          f"\nanswer retrieved  {right['retrieved']} / {known}"
          f"\nANSWER SCORE     {(total - wrong) / total * 100:.0f}%  ({wrong} wrong, {right['warned']} of them flagged by the answer check)"
          f"\nCHECK THE PDF    on {right['doubtful']} of the {wrong} wrong answers and {right['doubtful_ok']} of the {total - wrong} right ones")
