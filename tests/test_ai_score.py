"""Score of the AI output (pdf_extract/ai_score.py) on made-up text: no Docling, no models."""
import pytest

from evaluate_answers import grade
from pdf_extract.ai_score import ai_score, claims
from pdf_extract.markdown import image_markdown

FORM = """## Membership form

| First name: | Asha | Last name: | Rao |
|---|---|---|---|
| City: | Pune | Phone: | 98765 |

| Plan | Price |
|---|---|
| Gold | $1,250.00 |
| Silver | $800.00 |

Manager: Lena Voss Due date: 12/28/2026

2. How often do you visit?

- [ ] Weekly

- [x] Monthly

Do you smoke? ☐ Yes ☑ No
"""


def problems(*facts, text=FORM):
    analysis = {"keyFacts": [{"field": f, "value": v, "foundInText": True} for f, v in facts]}
    score, to_check = ai_score(analysis, {1: text}, [])
    assert score["confirmed"] == score["checked"] - len(to_check)
    return [f["problem"] for f in analysis["keyFacts"]]


@pytest.mark.parametrize("field, value", [
    ("First name", "Asha"), ("Last name", "Rao"), ("Phone", "98765"), ("Selected plan", "Gold"), ("Price", "$800.00"),
    ("Price", "$1,250.00, $800.00"), ("Manager", "Lena Voss"), ("Due date", "12/28/2026"),
    ("How often do you visit?", "Monthly"), ("Do you smoke?", "No")])
def test_a_value_beside_its_label_is_confirmed(field, value):
    assert problems((field, value)) == [None]


@pytest.mark.parametrize("field, value, why", [
    ("Last name", "Asha", "not beside"), ("First name", "Rao", "not beside"), ("City", "98765", "not beside"),
    ("Phone", "Pune", "not beside"), ("Manager", "12/28/2026", "not beside"), ("Phone", "98766", "not in the PDF"),
    ("Chief executive", "Asha", "this label is not"), ("How often do you visit?", "Weekly", "not ticked"),
    ("Do you smoke?", "Yes", "not ticked")])
def test_a_wrong_label_value_or_tick_is_caught(field, value, why):
    assert why in problems((field, value))[0]


def test_two_tables_in_a_row_keep_their_own_headers():
    text = "| Code | Qty |\n|---|---|\n| A1 | 40 |\n\n| Month | Paid |\n|---|---|\n| Oct | 55 |"
    assert problems(("Month", "Oct"), ("Code", "Oct"), text=text)[0] is None
    assert problems(("Code", "Oct"), text=text)[0]


def test_a_column_with_nearly_the_same_name_is_not_the_right_one():
    text = "Values of bc (V/dec) and ba (V/dec):\n\n| bc (V/dec) | ba (V/dec) |\n|---|---|\n| 0.0335 | 0.0409 |"
    assert problems(("bc (V/dec)", "0.0335"), text=text) == [None]
    assert "not beside" in problems(("bc (V/dec)", "0.0409"), text=text)[0]


def test_numbers_and_names_in_the_summary():
    summary = "The form is for Asha Rao of Pune. She pays $1,250.00 by 12/28/2026."
    score, to_check = ai_score({"shortSummary": summary}, {1: FORM}, [])
    assert (score["score"], score["checked"], to_check) == (100.0, 4, [])
    # the digits of a wrong amount all stand somewhere, one by one: still wrong
    score, to_check = ai_score({"shortSummary": "Signed by Victor Lindgren for $1,800.28."}, {1: FORM}, [])
    assert score["summary"]["notConfirmed"] == ["$1,800.28", "Victor Lindgren"] and score["score"] == 0
    assert len(to_check) == 2
    assert claims("The plan has 3 parts. SEM shows it.") == ["SEM"]      # a lone digit proves nothing


def picture(**k):
    return {"status": "ok", "page": 1, "kind": "photo", "title": "", "file": "images/image_1.png", "ocrText": "", "labels": None,
            "codes": [], "chart": None, "visibleText": "", "description": "", **k}


