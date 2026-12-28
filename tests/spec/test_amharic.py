"""EXP-06: Amharic reasons. A draft is shown to nobody with a loan; a wording is, once its approval is entered.

The wordings used here are test text, not Amharic for a borrower's file. Each has its own word, and its placeholders are
in the opposite order to the English, so that a mixed-up template or number shows.
"""

from __future__ import annotations

import io
import json
import re
import string
import zipfile

import pandas as pd
import pytest

from . import support as s
from .support import T, ethiopian, iso, utc
from .test_exports import LIST_COLUMNS, TYPES, export, exports, flat, pages, table, workbook

LEAD = "risk_lead"
PERIODS = {"PERIOD_ONE": ["start"], "PERIOD": ["start", "end"], "AS_OF": ["day"]}
REFUSED = {"cause": "ምክንያት", "fraud": "ማጭበርበር", "certainly": "በእርግጠኝነት"}
SCRIPT = re.compile(r"[\u1200-\u137f]")  # anything Ethiopic
LETTER = re.compile(r"[\u1200-\u135a]")
DIGIT = re.compile(r"[0-9\u1369-\u137c]")
MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
DATE = rf"\d{{4}}-\d\d-\d\d|\d{{1,2}} (?:{MONTHS})[a-z]* \d{{4}}"
NUMBER = r"-?\d+(?:,\d{3})*(?:\.\d+)?"
ISO_OR_NUMBER = rf"\d{{4}}-\d\d-\d\d|{NUMBER}"
APPROVER = "Test approver, credit"
UNAPPROVED = {"amharic": None, "approved_by": None, "approved_on": None, "set_by": None}


# --- helpers -------------------------------------------------------------------------------------------------------


def names(template):
    return [f for _, f, _, _ in string.Formatter().parse(template) if f is not None]


def fills(template, text):
    """What each placeholder of the template holds in the text; None if the text is not made from it."""
    rx = "".join(re.escape(lit) + ("" if f is None else "(.+?)") for lit, f, _, _ in string.Formatter().parse(template))
    m = re.fullmatch(rx, text)
    return dict(zip(names(template), m.groups(), strict=True)) if m else None


def values(text):
    """The dates (as 2025-03-31) and numbers in a text, in order."""
    return [iso(v) if re.fullmatch(DATE, v) else v for v in re.findall(f"{DATE}|{NUMBER}", text)]


def assert_same_numbers(amharic, wording, english, template):
    """EXP-02, EXP-06: each placeholder holds the English number, alone."""
    am, en = fills(wording, amharic), fills(template, english)
    assert am is not None, f"{amharic!r} is not made from {wording!r}"
    assert en is not None, f"{english!r} is not made from {template!r}"
    assert am.keys() == en.keys()
    for name, shown in am.items():
        assert re.fullmatch(ISO_OR_NUMBER, shown), f"{{{name}}} is {shown!r}, not a number or a date alone"
        assert [shown] == values(en[name]), (name, amharic, english)


def templates(bank, who=LEAD):
    return {i["code"]: i for i in bank.get(who, "/templates")["items"]}


def wording(item):
    """A wording that obeys every rule and is like no other code's."""
    from mizan.reasons import TEMPLATES

    own = "በተቸነኘአከወዘዠየደጀገጠጨጰጸፀፈፐ"[[*TEMPLATES, *(p for p in PERIODS if p not in TEMPLATES)].index(item["code"])]
    parts = [f"{'ሀለሐመሠረሰሸ'[i]} {{{n}}}" for i, n in enumerate(names(item["english"]))]
    return f"ሙከራ {own} {' '.join(reversed(parts))} ቀን።"


def post(bank, code, amharic, by=APPROVER, on="2024-01-31", who=LEAD):
    return bank.call(who, "POST", f"/templates/{code}", json={"amharic": amharic, "approved_by": by, "approved_on": on})


def approve(bank, code, amharic, **kw):
    r = post(bank, code, amharic, **kw)
    assert r.status_code == 200, f"{code}: {r.status_code} {r.text}"
    return r.json()


def withdraw(bank, code, who=LEAD):
    return bank.call(who, "POST", f"/templates/{code}/withdraw")


def approve_all(bank):
    """{code: wording}, after approving one for every code."""
    words = {code: wording(item) for code, item in templates(bank).items()}
    for code, text in words.items():
        approve(bank, code, text)
    return words


def loan_pages(bank, who=LEAD):
    found = [bank.get(who, f"/loans/{i['loan_id']}") for i in bank.get(who, "/worklist")["items"]]
    assert found, "no flagged loan, so nothing is tested"
    return found


