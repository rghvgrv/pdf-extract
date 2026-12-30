"""Score of the AI output (pdf_extract/ai_score.py) on made-up text: no Docling, no models."""
import pytest

from pdf_extract.ai_score import ai_score, claims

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
    score, to_check = ai_score({"summary": summary}, {1: FORM}, [])
    assert (score["score"], score["checked"], to_check) == (100.0, 4, [])
    # the digits of a wrong amount all stand somewhere, one by one: still wrong
    score, to_check = ai_score({"summary": "Signed by Victor Lindgren for $1,800.28."}, {1: FORM}, [])
    assert score["summary"]["notConfirmed"] == ["$1,800.28", "Victor Lindgren"] and score["score"] == 0
    assert len(to_check) == 2
    assert claims("The plan has 3 parts. SEM shows it.") == ["SEM"]      # a lone digit proves nothing


def picture(**k):
    return {"status": "ok", "page": 1, "kind": "photo", "title": "", "file": "images/image_1.png", "ocrText": "", "labels": None,
            "codes": [], "chart": None, "visibleText": "", **k}


def test_picture_text_confirms_a_description_but_never_the_model_itself():
    e = picture(description="A sign of Harbor Point with the number 4711.", ocrText="HARBOR POINT")
    score, to_check = ai_score({"summary": "It cites case 4711."}, {1: "Text\n\n" + e["description"]}, [e])
    assert score["pictures"] == {"checked": 2, "confirmed": 1, "notConfirmed": ["4711"]}
    assert score["summary"]["notConfirmed"] == ["4711"]                  # only the description says so
    assert to_check[1]["what"] == "images/image_1.png (page 1)"
    # nothing to compare a picture without text with
    score, _ = ai_score({}, {1: "Text"}, [picture(description="A dog named Rex.")])
    assert score is None


def test_no_ai_output_no_score():
    assert ai_score({}, {1: FORM}, []) == (None, [])
    assert ai_score({"summary": "It is a form."}, {1: FORM}, [])[0]["score"] is None     # nothing to check in it