def test_picture_text_confirms_a_description_but_never_the_model_itself():
    e = picture(description="A sign of Harbor Point with the number 4711.", ocrText="HARBOR POINT")
    score, to_check = ai_score({"shortSummary": "It cites case 4711."}, {1: "Text\n\n" + image_markdown(e)}, [e])
    assert score["pictures"] == {"checked": 2, "confirmed": 1, "notConfirmed": ["4711"]}
    assert score["summary"]["notConfirmed"] == ["4711"]                  # only the description says so
    assert to_check[1]["what"] == "images/image_1.png (page 1)"
    # nothing to compare a picture without text with
    score, _ = ai_score({}, {1: "Text"}, [picture(description="A dog named Rex.")])
    assert score is None


def test_no_ai_output_no_score():
    assert ai_score({}, {1: FORM}, []) == (None, [])
    assert ai_score({"shortSummary": "It is a form."}, {1: FORM}, [])[0]["score"] is None     # nothing to check in it


def summary_score(summary, text, entries=(), properties=""):
    score, _ = ai_score({"shortSummary": summary}, {1: text}, list(entries), properties)
    return score["confirmed"], score["checked"]


@pytest.mark.parametrize("summary, text, right", [
    ("Glass costs $12.00 per ton.", "Mixed glass: -$12.00 per ton", False),
    ("Glass costs -$12.00 per ton.", "Mixed glass: $12.00 per ton", False),
    ("Glass costs -$12.00 per ton.", "Mixed glass: −$12.00 per ton", True),
    ("The variance is -$2,222.10.", "| Variance |\n|---|\n| (2,222.10) |", True),
    ("The variance is $2,222.10.", "| Variance |\n|---|\n| (2,222.10) |", False),
    ("They got a credit of $15.00.", "| Credits |\n|---|\n| ($15.00) |", True),        # the word says it
    ("The net pay is $149.50.", "He gets the net pay ($149.50) monthly", True),        # an aside, no minus
    ("The net pay ($149.50) is paid.", "Net pay: $149.50", True),
    ("Pages 10 are read.", "Pages 5-10", True), ("Item 12 is new.", "- 12 boxes", True)])
def test_the_sign_of_a_number_counts(summary, text, right):
    assert summary_score(summary, text) == (int(right), 1)


@pytest.mark.parametrize("summary, text, right", [
    ("Report by John Smith.", "Author: John Doe. Reviewer: Alice Smith.", False),
    ("Made in the US.", "Voltage u = 5V", False),
    ("It is for Jane Sample.", "Customer: Jane Q. Sample", True),
    ("Signed by Asha Rao.", "| First name: | Asha | Last name: | Rao |", True),
    ("It explains PDFs.", "A PDF file", True), ("It sums up Asha's invoice.", "Customer: Asha Rao", True),
    ("Signed by Dr. Victor Lindgren.", "Dr Victor Lindgren", True), ("Signed by Mr. Victor Rao.", "Asha Rao", False)])
def test_the_words_of_a_name_must_stand_together(summary, text, right):
    assert summary_score(summary, text) == (int(right), 1)


def test_a_title_does_not_end_the_sentence():
    assert claims("The contract was signed by Dr. Victor Lindgren.") == ["Victor Lindgren"]


@pytest.mark.parametrize("field, value, text", [
    ("Q1 Sales", "200", "| Q1 | Q2 |\n|---|---|\n| Sales | Sales |\n| 100 | 200 |"),
    ("First billing date", "2026-01-10", "First shipping date: 2026-01-10"),
    ("Min temperature (C)", "42", "| Max temperature (C) |\n|---|\n| 42 |"),
    ("Amount due to vendor", "500", "| To | 500 |"),
    ("Account No", "999", "| No | Value |\n|---|---|\n| 999 | 1 |"),
    ("Due date", "12/01/2026", "Date: 12/01/2026\n\nDue date: 12/28/2026"),
    ("Option", "Weekly", "Option:\n| ☐ | Weekly |\n| ☑ | Monthly |"),
    ("Amount", "$50", "Amount: ☐ $50 ☑ $100"), ("Option", "Weekly", "Option: ☐ (a) Weekly ☑ (b) Monthly"),
    ("Variance", "$12.00", "Variance: ($12.00)")])
