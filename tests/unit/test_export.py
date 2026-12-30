"""Files for people: nothing from the lender may become a formula or markup (RPT-03)."""

import io

import openpyxl
import pypdf

from mizan import export
from mizan.security import User

LOAN = {
    "loan_id": "L1", "sector": '=HYPERLINK("http://x")', "district": "አዲስ አበባ", "product": "#eval(1) *x*",
    "currency": "+ETB", "outstanding": 1234567.5,
}  # fmt: skip


def page(count):
    items = [
        {**LOAN, "rank": i, "main_reason": None, "records_set_aside": 0, "weeks_flagged": 1, "decision_status": "none"}
        for i in range(1, count + 1)
    ]
    empty = {"count": 0, "items": []}
    return {"as_of": "2025-03-31", "items": items, "hidden": empty, "insufficient_history": empty,
            "total_flagged": count, "capacity": count, "left_off": 0}  # fmt: skip


def test_lender_text_stays_text():
    d = export.weekly_list(page(1), {"district": "አዲስ አበባ"}, User("Łukasz ኃይሌ", "officer", ()))
    book = openpyxl.load_workbook(io.BytesIO(export.make("xlsx", d)))
    values = {h.value: c for h, c in zip(book["List"][1], book["List"][2], strict=True)}
    assert values["Sector"].data_type == "s"
    assert values["Sector"].value == '=HYPERLINK("http://x")'
    assert values["Currency"].data_type == "s"
    assert values["Outstanding"].value == 1234567.5
    text = pypdf.PdfReader(io.BytesIO(export.make("pdf", d))).pages[0].extract_text()
    text = " ".join(text.split())  # a narrow column breaks its lines
    assert "አዲስ" in text and "#eval(1) *x*" in text and "1,234,568" in text and "Łukasz ኃይሌ" in text


def test_a_long_list_keeps_every_row():
    reader = pypdf.PdfReader(
        io.BytesIO(export.make("pdf", export.weekly_list(page(501), {}, User("a", "auditor", ()))))
    )
    text = "\n".join(p.extract_text() for p in reader.pages)
    assert text.count("L1") == 501


def test_long_words_break_inside_their_column():
    w = page(1)
    w["items"][0] |= {"loan_id": "DBE-HAWASSA-2021-000123456", "district": "SouthNationsNationalitiesAndPeoples"}
    first = pypdf.PdfReader(io.BytesIO(export.make("pdf", export.weekly_list(w, {}, User("a", "auditor", ())))))
    parts = [s.replace("\u200b", "").strip() for s in first.pages[0].extract_text().splitlines()]
    whole = "".join(parts)
    for word in ("DBE-HAWASSA-2021-000123456", "SouthNationsNationalitiesAndPeoples"):
        assert word[:4] in whole and not any(word[-20:] in s for s in parts), parts


def test_sme_is_written_as_on_the_page():
    assert export.words("sme") == "SME"
    assert export.words("lease_finance") == "Lease finance"
