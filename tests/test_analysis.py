"""Document analysis without a model: one type from a fixed list, key facts from every part of a
long document, no long summary."""
import pytest

from pdf_extract import analysis
from pdf_extract.config import Settings
from pdf_extract.prompts import ANALYSIS_PROMPT, DOCUMENT_TYPES
from pdf_extract.runlog import Run


@pytest.mark.parametrize("answer, right", [
    ("invoice", "invoice"), ("Tax Invoice", "invoice"), ("Pay Slip", "payslip"), ("Research Paper", "research paper"),
    ("scientific report", "report"), ("Tax form (W-9)", "tax form"), ("Bank statements", "bank statement"),
    ("Résumé", "resume"), ("policies", "policy"), ("Pay Slips", "payslip"), ("Test Document", "other"), ("information", "other"), ("", ""), (None, "")])
def test_document_type_is_from_the_list(answer, right):
    assert analysis.document_type(answer) == right
    assert right in DOCUMENT_TYPES + ("",)


def test_the_model_gets_the_list():
    assert ", ".join(DOCUMENT_TYPES) in ANALYSIS_PROMPT and "<<TYPES>>" not in ANALYSIS_PROMPT


@pytest.mark.parametrize("full, calls", [(True, 4), (False, 1)])
def test_key_facts_of_every_part(monkeypatch, full, calls):
    sent = []

    def fake(prompt, run, model):
        sent.append(prompt)
        fact = {"field": "Code", "value": next(v for v in ("AAA", "BBB", "CCC") if v in prompt), "page": 1}
        return ({"documentType": "Tax Invoice", "shortSummary": "A bill.", "keyFacts": [fact]}, 10, 1)
    monkeypatch.setattr(analysis, "ask_llm_json", fake)
    pages = {n: f"# {code}\n\n" + "word " * 9000 for n, code in enumerate(("AAA", "BBB", "CCC"), 1)}
    monkeypatch.setattr(analysis, "MAX_PROMPT_TOKENS", 16000)
    a, tokens_in, _ = analysis.analyse(pages, [], {"properties": {}, "outline": []}, Settings(full_analysis=full), Run("x"))
    assert len(sent) == calls and tokens_in == 10 * calls
    assert [f["value"] for f in a["keyFacts"]] == (["AAA", "BBB", "CCC"] if full else ["AAA"])
    assert a["documentType"] == "invoice" and a["shortSummary"] == "A bill."
    assert not {"summary", "keyPoints", "partSummaries"} & set(a)
    assert all(code in sent[-1] for code in ("AAA", "BBB", "CCC"))      # the last call sees every heading