def test_a_sibling_label_or_empty_box_is_caught(field, value, text):
    assert problems((field, value), text=text)[0]


@pytest.mark.parametrize("field, value, text", [
    ("Q1 Sales", "100", "| Q1 | Q2 |\n|---|---|\n| Sales | Sales |\n| 100 | 200 |"),
    ("Invoice total", "$5.00", "| Invoice | Amount |\n|---|---|\n| Invoice total | $5.00 |"),
    ("Fee schedule", "Extra pickup", "## Fee schedule\n\n| Fee | Rate |\n|---|---|\n| Pallet | $9.00 |\n| Extra pickup | $45.00 |"),
    ("Silver note", "from June", "| Plan | Chosen | Silver note |\n|---|---|---|\n| Silver | ☐ | from June |"),
    ("Do you smoke?", "No", "Do you smoke? [ ] Yes [X] No"), ("Option", "Monthly", "Option: ☐ (a) Weekly ☑ (b) Monthly"),
    ("Credit", "$15.00", "Credit: ($15.00)")])
def test_a_right_fact_is_not_flagged(field, value, text):
    assert problems((field, value), text=text) == [None]


def test_nothing_from_the_vision_model_confirms_the_text_model():
    chart = {"chartType": "bar", "columns": ["Q", "V"], "rows": [["Q1", "9999"]], "source": "vision", "estimated": False,
             "xAxis": "", "yAxis": "", "unit": ""}
    for e in (picture(chart=chart), picture(title="Sales 9999"), picture(visibleText="9999")):
        assert summary_score("Sales reached 9999.", "Intro\n\n" + image_markdown(e), [e]) == (0, 1)
    vector = picture(chart={**chart, "source": "vector"})           # read from the PDF's own drawing
    assert summary_score("Sales reached 9999.", "Intro\n\n" + image_markdown(vector), [vector]) == (1, 1)
    # visibleText is the vision model's own reading: it cannot confirm that model's description either
    e = picture(description="Shows code 4711.", visibleText="CODE 4711")
    assert ai_score({}, {1: image_markdown(e)}, [e]) == (None, [])


def test_a_description_repeating_the_pdf_leaves_the_pdf_text():
    e = picture(description="Total revenue $1,250", ocrText="chart")
    score, to_check = ai_score({"shortSummary": "Total revenue $1,250 for Q1."}, {1: "Total revenue $1,250 for Q1.\n\n" + image_markdown(e)}, [e])
    assert (score["score"], to_check) == (100.0, [])


def test_pdf_properties_have_their_own_labels():
    def check(field):
        return ai_score({"keyFacts": [{"field": field, "value": "Jane Doe"}]}, {1: "# End\nLast line."}, [], "author: Jane Doe")[0]["score"]
    assert (check("Author"), check("End")) == (100.0, 0.0)


def test_many_doubts_about_the_summary_do_not_hide_the_others():
    analysis = {"shortSummary": " ".join(str(1000 + i) for i in range(25)),
                "keyFacts": [{"field": "Phone", "value": "999", "foundInText": True}]}
    e = picture(description="Shows code 4711.", ocrText="x")
    score, to_check = ai_score(analysis, {1: "Phone: 111"}, [e])
    assert score["checked"] == 27 and len(to_check) == 12
    assert to_check[10]["what"].startswith("key fact") and to_check[11]["what"].startswith("images/")
    assert to_check[11]["pages"] == [e["page"]]             # the description is in that page's RAG chunk


@pytest.mark.parametrize("expected, answer, right", [
    (None, "The documents do not say.", True), (None, "The table does not contain the salary [1].", True),
    (None, "There is no record of a discount, so the salary is $500,000.", False),
    (None, "It is not stated, but Victor Lindgren earns it.", False),
    ("No", "No [1] [3]", True), ("No", "There is no information about October invoices.", False),
    ("No", "The documents do not say.", False),
    ("-$12.00", "The price is -$12.00 [1].", True), ("-$12.00", "The price is $12.00 [1].", False)])
def test_answers_are_graded(expected, answer, right):
    question = "Were the October invoices paid?" if expected == "No" else "What is the salary?"
    assert grade(question, expected, answer)[0] is right