def reasons(bank, who=LEAD):
    return [r for page in loan_pages(bank, who) for r in page["reasons"]]


def period_code(item_of, period):
    """Which of the three period templates an English period was made from."""
    made = {c: fills(item_of[c]["english"], period) for c in PERIODS}
    hits = [c for c, f in made.items() if f and all(re.fullmatch(DATE, v) for v in f.values())]
    assert len(hits) == 1, f"{period!r} is made from one period template, not {hits}"
    return hits[0]


def texts(value):
    """Every text in a JSON value."""
    if isinstance(value, dict | list):
        return [t for v in (value.values() if isinstance(value, dict) else value) for t in texts(v)]
    return [value] if isinstance(value, str) else []


def file_text(r, fmt):
    if fmt == "pdf":
        return "".join(pages(r))
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        return "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist())


def without_amharic(value):
    if isinstance(value, dict):
        return {k: without_amharic(v) for k, v in value.items() if "amharic" not in k}
    return [without_amharic(v) for v in value] if isinstance(value, list) else value


def english_view(bank):
    """The list and every flagged loan's page, without the Amharic."""
    return without_amharic([bank.get(LEAD, "/worklist"), loan_pages(bank)])


def wording_events(bank):
    return bank.sql("select actor, action, object, detail from audit_event where action like '%wording%' order by id")


def main_code(bank, item):
    """The code of the main reason of a row of the weekly list."""
    page = bank.get(LEAD, f"/loans/{item['loan_id']}")
    return next(r["code"] for r in page["reasons"] if r["sentence"] == item["main_reason"])


def amharic_book():
    """The review book, with loans that are in trouble in other ways, so that several templates are used."""
    b = s.review_book()
    in_two = lambda no: [(d, d, 500.0) for d in (iso(pd.Timestamp(f"2024-{no:02d}-01") + pd.Timedelta(days=x)) for x in (0, 9))]  # noqa: E731
    for i in range(3):
        where = {"district": f"D0{i + 1}"}
        b.loan(f"OPEN{i}", pay={7: []}, **where)
        b.loan(f"SPLIT{i}", pay={no: in_two(no) for no in range(2, 8)}, **where)
        b.loan(f"STEADY{i}", late=dict.fromkeys(range(1, 8), 20 + i), **where)
        b.loan(f"SPIKE{i}", late={4: 28, 5: 24 + i}, **where)
    return b


@pytest.fixture(scope="module")
def bank_book(tmp_path_factory):
    return amharic_book().write(tmp_path_factory.mktemp("amharic") / "data"), T, 1


def swap_first_reasons(bank, loans):
    """Exchange the first two stored reasons of these loans in the newest run. Doing it twice undoes it."""
    where = "run_id = (select max(run_id) from reason) and loan_id = any(string_to_array(cast(:loans as text), ','))"
    s.rewrite(
        bank,
        f"create temp table swapped on commit drop as select * from reason where {where}",
        f"delete from reason where {where}",
        "update swapped x set position = y.other from (select loan_id, position, sum(position) over (partition by loan_id) "
        "- position as other from (select loan_id, position, row_number() over (partition by loan_id order by position) n "
        "from swapped) p where n <= 2) y where x.loan_id = y.loan_id and x.position = y.position",
        "insert into reason overriding system value select * from swapped",
        loans=",".join(loans),
    )


@pytest.fixture
def two_main_reasons(bank):
    """Half of the loans get their second reason as the main one: the rules give all of this book the same main reason."""
    several = [p["loan"]["loan_id"] for p in loan_pages(bank) if len(p["reasons"]) >= 2]
    assert len(several) >= 2, "the book must have loans with several reasons"
    swap_first_reasons(bank, several[::2])
    yield
    swap_first_reasons(bank, several[::2])


@pytest.fixture(autouse=True)
def clean(bank):
    """Every test starts with no approved wording. Loans are scored once, before any approval."""
    for code, item in templates(bank).items():
        if item["amharic"] is not None:
            assert withdraw(bank, code).status_code == 200


@pytest.fixture(scope="module")
def sentence_code(bank):
    """The code used by most flagged loans."""
    return pd.Series([r["code"] for r in reasons(bank)]).mode()[0]


@pytest.fixture
def target(request, sentence_code):
    return sentence_code if request.param == "sentence" else request.param


both_kinds = pytest.mark.parametrize("target", ["PERIOD", "sentence"], indirect=True)


# --- the list of templates -----------------------------------------------------------------------------------------


