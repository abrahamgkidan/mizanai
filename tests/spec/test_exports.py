"""E-RPT-02, RPT-03: the weekly list and the monthly report as XLSX and PDF hold the figures of the page.

The figures of the page are the JSON of GET /worklist and GET /reports/monthly, read just before the file.
"""

from __future__ import annotations

import io
import json
import re
import unicodedata
import zipfile

import openpyxl
import pandas as pd
import pypdf
import pytest

from . import support as s
from .support import T, decide_at, ethiopian, iso, make_list, month_of, move_list, ok, utc

LEAD, OFFICER = "risk_lead", "zzexporter"  # the officer has D01 and D02; the name is on no page by chance
ETHIOPIC, ADDIS = "ግብርና እና ንግድ", "አዲስ አበባ"
SECTORS = ["=1+1", ETHIOPIC, "mining", "-sector", "@home", "a<b> & c"]
PRODUCTS = ["term", "+plus"]
CAPACITY = 30
TYPES = {"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "pdf": "application/pdf"}

LIST_COLUMNS = {  # XLSX column: key in the JSON of GET /worklist
    "Rank": "rank", "Loan": "loan_id", "Product": "product", "Main reason": "main_reason",
    "Records left out": "records_set_aside", "Sector": "sector", "District": "district", "Outstanding": "outstanding",
    "Currency": "currency", "Weeks flagged": "weeks_flagged", "Decision": "decision_status",
}  # fmt: skip
HIDDEN_COLUMNS = {k: k.lower().replace("loan", "loan_id").replace(" ", "_")
                  for k in ("Loan", "Sector", "District", "Outstanding", "Currency", "Hidden until")}
NEW_COLUMNS = {k: v for k, v in HIDDEN_COLUMNS.items() if k != "Hidden until"}


def loan_name(i):
    """Loan IDs too come from the lender: some start like a formula, one is in Ethiopic script, one is 26 characters."""
    return {8: "LOAN-2024-ADDIS-0000000008", 3: "=BAD03", 4: "+BAD04", 5: "-BAD05", 6: "@BAD06", 7: "ብድር07"}.get(i, f"BAD{i:02d}")


LOANS = [loan_name(i) for i in range(40)] + [f"NEW{i}" for i in range(6)]


@pytest.fixture(scope="module")
def bank_book(tmp_path_factory):
    """40 loans in decline and 6 too new to score, with text that a spreadsheet could take for a formula."""
    b = s.TinyBook()
    where = lambda i: {"district": ("D01", "D02", ADDIS)[i % 3], "sector": SECTORS[i // 3 % 6], "product": PRODUCTS[i % 2]}  # noqa: E731
    for i in range(40):
        late = 13 + i % 12
        pay = {7: [("2024-07-01", "2024-07-01", 400.0)]} if i % 2 else {7: []}
        b.loan(loan_name(i), late={5: late, 6: late + 3}, pay=pay, **where(i))
    for i in range(6):
        b.loan(f"NEW{i}", first="2024-06-01", **where(i))
    for n, row in enumerate(b.t["loans"]):
        row[1] = f"KLANT{n:03d}"  # a borrower ID that cannot be read out of a loan ID
    for table in ("schedule", "payments"):  # different amounts for each loan, still owed to the cent
        for row in b.t[table]:
            row[-1] *= 1 + LOANS.index(row[0]) / 100
    for row in b.t["schedule"]:
        row[-1] += 0.25 * (row[1] == 12)
    b.t["payments"].append(list(b.t["payments"][0]))  # one duplicate: a record left out for BAD00
    return b.write(tmp_path_factory.mktemp("exports") / "data"), T, 1


@pytest.fixture(scope="module")
def bank(db_url, run_cli, rules_model, rules_report, bank_book):
    """As in conftest.py, but it keeps what an export answered before the first list, in `bank.early`."""
    from fastapi.testclient import TestClient
    from mizan.api import create_app

    env = {"MIZAN_DATABASE_URL": db_url}
    s.create_users(run_cli, env)
    ok(run_cli("import", "--data", bank_book[0], env=env))
    ok(s.register(run_cli, env, rules_model, rules_report, "risk_lead"))
    with TestClient(create_app(db_url), base_url="https://testserver") as client:
        bank = s.Bank(client, db_url, *bank_book)
        bank.early = {(path, f): bank.call(LEAD, "GET", path, params={"format": f}).status_code
                      for path in ("/worklist/export", "/reports/monthly/export") for f in TYPES}
        bank.early_events = len(exports(bank))
        bank.add_user(OFFICER, "officer", ["D01", "D02"])
        assert bank.call(LEAD, "POST", "/capacity", json={"capacity": CAPACITY}).status_code == 200
        ok(run_cli("weekly", "--as-of", T, env=env))
        items = bank.get(LEAD, "/worklist")["items"]
        assert len(items) == CAPACITY
        for i, decision in ((0, "not_a_concern"), (1, "not_a_concern"), (2, "contact_borrower"), (3, "keep_watching")):
            decide_at(bank, items[i]["loan_id"], decision)
        decide_at(bank, next(i["loan_id"] for i in items[4:] if i["district"] == "D01"), "not_a_concern", who=OFFICER)
        yield bank


@pytest.fixture(scope="module")
def history(bank):
    """Two lists in March 2024 with some decisions, and today's list for T, whose flags all still wait."""
    move_list(bank, bank.sql("select id from list_made")[0][0], "2024-03-04", "2024-03-05T06:10Z")
    make_list(bank, "2024-03-11", "2024-03-12T05:00Z")
    make_list(bank)
    listed = [i["loan_id"] for i in bank.get(LEAD, "/worklist")["items"]]
    for n, loan in enumerate(listed[4:15]):
        decide_at(bank, loan, "contact_borrower" if n < 4 else "keep_watching", utc("2024-03-12T06:00Z"))  # within 7 days of both
    march = bank.get(LEAD, "/reports/monthly", month="2024-03")
    assert march["flags"] >= CAPACITY and march["reviewed"]["done"] >= 11 and march["acted"]["done"] >= 4
    assert len(march["lists"]) == 2 and len(march["districts"]) == 3
    return bank


def exports(bank):
    return bank.sql("select actor, object, detail from audit_event where action = 'export' order by id")


def export(bank, who, path, fmt, **params):
    r = bank.call(who, "GET", path + "/export", params={"format": fmt, **params})
    assert r.status_code == 200, f"{r.status_code} {r.text[:300]}"
    assert r.headers["content-type"].split(";")[0] == TYPES[fmt]
    return r


def workbook(r):
    return openpyxl.load_workbook(io.BytesIO(r.content))


def table(ws, columns):
    """The rows under the header, as {column: cell}, without empty rows at the end."""
    header, *rows = ws.iter_rows()
    assert [c.value for c in header if c.value is not None] == list(columns)
    while rows and all(c.value is None for c in rows[-1]):
        rows.pop()
    return [dict(zip(columns, row, strict=False)) for row in rows]


def flat(text):
    """Text as compared with a PDF: without spaces, line breaks, thousands separators or case."""
    return re.sub(r"[\s,\u00ad\u200b]", "", unicodedata.normalize("NFC", text)).casefold()


def pages(r):
    return [p.extract_text() for p in pypdf.PdfReader(io.BytesIO(r.content)).pages]


def same_word(cell, value):
    return flat(str(cell.value)).replace("_", "") == flat(value).replace("_", "")


def assert_number(cell, value):
    assert cell.data_type == "n" and not isinstance(cell.value, bool), f"{cell.coordinate} is not a number: {cell.value!r}"
    assert cell.value == pytest.approx(value, abs=1e-9)


def assert_text(cell, value):
    assert (cell.data_type, cell.value) == ("s", value), f"{cell.coordinate} is not that text"


def assert_day(cell, moment):
    """A moment may be shown in either clock and in any words, but it has to be that day."""
    shown = pd.Timestamp(cell.value) if cell.is_date else pd.to_datetime(str(cell.value))
    assert iso(shown.date()) in {iso(utc(moment).date()), iso(ethiopian(moment).date())}


VIEWS = [
    {}, {"district": "D01"}, {"sector": ETHIOPIC}, {"sector": "=1+1"}, {"product": "+plus", "district": "D02"},
    {"decision_status": "none"}, {"decision_status": "contact_borrower"}, {"district": "nothing-like-this"},
]  # fmt: skip
view = pytest.mark.parametrize("filters", VIEWS, ids=lambda f: "+".join(f"{k}={v}" for k, v in f.items()) or "all")
who = pytest.mark.parametrize("user", [LEAD, "auditor", OFFICER])


# --- Weekly list ------------------------------------------------------------------------------------------------


def test_the_book_is_worth_exporting(bank):
    """The list has loans left off, hidden, decided on, with a record left out, and in other districts."""
    w, mine = bank.get(LEAD, "/worklist"), bank.get(OFFICER, "/worklist")
    assert (w["total_flagged"], w["left_off"], w["hidden"]["count"], w["insufficient_history"]["count"]) == (40, 7, 3, 6)
    assert 0 < len(mine["items"]) < len(w["items"]) == CAPACITY
    everything = [*w["items"], *w["hidden"]["items"], *w["insufficient_history"]["items"]]
    assert {i["sector"] for i in everything} == set(SECTORS)
    assert {i["loan_id"][0] for i in everything} >= set("=+-@ብ")
    assert len(bank.get(LEAD, "/worklist", decision_status="contact_borrower")["items"]) == 1


@who
@view
def test_list_xlsx_equals_the_page(bank, user, filters):
    """RPT-03, E-RPT-02: every row and figure of the three tables, for each role and filter; numbers are numbers."""
    w = bank.get(user, "/worklist", **filters)
    book = workbook(export(bank, user, "/worklist", "xlsx", **filters))
    assert set(book.sheetnames) == {"List", "Hidden", "Too little history", "About"}
    for sheet, columns, items in (
        ("List", LIST_COLUMNS, w["items"]),
        ("Hidden", HIDDEN_COLUMNS, w["hidden"]["items"]),
        ("Too little history", NEW_COLUMNS, w["insufficient_history"]["items"]),
    ):
        rows = table(book[sheet], columns)
        assert [r["Loan"].value for r in rows] == [i["loan_id"] for i in items]
        for row, item in zip(rows, items, strict=True):
            for column, key in columns.items():
                cell, value = row[column], item[key]
                if column == "Hidden until":
                    assert_day(cell, value)
                elif column == "Decision":  # the page may have its own words for "none"
                    decided = [d for d in ("keep_watching", "contact_borrower", "prepare_restructuring", "not_a_concern") if same_word(cell, d)]
                    assert decided == ([] if value == "none" else [value])
                elif isinstance(value, str):
                    assert_text(cell, value)
                else:
                    assert_number(cell, value)


@who
@view
def test_list_pdf_equals_the_page(bank, user, filters):
    """RPT-03, E-RPT-02: the same loans in the same order with their figures and words, and no loan besides."""
    w = bank.get(user, "/worklist", **filters)
    text = flat("".join(pages(export(bank, user, "/worklist", "pdf", **filters))))
    items = [*w["items"], *w["hidden"]["items"], *w["insufficient_history"]["items"]]
    shown = [i["loan_id"] for i in items]
    assert {loan for loan in LOANS if flat(loan) in text} == set(shown)
    starts = [text.index(flat(loan)) for loan in shown]
    ranked = starts[: len(w["items"])]
    assert ranked == sorted(ranked), "the list is in order of rank"
    ends = sorted([*starts, len(text)])
    for item, start in zip(items, starts, strict=True):
        row = text[start : next(e for e in ends if e > start)]
        words = [item[k] for k in ("sector", "district", "main_reason", "product") if k in item and (k != "product" or "rank" in item)]
        for word in [*words, str(int(item["outstanding"]))]:
            assert flat(word) in row, f"{item['loan_id']}: {word!r} is not in {row!r}"


def test_pdf_holds_at_most_2000_loans(bank):
    """RPT-03, contract: 2,000 loans fit; with one more the PDF is refused with 422 and leaves no event, while the XLSX
    has them all and a filtered PDF still works. The loans are copies of one row, made in the database."""
    tables = {"loan": ("batch_id", "(select id from import_batch where is_current)"),
              "loan_score": ("run_id", "(select max(id) from scoring_run where as_of = cast(:t as date))"),
              "reason": ("run_id", "(select max(id) from scoring_run where as_of = cast(:t as date))")}  # fmt: skip

    def copy(first, last):
        for table, (key, value) in tables.items():
            names = [n for (n,) in bank.sql("select column_name::text from information_schema.columns "
                                            "where table_schema = 'public' and table_name = :n order by ordinal_position", n=table)]
            new = {"loan_id": "'BULK' || lpad(cast(n as text), 4, '0')", "sector": "'bulk'"}
            bank.sql(f"insert into {table} ({', '.join(names)}) select {', '.join(new.get(n, 'x.' + n) for n in names)} "
                     f"from {table} x, generate_series(cast(:a as int), cast(:b as int)) n where x.loan_id = 'BAD10' and x.{key} = {value}",
                     a=first, b=last, **({"t": T} if ":t" in value else {}))  # fmt: skip

    call = lambda fmt, **f: bank.call(LEAD, "GET", "/worklist/export", params={"format": fmt, **f})  # noqa: E731
    assert bank.call(LEAD, "POST", "/capacity", json={"capacity": 10_000}).status_code == 200
    try:
        copy(1, 2000)
        assert len(bank.get(LEAD, "/worklist", sector="bulk")["items"]) == 2000
        assert call("pdf", sector="bulk").status_code == 200
        copy(2001, 2001)
        before = exports(bank)
        assert call("pdf", sector="bulk").status_code == call("pdf").status_code == 422
        assert exports(bank) == before
        rows = table(workbook(export(bank, LEAD, "/worklist", "xlsx", sector="bulk"))["List"], LIST_COLUMNS)
        assert [r["Loan"].value for r in rows] == [i["loan_id"] for i in bank.get(LEAD, "/worklist", sector="bulk")["items"]]
        assert len(rows) == 2001
        assert call("pdf", sector="mining").status_code == 200
    finally:
        s.rewrite(bank, *(f"delete from {t} where loan_id like 'BULK%'" for t in tables))
        assert bank.call(LEAD, "POST", "/capacity", json={"capacity": CAPACITY}).status_code == 200


def test_list_about_sheet(bank):
    """RPT-03: the date of the records, the counts behind the list, the filters, and who exported it and when."""
    filters = {"sector": ETHIOPIC, "district": "D02"}
    w = bank.get(OFFICER, "/worklist", **filters)
    cells = [c for row in workbook(export(bank, OFFICER, "/worklist", "xlsx", **filters))["About"].iter_rows() for c in row if c.value is not None]
    words = " | ".join(str(c.value) for c in cells)
    for value in (w["total_flagged"], w["capacity"], w["left_off"]):
        assert re.search(rf"(?<!\d){value}(?!\d)", words), f"{value} is not in {words}"
    assert all(v in words for v in (*filters.values(), OFFICER))
    days = {iso(d.date()) for c in cells for d in [pd.to_datetime(str(c.value), errors="coerce")] if not pd.isna(d)}
    assert T in days or T in words
    assert days & {iso(utc("now").date()), iso(ethiopian("now").date())} or iso(ethiopian("now").date()) in words


# --- Monthly report ---------------------------------------------------------------------------------------------

REPORT_COLUMNS = ["Measure", "Done", "Of", "Share", "Waiting", "Target", "Status"]
DISTRICT_COLUMNS = ["District", "Flags", "Reviewed", "Reviewed of", "Reviewed share", "Acted on", "Acted on of", "Acted on share"]


def assert_share(cell, value):
    """No share is not a share of 0."""
    if value is None:
        assert cell.value is None or cell.data_type == "s"
    else:
        assert_number(cell, value)


@pytest.mark.parametrize("user", [LEAD, "auditor"])
@pytest.mark.parametrize("month", ["2024-03", "2024-04", None], ids=["March", "a month without lists", "this month"])
def test_report_xlsx_equals_the_page(history, user, month):
    """RPT-03, RPT-04, E-RPT-02: every figure of the monthly report."""
    params = {"month": month} if month else {}
    r = history.get(user, "/reports/monthly", **params)
    book = workbook(export(history, user, "/reports/monthly", "xlsx", **params))
    assert set(book.sheetnames) == {"Report", "Districts", "Lists", "About"}

    rows = table(book["Report"], REPORT_COLUMNS)
    for key, name in (("reviewed", "review"), ("acted", "act")):
        row = next(x for x in rows if name in str(x["Measure"].value).lower())
        for column in ("Done", "Of", "Waiting", "Target"):
            assert_number(row[column], r[key][column.lower()])
        assert_share(row["Share"], r[key]["share"])
        status = str(row["Status"].value).lower()
        assert ("met" in status, "below" in status) == (r[key]["status"] == "met", r[key]["status"] == "below"), status

    rows = table(book["Districts"], DISTRICT_COLUMNS)
    assert [x["District"].value for x in rows] == [d["district"] for d in r["districts"]]
    for row, d in zip(rows, r["districts"], strict=True):
        assert_text(row["District"], d["district"])
        assert_number(row["Flags"], d["flags"])
        for column, key in (("Reviewed", "reviewed"), ("Acted on", "acted")):
            assert_number(row[column], d[key]["done"])
            assert_number(row[column + " of"], d[key]["of"])
            assert_share(row[column + " share"], d[key]["share"])

    rows = table(book["Lists"], ["Records as of", "Made at", "Loans"])
    assert len(rows) == len(r["lists"])
    for row, made in zip(rows, r["lists"], strict=True):
        assert_day(row["Records as of"], made["as_of"])
        assert_day(row["Made at"], made["made_at"])
        assert_number(row["Loans"], made["listed"])
    assert user in " ".join(str(c.value) for x in book["About"].iter_rows() for c in x)


@pytest.mark.parametrize("month", ["2024-03", None], ids=["March", "this month"])
def test_report_pdf_equals_the_page(history, month):
    """RPT-03, RPT-04, E-RPT-02: the totals, and each district with its counts."""
    params = {"month": month} if month else {}
    r = history.get("auditor", "/reports/monthly", **params)
    text = re.sub(r"\s+", " ", unicodedata.normalize("NFC", " ".join(pages(export(history, "auditor", "/reports/monthly", "pdf", **params)))))
    for key in ("reviewed", "acted"):
        assert re.search(rf"(?<!\d){r[key]['done']}\D+{r[key]['of']}(?!\d)", text), key
    for d in r["districts"]:
        name = r"\s*".join(map(re.escape, d["district"].replace(" ", "")))
        assert re.search(rf"{name}\D+{d['flags']}\D+{d['reviewed']['done']}\D+{d['reviewed']['of']}(?!\d)", text), d


# --- Both files -------------------------------------------------------------------------------------------------

PATHS = {"/worklist": "weekly list", "/reports/monthly": "monthly report"}
both = pytest.mark.parametrize("path", PATHS, ids=["list", "report"])
fmts = pytest.mark.parametrize("fmt", TYPES)


@both
@fmts
def test_attachment_name(history, path, fmt):
    """RPT-03, contract: an attachment named after the list's date or the month."""
    params = {"month": "2024-03"} if path != "/worklist" else {}
    name = f"mizan-weekly-list-{T}" if path == "/worklist" else "mizan-monthly-report-2024-03"
    header = export(history, LEAD, path, fmt, **params).headers["content-disposition"]
    assert header.startswith("attachment") and re.search(rf'filename="?{name}\.{fmt}"?(;|$)', header), header


@fmts
def test_report_of_this_month_by_default(history, fmt):
    """RPT-03, contract: without a month, the current one in Ethiopia."""
    header = export(history, LEAD, "/reports/monthly", fmt).headers["content-disposition"]
    assert f"mizan-monthly-report-{month_of('now')}.{fmt}" in header


@pytest.mark.parametrize("user", [LEAD, OFFICER])
@both
def test_no_borrower_id_in_the_xlsx(history, path, user):
    """RPT-03, SEC-06: not in a cell, a comment, a hidden sheet, the properties or any other part of the file."""
    assert history.get(LEAD, "/loans/BAD00")["loan"]["borrower_id"] == "KLANT000"
    if path != "/worklist":
        user = LEAD
    with zipfile.ZipFile(io.BytesIO(export(history, user, path, "xlsx").content)) as z:
        parts = {n: z.read(n) for n in z.namelist()}
    assert "xl/workbook.xml" in parts
    for name, content in parts.items():
        assert b"KLANT" not in content.upper(), name
        assert b"BORROWER_ID" not in content.upper(), name


@both
def test_no_borrower_id_in_the_pdf(history, path):
    """RPT-03, SEC-06: not in the text, the properties or the raw file."""
    r = export(history, LEAD, path, "pdf")
    info = pypdf.PdfReader(io.BytesIO(r.content)).metadata
    assert "klant" not in flat("".join(pages(r)) + str(info))
    assert b"KLANT" not in r.content


@both
def test_text_is_never_a_formula(history, path):
    """RPT-03: no formula anywhere, also for lender's text that starts with = + - or @; that text is unchanged."""
    r = export(history, LEAD, path, "xlsx")
    cells = [c for ws in workbook(r) for row in ws.iter_rows() for c in row]
    assert not [c.coordinate for c in cells if c.data_type in ("f", "e")]
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert not [n for n in z.namelist() if n.startswith("xl/worksheets/sheet") and re.search(rb"<f[ >/]", z.read(n))]
    if path == "/worklist":
        assert {"=1+1", "-sector", "@home", "+plus", "a<b> & c"} <= {c.value for c in cells if c.data_type == "s"}


@both
def test_ethiopic_text_survives(history, path):
    """RPT-03, contract: Ethiopic script is shown as such, in both formats."""
    params = {"month": "2024-03"} if path != "/worklist" else {}
    want = [ADDIS] if params else [ADDIS, ETHIOPIC, "ብድር07"]
    values = {c.value for ws in workbook(export(history, LEAD, path, "xlsx", **params)) for row in ws.iter_rows() for c in row}
    assert set(want) <= values
    r = export(history, LEAD, path, "pdf", **params)
    text = flat("".join(pages(r)))
    assert not [w for w in want if flat(w) not in text]
    assert "\ufffd" not in text and "■" not in text


@both
def test_pdf_pages(history, path):
    """RPT-03, contract: A4, and on every page its number, who exported it and when."""
    r = export(history, "auditor", path, "pdf")
    found = pypdf.PdfReader(io.BytesIO(r.content)).pages
    if path == "/worklist":
        assert len(found) > 1, "36 loans with their reasons do not fit on one page"
    for number, page in enumerate(found, 1):
        assert sorted((float(page.mediabox.width), float(page.mediabox.height))) == pytest.approx([595.3, 841.9], abs=1)
        text = page.extract_text()
        assert "auditor" in text and str(ethiopian("now").year) in text
        assert re.search(rf"(?<!\d){number}(?!\d)", text)


def numbers(detail):
    """All numbers in an audit detail, however deep."""
    if isinstance(detail, dict | list):
        return [n for v in (detail.values() if isinstance(detail, dict) else detail) for n in numbers(v)]
    return [detail] if isinstance(detail, int) and not isinstance(detail, bool) else []


@fmts
@pytest.mark.parametrize("filters", [{}, {"sector": ETHIOPIC, "decision_status": "none"}], ids=["all", "filtered"])
def test_list_export_is_audited(bank, fmt, filters):
    """RPT-03, SEC-05, E-RPT-02: one event with who, the format, the date, the filters used and the number of loans."""
    listed = len(bank.get(OFFICER, "/worklist", **filters)["items"])
    before = exports(bank)
    export(bank, OFFICER, "/worklist", fmt, **filters)
    new = exports(bank)[len(before):]
    assert [e[:2] for e in map(tuple, new)] == [(OFFICER, "weekly list")]
    text = json.dumps(new[0][2], ensure_ascii=False)
    assert all(json.dumps(v, ensure_ascii=False) in text for v in (fmt, T, *filters.values()))
    assert listed in numbers(new[0][2])
    assert "KLANT" not in text
    log = bank.get("auditor", "/audit", limit=20)["items"]
    assert ("export", OFFICER, "weekly list") in {(e["action"], e["actor"], e["object"]) for e in log}


@fmts
def test_report_export_is_audited(history, fmt):
    """RPT-03, SEC-05, E-RPT-02: one event with who, the format and the month."""
    before = exports(history)
    export(history, "auditor", "/reports/monthly", fmt, month="2024-03")
    new = exports(history)[len(before):]
    assert [e[:2] for e in map(tuple, new)] == [("auditor", "monthly report")]
    text = json.dumps(new[0][2])
    assert f'"{fmt}"' in text and '"2024-03"' in text


@pytest.mark.parametrize("fmt", TYPES)
@pytest.mark.parametrize("path", ["/worklist/export", "/reports/monthly/export"])
def test_404_before_the_first_list(bank, path, fmt):
    """RPT-03, contract: nothing to export, and nothing in the audit log. The endpoints do exist: see the other tests."""
    assert f"/api{path}" in bank.client.app.openapi()["paths"]
    assert bank.early[path, fmt] == 404
    assert bank.early_events == 0


def test_refused_exports_leave_no_event(bank):
    """RPT-03, contract: 422 for a format that is not offered or is missing, or a month to come; 403 for other roles."""
    before = exports(bank)
    for path in ("/worklist/export", "/reports/monthly/export"):
        for params in ({"format": "csv"}, {"format": ""}, {}):
            assert bank.call(LEAD, "GET", path, params=params).status_code == 422, params
        assert bank.call("admin", "GET", path, params={"format": "pdf"}).status_code == 403
    for month in ("2999-01", "2024-13"):
        assert bank.call(LEAD, "GET", "/reports/monthly/export", params={"format": "pdf", "month": month}).status_code == 422
    assert bank.call(OFFICER, "GET", "/reports/monthly/export", params={"format": "pdf"}).status_code == 403
    assert exports(bank) == before
