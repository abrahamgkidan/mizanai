"""E-ING-01 and the small-scale side of E-DATA-01: import, defects, quarantine, mapping."""

from __future__ import annotations

import csv
import hashlib
import json

import pytest

from .support import T, TinyBook, ok, score, upload

CODES = {"MISSING_PAID_AT", "NEGATIVE_AMOUNT", "ORPHAN_LOAN", "RECORDED_BEFORE_PAID", "DUPLICATE_PAYMENT"}


def hundred_rows() -> TinyBook:
    """4 loans + 48 schedule + 48 payment rows = exactly 100."""
    b = TinyBook()
    for i in range(4):
        b.loan(f"H{i}", first="2023-01-01")
    assert sum(map(len, b.t.values())) == 100
    return b


def validate(run_cli, data, out, *extra):
    ok(run_cli("validate", "--data", data, "--report", out, *extra))
    return json.loads(out.read_text())


def codes_at(report):
    return {(r["table"], r["line"]): set(r["codes"]) for r in report["rows"]}


@pytest.fixture
def broken(tmp_path):
    """One known defect of every kind, placed on known lines (header is line 1)."""
    b = hundred_rows()
    p, n = b.t["payments"], len(b.t["payments"])
    p[0][2] = ""  # line 2
    p[1][4] = -1000.0  # line 3
    p[2][0] = "NOBODY"  # line 4
    p[3][3] = "2023-03-01"  # line 5, paid 2023-04-01
    p[4][2], p[4][4] = "", -5.0  # line 6, two codes on one row
    p += [list(p[10]), list(p[10])]  # two extra copies on the last two lines
    b.t["events"].append(["NOBODY", "restructured", "2023-05-01"])
    where = {("payments", 2): {"MISSING_PAID_AT"}, ("payments", 3): {"NEGATIVE_AMOUNT"}, ("payments", 4): {"ORPHAN_LOAN"},
             ("payments", 5): {"RECORDED_BEFORE_PAID"}, ("payments", 6): {"MISSING_PAID_AT", "NEGATIVE_AMOUNT"},
             ("payments", n + 2): {"DUPLICATE_PAYMENT"}, ("payments", n + 3): {"DUPLICATE_PAYMENT"},
             ("events", 2): {"ORPHAN_LOAN"}}
    return b, where


def test_defects_counted_and_quarantined_by_line(run_cli, tmp_path, broken):
    """ING-02, ING-03, E-DATA-01: exact counts per code; every defective row listed with its CSV line and codes."""
    b, where = broken
    r = validate(run_cli, b.write(tmp_path / "d"), tmp_path / "v.json")
    assert r["defects"] == {"MISSING_PAID_AT": 2, "NEGATIVE_AMOUNT": 2, "ORPHAN_LOAN": 2, "RECORDED_BEFORE_PAID": 1,
                            "DUPLICATE_PAYMENT": 2}
    got = codes_at(r)
    assert {k: v & CODES for k, v in got.items()} == where
    assert len(r["rows"]) == len(where)
    assert r["rows_total"] == 103
    assert r["rows_defective"] == 8, "a row with two codes counts once"
    assert r["defect_rate"] == pytest.approx(8 / 103, abs=1e-4)
    assert r["accepted"] is False


def test_other_defects(run_cli, tmp_path):
    """ING-02, ING-03: unreadable values, unknown instalments and repeated loan keys are reported, not repaired."""
    b = hundred_rows()
    b.t["payments"][0][2] = "not-a-date"
    b.t["payments"][1][4] = "lots"
    b.t["payments"][2][1] = 99
    b.t["loans"].append([*b.t["loans"][0][:3], "D09", *b.t["loans"][0][4:]])
    r = validate(run_cli, b.write(tmp_path / "d"), tmp_path / "v.json")
    got = codes_at(r)
    assert "INVALID_VALUE" in got[("payments", 2)] and "INVALID_VALUE" in got[("payments", 3)]
    assert "UNKNOWN_INSTALMENT" in got[("payments", 4)]
    assert "DUPLICATE_KEY" in got[("loans", 6)]
    assert r["other_defects"]["INVALID_VALUE"] == 2 and r["other_defects"]["UNKNOWN_INSTALMENT"] == 1
    assert r["other_defects"]["DUPLICATE_KEY"] >= 1