def test_every_reason_and_period_is_listed_once(bank):
    """EXP-06: the codes of the reasons and the three periods, with the English in use, and nothing approved."""
    from mizan.reasons import TEMPLATES

    items = bank.get(LEAD, "/templates")["items"]
    assert sorted(i["code"] for i in items) == sorted({*TEMPLATES, *PERIODS})
    for i in items:
        assert set(i) == {"code", "english", "draft", "example", *UNAPPROVED}
        assert set(i["example"]) == {"english", "draft", "amharic"}
        assert {k: i[k] for k in UNAPPROVED} == UNAPPROVED and i["example"]["amharic"] is None
        if i["code"] in TEMPLATES:
            assert i["english"] == TEMPLATES[i["code"]]
        if i["code"] in PERIODS:
            assert sorted(names(i["english"])) == sorted(PERIODS[i["code"]])


def test_drafts_obey_the_rules(bank):
    """EXP-06, EXP-04: every draft is a wording that could be approved: length, script, placeholders, digits, words."""
    items = templates(bank)
    for code, i in items.items():
        draft = i["draft"]
        assert 0 < len(draft) <= 500 and LETTER.search(draft), code
        assert sorted(re.findall(r"\{(\w+)\}", draft)) == sorted(names(i["english"])), code
        around = re.sub(r"\{\w+\}", "", draft)  # a placeholder's name may hold a digit: {last3}
        assert not re.search(r"[{}]", around) and not DIGIT.search(around), code
        assert not [w for w in REFUSED.values() if w in draft], code
    assert len({i["draft"] for i in items.values()}) == len(items)


def test_examples_are_filled_with_the_same_numbers(bank):
    """EXP-06, EXP-02: an example is the template with its numbers filled in, the same in both languages."""
    for i in templates(bank).values():
        example = i["example"]
        assert not re.search(r"[{}]", example["english"] + example["draft"])
        assert values(example["english"])
        assert_same_numbers(example["draft"], i["draft"], example["english"], i["english"])


# --- before approval -----------------------------------------------------------------------------------------------


def test_nothing_amharic_with_a_loan_before_approval(bank):
    """EXP-06: the keys are there and null, for every role that sees loans."""
    for who in ("officer", LEAD, "auditor"):
        assert all(i["main_reason_amharic"] is None for i in bank.get(who, "/worklist")["items"])
        found = reasons(bank, who)
        assert found and all((r["amharic"], r["period_amharic"]) == (None, None) for r in found)


def officer_answers(bank):
    """All the texts an officer can get to that could hold a reason."""
    loans = ["NEW0", "GOOD0", *(i["loan_id"] for i in bank.get("officer", "/worklist")["items"])]
    calls = [("GET", "/auth/me", {}), ("GET", "/worklist", {}), ("GET", "/worklist", {"params": {"reasons": "am"}}),
             ("GET", "/templates", {}), *(("GET", f"/loans/{x}", {}) for x in loans),
             ("POST", "/templates/PERIOD/withdraw", {}),
             ("POST", "/templates/PERIOD", {"json": {"amharic": "{start}", "approved_by": "x", "approved_on": "2024-01-31"}})]  # fmt: skip
    return [t for method, path, kw in calls for t in texts(bank.call("officer", method, path, **kw).json())]


def test_a_draft_never_reaches_an_officer(bank, sentence_code):
    """EXP-06: not on a page, in a refusal or in a file; with one wording approved, only that wording is Amharic."""
    assert not [t for t in officer_answers(bank) if SCRIPT.search(t)]
    for fmt in TYPES:
        assert not SCRIPT.search(file_text(export(bank, "officer", "/worklist", fmt, reasons="am"), fmt))
    text = wording(templates(bank)[sentence_code])
    approve(bank, sentence_code, text)
    amharic = [t for t in officer_answers(bank) if SCRIPT.search(t)]
    assert amharic and all(fills(text, t) for t in amharic), amharic


def test_unapproved_export_is_in_english(bank):
    """EXP-06, RPT-03: reasons=am without an approved wording gives the English list."""
    rows = table(workbook(export(bank, LEAD, "/worklist", "xlsx", reasons="am"))["List"], LIST_COLUMNS)
    assert [r["Main reason"].value for r in rows] == [i["main_reason"] for i in bank.get(LEAD, "/worklist")["items"]]


# --- approval and withdrawal ---------------------------------------------------------------------------------------


def test_every_draft_can_be_approved_as_it_stands(bank):
    """EXP-06: the answer is the item, with who approved it, when, and who entered that."""
    before = templates(bank)
    for code, i in before.items():
        made = approve(bank, code, i["draft"])
        want = {**i, "amharic": i["draft"], "approved_by": APPROVER, "approved_on": "2024-01-31", "set_by": LEAD}
        assert made == {**want, "example": {**i["example"], "amharic": i["example"]["draft"]}}
        assert templates(bank)[code] == made
    for r in reasons(bank):
        assert fills(before[r["code"]]["draft"], r["amharic"]), r
        assert fills(before[period_code(before, r["period"])]["draft"], r["period_amharic"]), r


@both_kinds
def test_a_corrected_wording_is_the_one_shown(bank, target):
    """EXP-06: the draft stays as it is beside the corrected wording; the example is of the corrected one."""
    before = templates(bank)[target]
    text = wording(before)
    approve(bank, target, text)
    after = templates(bank)[target]
    assert (after["amharic"], after["draft"], after["english"]) == (text, before["draft"], before["english"])
    assert_same_numbers(after["example"]["amharic"], text, after["example"]["english"], after["english"])


def test_the_newest_entry_counts_and_earlier_ones_are_kept(bank, sentence_code):
    """EXP-06: newest by entry, whatever day the approver signed; the replaced wording is still in the database."""
    first = "ቀዳሚው " + wording(templates(bank)[sentence_code])
    second = "ተከታዩ " + wording(templates(bank)[sentence_code])
    approve(bank, sentence_code, first, on="2024-03-01")
    approve(bank, sentence_code, second, by="Another approver", on="2024-02-01")
    now = templates(bank)[sentence_code]
    assert (now["amharic"], now["approved_by"], now["approved_on"]) == (second, "Another approver", "2024-02-01")
    shown = [r["amharic"] for r in reasons(bank) if r["code"] == sentence_code]
    assert shown and all(fills(second, a) for a in shown)
    tables = [t for (t,) in bank.sql("select table_name::text from information_schema.tables where table_schema = 'public' "
                                     "and table_type = 'BASE TABLE' and table_name <> 'audit_event'")]  # fmt: skip
    for text in (first, second):
        assert any(bank.sql(f'select 1 from "{t}" x where position(cast(:v as text) in to_jsonb(x)::text) > 0 limit 1', v=text)
                   for t in tables), f"{text!r} was not kept"  # fmt: skip


@both_kinds
def test_withdrawal(bank, target):
    """EXP-06: as before any approval, at once; an earlier wording does not come back; it can be approved again."""
    before = templates(bank)[target]
    text = wording(before)
    approve(bank, target, "ቀዳሚው " + text)
    approve(bank, target, text)
    r = withdraw(bank, target)
    assert (r.status_code, r.json()) == (200, before)
    assert templates(bank)[target] == before
    assert all((x["amharic"], x["period_amharic"]) == (None, None) for x in reasons(bank))
    assert all(i["main_reason_amharic"] is None for i in bank.get(LEAD, "/worklist")["items"])
    assert withdraw(bank, target).status_code == 409, "nothing is left to withdraw"
    assert approve(bank, target, text)["amharic"] == text


def test_withdrawing_what_was_not_approved_is_409(bank):
    """EXP-06, contract: also while another code has an approved wording."""
    approve(bank, "PERIOD", wording(templates(bank)["PERIOD"]))
    before = wording_events(bank)
    assert withdraw(bank, "AS_OF").status_code == 409
    assert wording_events(bank) == before
    assert templates(bank)["PERIOD"]["amharic"]


def test_unknown_code_is_404(bank):
    """EXP-06, contract: to approve or to withdraw."""
    before = wording_events(bank)
    assert post(bank, "NO_SUCH_CODE", "ሙከራ {start}").status_code == 404
    assert withdraw(bank, "NO_SUCH_CODE").status_code == 404
    assert wording_events(bank) == before


def test_approval_lapses_when_the_english_changes(bank, sentence_code, monkeypatch):
    """EXP-06: a wording holds only for the English it was approved with, also when the placeholders are the same."""
    from mizan.reasons import TEMPLATES

    approve_all(bank)
    changed = TEMPLATES[sentence_code].rstrip(".") + ", as recorded."
    monkeypatch.setitem(TEMPLATES, sentence_code, changed)
    now = templates(bank)
    assert now[sentence_code]["english"] == changed
    assert now[sentence_code]["amharic"] is None and now[sentence_code]["example"]["amharic"] is None
    assert all(i["amharic"] for code, i in now.items() if code != sentence_code)
    shown = [r["amharic"] for r in reasons(bank) if r["code"] == sentence_code]
    assert shown and set(shown) == {None}
    text = wording(now[sentence_code])
    assert approve(bank, sentence_code, text)["amharic"] == text