def test_counts_match_planted_manifest(run_cli, tmp_path):
    """ING-02, E-DATA-01: the generator's planted defects are all found."""
    import generate_synthetic as g

    tables = g.generate(11, 60)
    want = g.make_dirty(tables, 11)
    g.write(tables, str(tmp_path / "d"))
    assert validate(run_cli, tmp_path / "d", tmp_path / "v.json")["defects"] == want


@pytest.mark.parametrize("bad, extra, accepted", [
    (0, [], True), (2, [], True), (3, [], False), (3, ["--max-defect-rate", "0.03"], True), (2, ["--max-defect-rate", "0.01"], False)])
def test_defect_limit_boundary(run_cli, tmp_path, bad, extra, accepted):
    """ING-04: reject strictly above 2% (2 rows in 100 pass, 3 do not); the limit is configurable."""
    b = hundred_rows()
    for row in b.t["payments"][:bad]:
        row[4] = -row[4]
    r = validate(run_cli, b.write(tmp_path / "d"), tmp_path / "v.json", *extra)
    assert (r["rows_total"], r["rows_defective"], r["accepted"]) == (100, bad, accepted)


def test_quarantined_rows_are_left_out_not_repaired(run_cli, tmp_path, rules_model):
    """ING-03: scoring data with a few defects equals scoring with those rows removed, and source files are untouched."""
    dirty, clean = hundred_rows(), hundred_rows()
    dirty.t["payments"][2][4] = -1000.0
    dirty.t["payments"].append(list(dirty.t["payments"][20]))
    del clean.t["payments"][2]
    d = dirty.write(tmp_path / "dirty")
    before = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in d.iterdir()}
    a = score(run_cli, d, rules_model, tmp_path / "a.csv", "2023-06-15")
    b = score(run_cli, clean.write(tmp_path / "clean"), rules_model, tmp_path / "b.csv", "2023-06-15")
    assert a.equals(b)
    assert "H0" not in set(a.loan_id), "its March instalment now counts as unpaid for over 30 days"
    assert before == {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in d.iterdir()}


def test_rejected_batch_is_not_scored(run_cli, tmp_path, rules_model, broken):
    """ING-04: a batch above the limit gives exit code 2 and no scores."""
    d = broken[0].write(tmp_path / "d")
    done = run_cli("score", "--data", d, "--as-of", T, "--model", rules_model, "--out", tmp_path / "o.csv")
    assert done.returncode == 2 and done.stderr.strip()
    assert not (tmp_path / "o.csv").exists()


def test_missing_table_is_bad_input(run_cli, tmp_path):
    """ING-01: all five tables are needed."""
    d = hundred_rows().write(tmp_path / "d")
    (d / "schedule.csv").unlink()
    assert run_cli("validate", "--data", d, "--report", tmp_path / "v.json").returncode == 2


def test_mapping_needs_configuration_only(run_cli, tmp_path, rules_model):
    """ING-05, E-ING-01: other file names, column names and codes give the same scores through YAML alone."""
    b = TinyBook().loan("M1").loan("M2", late={6: 9}).loan("M3")
    b.t["events"].append(["M3", "restructured", "2024-02-01"])
    plain = b.write(tmp_path / "plain")
    theirs = b.write(tmp_path / "theirs")
    loans = (theirs / "loans.csv").read_text().replace("loan_id,", "ACC_NO,", 1).replace("sector", "SEC_CD", 1)
    (theirs / "facilities.csv").write_text(loans.replace(",sme,", ",01,"))
    (theirs / "loans.csv").unlink()
    pay = (theirs / "payments.csv").read_text().splitlines()
    pay = [pay[0].replace("recorded_at", "POSTED") + ",BRANCH", *(x + ",HQ" for x in pay[1:])]
    (theirs / "payments.csv").write_text("\n".join(pay) + "\n")
    (theirs / "events.csv").write_text((theirs / "events.csv").read_text().replace("restructured", "RS"))
    m = tmp_path / "map.yaml"
    m.write_text(
        'files: {loans: facilities.csv}\n'
        'columns: {loans: {loan_id: ACC_NO, sector: SEC_CD}, payments: {recorded_at: POSTED}}\n'
        'codes: {loans: {sector: {"01": sme}}, events: {event_type: {RS: restructured}}}\n')
    assert run_cli("validate", "--data", theirs, "--report", tmp_path / "x.json").returncode == 2, "no mapping given"
    assert validate(run_cli, theirs, tmp_path / "v.json", "--mapping", m)["rows_defective"] == 0
    want = score(run_cli, plain, rules_model, tmp_path / "a.csv")
    got = score(run_cli, theirs, rules_model, tmp_path / "b.csv", T, "--mapping", m)
    assert set(want.loan_id) == {"M1", "M2"}
    assert got.equals(want)