def test_another_server_process_sees_the_change_at_once(bank, sentence_code):
    """EXP-06: approval and withdrawal apply at once, not only in the process that took them."""
    from fastapi.testclient import TestClient
    from mizan.api import create_app

    with TestClient(create_app(bank.db_url), base_url="https://testserver") as client:
        other = s.Bank(client, bank.db_url, bank.data, bank.as_of, bank.weeks)
        shown = lambda: {r["amharic"] is not None for r in reasons(other) if r["code"] == sentence_code}  # noqa: E731
        assert shown() == {False}
        approve(bank, sentence_code, wording(templates(bank)[sentence_code]))
        assert shown() == {True}
        assert withdraw(bank, sentence_code).status_code == 200
        assert shown() == {False}


# --- rules for a wording -------------------------------------------------------------------------------------------

# name: (a good wording, the name of one of its placeholders) -> one that breaks a single rule
BROKEN = {
    "empty": lambda g, p: "",
    "blank": lambda g, p: "   ",
    "501 characters": lambda g, p: g + "ሀ" * (501 - len(g)),
    "placeholder repeated": lambda g, p: f"{g} {{{p}}}",
    "placeholder missing": lambda g, p: g.replace(f"{{{p}}}", ""),
    "all placeholders missing": lambda g, p: re.sub(r"\{\w+\}", "", g),
    "unknown placeholder added": lambda g, p: g + " {other}",
    "unknown placeholder instead": lambda g, p: g.replace(f"{{{p}}}", "{other}"),
    "placeholder in capitals": lambda g, p: g.replace(f"{{{p}}}", f"{{{p.upper()}}}"),
    "placeholder without a name": lambda g, p: g + " {}",
    "placeholder with a format": lambda g, p: g.replace(f"{{{p}}}", f"{{{p}:>99}}"),
    "placeholder with a conversion": lambda g, p: g.replace(f"{{{p}}}", f"{{{p}!r}}"),
    "placeholder with an attribute": lambda g, p: g.replace(f"{{{p}}}", f"{{{p}.__class__}}"),
    "doubled braces": lambda g, p: g.replace(f"{{{p}}}", f"{{{{{p}}}}}"),
    "extra pair of doubled braces": lambda g, p: g + " {{}}",
    "stray opening brace": lambda g, p: g + " {",
    "stray closing brace": lambda g, p: "} " + g,
    "Western digit": lambda g, p: g + " 3",
    "Ethiopic digit one": lambda g, p: g + " ፩",
    "Ethiopic digit nine": lambda g, p: g + " ፱",
    "Ethiopic number ten": lambda g, p: g + " ፲",
    "Ethiopic number ten thousand": lambda g, p: g + "፼",
    "no Ethiopic letter": lambda g, p: "Paid on " + " and ".join(re.findall(r"\{\w+\}", g)) + ".",
    "only Ethiopic punctuation": lambda g, p: "፤ ".join(re.findall(r"\{\w+\}", g)) + "።",
    **{f"refused word, {k}": lambda g, p, w=w: f"{g} {w} ነው።" for k, w in REFUSED.items()},
    **{f"refused word first, {k}": lambda g, p, w=w: f"{w} {g}" for k, w in REFUSED.items()},
}


@both_kinds
@pytest.mark.parametrize("rule", BROKEN)
def test_a_wording_that_breaks_a_rule_is_refused(bank, target, rule):
    """EXP-06, EXP-04: 422, and the approved wording stays as it was. The same text without the fault is accepted."""
    item = templates(bank)[target]
    good = wording(item)
    approved = approve(bank, target, good)
    before = wording_events(bank)
    bad = BROKEN[rule](good, names(item["english"])[0])
    assert bad != good
    r = post(bank, target, bad)
    assert r.status_code == 422, f"{bad!r}: {r.status_code} {r.text}"
    assert templates(bank)[target] == approved
    assert wording_events(bank) == before


@both_kinds
def test_500_characters_are_accepted(bank, target):
    """EXP-06: characters are counted, not bytes: an Ethiopic letter is three bytes."""
    good = wording(templates(bank)[target])
    text = good + "ሀ" * (500 - len(good))
    assert len(text) == 500 and len(text.encode()) > 1000
    assert approve(bank, target, text)["amharic"] == text


def test_placeholders_may_change_places(bank):
    """EXP-06: Amharic has its own word order; each name keeps its own value."""
    approve(bank, "PERIOD", "እስከ {end} ከ {start}")
    item = templates(bank)["PERIOD"]
    assert_same_numbers(item["example"]["amharic"], item["amharic"], item["example"]["english"], item["english"])


def test_dates_of_approval(bank):
    """EXP-06, contract: today is accepted; tomorrow on an Ethiopian clock is in the future and refused."""
    text = wording(templates(bank)["PERIOD"])
    tomorrow = iso(ethiopian("now").date() + pd.Timedelta(days=1))
    for on in (tomorrow, "2999-01-01", "2024-02-30", "yesterday", "", None):
        assert post(bank, "PERIOD", text, on=on).status_code == 422, on
        assert templates(bank)["PERIOD"]["amharic"] is None
    today = iso(utc("now").date())
    assert approve(bank, "PERIOD", text, on=today)["approved_on"] == today


@pytest.mark.parametrize("change", [
    {"approved_by": ""}, {"approved_by": "  "}, {"approved_by": "ሀ" * 201}, {"approved_by": None}, {"amharic": None}, {"amharic": ["ሀ"]},
    "amharic", "approved_by", "approved_on"], ids=lambda c: str(c)[:30])  # fmt: skip
def test_incomplete_approval_is_refused(bank, change):
    """EXP-06, contract: without a wording, an approver of 1 to 200 characters or a date there is no approval."""
    body = {"amharic": wording(templates(bank)["PERIOD"]), "approved_by": APPROVER, "approved_on": "2024-01-31"}
    body = {k: v for k, v in body.items() if k != change} if isinstance(change, str) else {**body, **change}
    assert bank.call(LEAD, "POST", "/templates/PERIOD", json=body).status_code == 422
    assert templates(bank)["PERIOD"]["amharic"] is None


@pytest.mark.parametrize("name", ["ሀ", "ሀ" * 200], ids=["1", "200"])
def test_length_of_the_approvers_name(bank, name):
    """EXP-06, contract: 1 and 200 characters are accepted, counted as characters and kept whole."""
    approve(bank, "PERIOD", wording(templates(bank)["PERIOD"]), by=name)
    assert templates(bank)["PERIOD"]["approved_by"] == name


# --- on a loan -----------------------------------------------------------------------------------------------------


def test_numbers_equal_the_english_on_every_flagged_loan(bank):
    """EXP-06, EXP-02: sentence, period and main reason, on loans that were scored before the approval."""
    words, items = approve_all(bank), templates(bank)
    listed = {i["loan_id"]: i for i in bank.get(LEAD, "/worklist")["items"]}
    used = set()
    for page in loan_pages(bank):
        for r in page["reasons"]:
            assert_same_numbers(r["amharic"], words[r["code"]], r["sentence"], items[r["code"]]["english"])
            period = period_code(items, r["period"])
            assert_same_numbers(r["period_amharic"], words[period], r["period"], items[period]["english"])
            used.add(r["code"])
        row = listed[page["loan"]["loan_id"]]
        assert row["main_reason_amharic"] in [r["amharic"] for r in page["reasons"] if r["sentence"] == row["main_reason"]]
    assert len(used) >= 2, "the book must use several templates"


def test_every_role_that_sees_the_loan_sees_the_approved_wording(bank):
    """EXP-06: the officer and the auditor read the same Amharic as the risk lead."""
    approve_all(bank)
    lead = {p["loan"]["loan_id"]: p["reasons"] for p in loan_pages(bank)}
    for who in ("officer", "auditor"):
        for page in loan_pages(bank, who):
            assert page["reasons"] == lead[page["loan"]["loan_id"]]
        assert all(i["main_reason_amharic"] for i in bank.get(who, "/worklist")["items"])


def test_english_and_stored_scores_do_not_change(bank):
    """EXP-06: approving and withdrawing leave the English and everything stored with a score as they were."""
    stored = lambda: [bank.sql(f"select to_jsonb(x)::text from {t} x order by 1") for t in ("reason", "loan_score", "scoring_run")]  # noqa: E731
    view, rows = english_view(bank), stored()
    assert all(rows)
    words = approve_all(bank)
    assert (english_view(bank), stored()) == (view, rows)
    for code in words:
        assert withdraw(bank, code).status_code == 200
    assert (english_view(bank), stored()) == (view, rows)