# --- the database side ---------------------------------------------------------------------------------------------

TABLES = ("import_batch", "loan", "instalment", "payment", "loan_event", "watchlist_entry")


def snapshot(bank):
    return bank.get("admin", "/imports")["items"], {t: bank.sql(f"select count(*) from {t}")[0][0] for t in TABLES}


def current(items):
    ids = [i["id"] for i in items if i["is_current"]]
    assert len(ids) == 1
    return ids[0]


def test_same_file_twice_changes_nothing(bank, run_cli):
    """ING-04, E-ING-01: re-importing by command or by upload adds no batch and no rows."""
    before = snapshot(bank)
    ok(run_cli("import", "--data", bank.data, env={"MIZAN_DATABASE_URL": bank.db_url}))
    r = bank.call("admin", "POST", "/imports", files=upload(bank.data), data={"as_of": T})
    assert r.status_code == 200, r.text
    assert r.json()["id"] == current(before[0])
    assert snapshot(bank) == before


def test_rejected_batch_leaves_last_good_batch_in_use(bank, run_cli, tmp_path, broken):
    """ING-03, ING-04, E-ING-01: exit 2 or 422, the defect report lists the rows, the good batch stays current."""
    good, where = current(bank.get("admin", "/imports")["items"]), broken[1]
    worklist = bank.get("risk_lead", "/worklist")
    d, listed = broken[0].write(tmp_path / "bad"), tmp_path / "defects.csv"
    done = run_cli("import", "--data", d, "--defects", listed, env={"MIZAN_DATABASE_URL": bank.db_url})
    assert done.returncode == 2, done.stderr
    with open(listed, newline="") as f:
        assert {(r["table"], int(r["line"])) for r in csv.DictReader(f)} == set(where)

    broken[0].t["watchlist"].append(["H0", "2023-05-01"])  # different content, so a new batch
    r = bank.call("admin", "POST", "/imports", files=upload(broken[0].write(tmp_path / "bad2")), data={"as_of": T})
    assert r.status_code == 422, r.text
    item = r.json()
    assert item["is_current"] is False and item["rows_defective"] == len(where)
    items = bank.get("admin", "/imports")["items"]
    assert current(items) == good
    assert item["status"] != next(i["status"] for i in items if i["id"] == good)
    assert bank.get("risk_lead", "/worklist") == worklist

    text = bank.call("admin", "GET", f"/imports/{item['id']}/defects.csv").text
    rows = {(r["table"], int(r["line"])): r["codes"] for r in csv.DictReader(text.splitlines())}
    assert set(rows) == set(where)
    assert all(code in rows[k] for k, codes in where.items() for code in codes)


def test_new_batch_becomes_current_and_is_scored(bank, tmp_path):
    """ING-01: an accepted upload answers 201, becomes current and queues scoring at `as_of`."""
    from mizan.jobs import run_pending

    from .support import review_book

    d = review_book().loan("EXTRA").write(tmp_path / "next")
    r = bank.call("admin", "POST", "/imports", files=upload(d), data={"as_of": "2024-07-30"})
    assert r.status_code == 201, r.text
    assert current(bank.get("admin", "/imports")["items"]) == r.json()["id"]
    assert run_pending(bank.db_url) >= 1
    job = next(i for i in bank.get("admin", "/imports")["items"] if i["is_current"])["scoring"]
    assert job["as_of"] == "2024-07-30" and job["status"] and not job["error"]
    assert bank.get("risk_lead", "/worklist")["as_of"] == "2024-07-30"
    assert bank.get("risk_lead", "/loans/EXTRA")["loan"]["loan_id"] == "EXTRA"
    assert run_pending(bank.db_url) == 0, "a finished job does not run again"