def test_one_approved_sentence_affects_only_that_one(bank, sentence_code):
    """EXP-06: other reasons, and all periods, stay without Amharic."""
    before = templates(bank)
    text = wording(before[sentence_code])
    approve(bank, sentence_code, text)
    assert {c: i for c, i in templates(bank).items() if c != sentence_code} == {c: i for c, i in before.items() if c != sentence_code}
    found = reasons(bank)
    assert {r["code"] for r in found} > {sentence_code}, "the book must use several templates"
    for r in found:
        assert (r["amharic"] is not None) == (r["code"] == sentence_code)
        assert r["period_amharic"] is None
    for i in bank.get(LEAD, "/worklist")["items"]:
        assert (i["main_reason_amharic"] is not None) == (main_code(bank, i) == sentence_code)


@pytest.mark.parametrize("code", PERIODS)
def test_one_approved_period_affects_only_that_one(bank, code):
    """EXP-06: the period can be in Amharic while the sentence is not, and the other periods are not."""
    items = templates(bank)
    approve(bank, code, wording(items[code]))
    for r in reasons(bank):
        assert r["amharic"] is None
        assert (r["period_amharic"] is not None) == (period_code(items, r["period"]) == code)
    assert all(i["main_reason_amharic"] is None for i in bank.get(LEAD, "/worklist")["items"])


# --- export --------------------------------------------------------------------------------------------------------


def listed_in(bank, fmt, who=LEAD, **params):
    """(items of the page, the text of each one's row in the file, as compared)."""
    items = bank.get(who, "/worklist", **{k: v for k, v in params.items() if k != "reasons"})["items"]
    r = export(bank, who, "/worklist", fmt, **params)
    if fmt == "xlsx":
        rows = table(workbook(r)["List"], LIST_COLUMNS)
        assert [x["Loan"].value for x in rows] == [i["loan_id"] for i in items]
        return items, [flat(str(x["Main reason"].value)) for x in rows]
    text = flat("".join(pages(r)))
    starts = [text.index(flat(i["loan_id"])) for i in items]
    assert starts == sorted(starts)
    return items, [text[a:b] for a, b in zip(starts, [*starts[1:], len(text)], strict=True)]


@pytest.mark.parametrize("fmt", TYPES)
@pytest.mark.parametrize("who, filters", [(LEAD, {}), ("officer", {"district": "D01"})], ids=["all", "officer, filtered"])
def test_export_in_amharic(bank, fmt, who, filters):
    """EXP-06, RPT-03: with every wording approved, each main reason is in Amharic and not in English."""
    approve_all(bank)
    items, rows = listed_in(bank, fmt, who, reasons="am", **filters)
    assert items
    for item, row in zip(items, rows, strict=True):
        assert flat(item["main_reason_amharic"]) in row
        assert flat(item["main_reason"]) not in row


@pytest.mark.parametrize("fmt", TYPES)
def test_export_in_two_languages(bank, two_main_reasons, fmt):
    """EXP-06, RPT-03: Amharic where a wording is approved, English elsewhere."""
    items = bank.get(LEAD, "/worklist")["items"]
    codes = {main_code(bank, i) for i in items}
    assert len(codes) >= 2, "the book must have several main reasons"
    code = sorted(codes)[0]
    approve(bank, code, wording(templates(bank)[code]))
    items, rows = listed_in(bank, fmt, reasons="am")
    assert {i["main_reason_amharic"] is None for i in items} == {True, False}
    for item, row in zip(items, rows, strict=True):
        shown, other = item["main_reason_amharic"] or item["main_reason"], item["main_reason"] if item["main_reason_amharic"] else None
        assert flat(shown) in row
        assert other is None or flat(other) not in row


@pytest.mark.parametrize("fmt", TYPES)
@pytest.mark.parametrize("params", [{}, {"reasons": "en"}], ids=["default", "en"])
def test_export_is_in_english_by_default(bank, fmt, params):
    """EXP-06, RPT-03: approved wordings do not change a file that was not asked for in Amharic."""
    approve_all(bank)
    items, rows = listed_in(bank, fmt, **params)
    assert all(flat(i["main_reason"]) in row and not SCRIPT.search(row) for i, row in zip(items, rows, strict=True))


def test_only_the_main_reason_changes_in_the_file(bank):
    """EXP-06, RPT-03: the other columns and sheets are the same in both files."""
    approve_all(bank)
    en, am = (workbook(export(bank, LEAD, "/worklist", "xlsx", reasons=x)) for x in ("en", "am"))
    assert en.sheetnames == am.sheetnames
    for sheet in ("List", "Hidden", "Too little history"):
        a, b = ([[c.value for c in row] for row in book[sheet].iter_rows()] for book in (en, am))
        if sheet == "List":
            column = a[0].index("Main reason")
            assert a[0] == b[0] and all(x.pop(column) != y.pop(column) for x, y in zip(a[1:], b[1:], strict=True))
            a, b = a[1:], b[1:]
        assert a == b


def test_a_wording_is_never_a_formula(bank):
    """EXP-06, RPT-03: a wording that starts like a formula is text in the file."""
    for code, item in templates(bank).items():
        approve(bank, code, "=" + wording(item))
    rows = table(workbook(export(bank, LEAD, "/worklist", "xlsx", reasons="am"))["List"], LIST_COLUMNS)
    assert rows and all((r["Main reason"].data_type, r["Main reason"].value[0]) == ("s", "=") for r in rows)


@pytest.mark.parametrize("fmt", TYPES)
def test_export_in_another_language_is_refused(bank, fmt):
    """EXP-06, contract: only en and am; a refusal leaves no event."""
    before = exports(bank)
    for value in ("fr", "", "amharic"):
        assert bank.call(LEAD, "GET", "/worklist/export", params={"format": fmt, "reasons": value}).status_code == 422, value
    assert exports(bank) == before


@pytest.mark.parametrize("fmt", TYPES)
def test_audit_detail_of_an_export(bank, fmt):
    """EXP-06, SEC-05: the detail has `reasons` when it is am, and only then."""
    before = len(exports(bank))
    for params in ({"reasons": "am"}, {"reasons": "en"}, {}):
        export(bank, LEAD, "/worklist", fmt, **params)
    details = [e.detail for e in exports(bank)[before:]]
    assert [d.get("reasons", "none") for d in details] == ["am", "none", "none"]


# --- roles and audit log -------------------------------------------------------------------------------------------


def test_who_may_read_and_who_may_approve(bank):
    """EXP-06, SEC-02: risk lead and auditor read; only the risk lead approves or withdraws; a refusal changes nothing."""
    text = wording(templates(bank)["PERIOD"])
    approve(bank, "PERIOD", text)
    before, log = templates(bank), wording_events(bank)
    assert templates(bank, "auditor") == before
    for who in ("officer", "admin"):
        assert bank.call(who, "GET", "/templates").status_code == 403
    for who in ("officer", "admin", "auditor"):
        assert post(bank, "PERIOD", "ሌላ " + text, who=who).status_code == 403
        assert withdraw(bank, "PERIOD", who=who).status_code == 403
    assert templates(bank) == before
    assert wording_events(bank) == log


def test_approval_and_withdrawal_are_audited(bank):
    """EXP-06, SEC-05: one event each, with who did it and for which code; the auditor can read them."""
    before = len(wording_events(bank))
    approve(bank, "AS_OF", wording(templates(bank)["AS_OF"]))
    assert withdraw(bank, "AS_OF").status_code == 200
    new = wording_events(bank)[before:]
    assert [(e.actor, e.action) for e in new] == [(LEAD, "approve_wording"), (LEAD, "withdraw_wording")]
    assert all("AS_OF" in f"{e.object} {json.dumps(e.detail)}" for e in new)
    seen = [(e["actor"], e["action"]) for e in bank.get("auditor", "/audit", limit=20)["items"]]
    assert {(LEAD, "approve_wording"), (LEAD, "withdraw_wording")} <= set(seen)
    assert bank.get("auditor", "/audit/check")["ok"]


# --- a later run (last, because it adds one) -----------------------------------------------------------------------


def test_loans_scored_after_the_approval(bank, tmp_path):
    """EXP-06: a new batch, with one more healthy loan, makes a new run; its loans have the approved wording too."""
    from mizan.jobs import run_pending

    approve_all(bank)
    before = {p["loan"]["loan_id"]: (p["run_id"], p["reasons"]) for p in loan_pages(bank)}
    data = amharic_book().loan("GOOD9").write(tmp_path / "data")
    r = bank.call("admin", "POST", "/imports", files=s.upload(data), data={"as_of": T})
    assert r.status_code == 201, r.text
    assert run_pending(bank.db_url) == 1
    batch = next(i for i in bank.get("admin", "/imports")["items"] if i["id"] == r.json()["id"])
    assert (batch["scoring"]["status"], batch["scoring"]["error"]) == ("done", None)
    after = {p["loan"]["loan_id"]: (p["run_id"], p["reasons"]) for p in loan_pages(bank)}
    assert {k: v[1] for k, v in after.items()} == {k: v[1] for k, v in before.items()}
    assert all(r["amharic"] and r["period_amharic"] for _, found in after.values() for r in found)
    assert not {v[0] for v in after.values()} & {v[0] for v in before.values()}, "this has to be a new run"
