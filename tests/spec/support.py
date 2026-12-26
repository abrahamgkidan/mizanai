"""Helpers for the spec tests: tiny hand-built loan books and a signed-in view of the web API.

Written from SPEC.md and docs/contract.md only. The product (`mizan`) is imported lazily, inside functions.
"""

from __future__ import annotations

import csv
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import sqlalchemy as sa

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "evals"))  # the yardstick: common.Book, run_evals.score, generate_synthetic

COLUMNS = {
    "loans": "loan_id borrower_id sector district product disbursed_at principal currency "
    "frequency_months instalment_count".split(),
    "schedule": "loan_id instalment_no due_date amount_due".split(),
    "payments": "loan_id instalment_no paid_at recorded_at amount".split(),
    "events": "loan_id event_type event_date".split(),
    "watchlist": "loan_id entered_at".split(),
}
T = "2024-07-29"  # scoring date of the hand-built books; instalments fall due on the 1st unless stated
PASSWORDS = {r: f"Correct-horse-{r}-9" for r in ("officer", "risk_lead", "auditor", "admin")}
OFFICER_DISTRICTS = ["D01", "D02"]
POST = {"X-Mizan-Request": "1"}


def iso(d) -> str:
    return str(pd.Timestamp(d).date())


class TinyBook:
    """Rows as plain lists, so a test can place or break any single CSV line."""

    def __init__(self):
        self.t: dict[str, list[list]] = {k: [] for k in COLUMNS}

    def loan(self, lid, first="2024-01-01", count=12, late=None, pay=None, through=T, sector="sme",
             district="D01", product="term", disbursed=None):
        """Monthly instalments of 1,000, each paid in full on its due date plus `late[no]` days and recorded the
        same day, if that is not after `through`. `pay[no]` replaces that with explicit (paid, recorded, amount)."""
        late, pay, first = late or {}, pay or {}, pd.Timestamp(first)
        disbursed = disbursed or first - pd.DateOffset(months=1)
        self.t["loans"].append([lid, "B" + lid, sector, district, product, iso(disbursed), 11000.0, "ETB", 1, count])
        for no in range(1, count + 1):
            due = first + pd.DateOffset(months=no - 1)
            self.t["schedule"].append([lid, no, iso(due), 1000.0])
            paid = iso(due + pd.Timedelta(days=late.get(no, 0)))
            rows = pay[no] if no in pay else [(paid, paid, 1000.0)] if paid <= through else []
            self.t["payments"] += [[lid, no, p, r, a] for p, r, a in rows]
        return self

    def write(self, out: Path) -> Path:
        out.mkdir(parents=True, exist_ok=True)
        for name, cols in COLUMNS.items():
            with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
                csv.writer(f, lineterminator="\n").writerows([cols, *self.t[name]])
        return out


def review_book() -> TinyBook:
    """12 loans in clear decline over three districts, 8 healthy, 3 too new to score."""
    b, sectors = TinyBook(), ["sme", "mining", "agriculture"]
    for i in range(12):
        l5, l6 = 13 + i, 16 + i
        pay = {7: [("2024-07-01", "2024-07-01", 400.0)]} if i % 2 else {7: []}
        if i >= 6:
            pay[6] = [("2024-06-01", "2024-06-01", 400.0), (iso(pd.Timestamp("2024-06-01") + pd.Timedelta(days=l6)),) * 2 + (600.0,)]
        b.loan(f"BAD{i:02d}", late={5: l5, 6: l6}, pay=pay, district=f"D0{i % 3 + 1}", sector=sectors[i // 4],
               product="term" if i % 4 < 2 else "project")
    for i in range(8):
        b.loan(f"GOOD{i}", district=f"D0{i % 3 + 1}", sector=sectors[i % 3])
    for i in range(3):
        b.loan(f"NEW{i}", first="2024-06-01", district=f"D0{i + 1}")
    b.loan("OLDEVENT")
    b.t["events"].append(["OLDEVENT", "restructured", "2024-03-01"])
    return b


def ok(done):
    assert done.returncode == 0, done.stderr
    return done


def read_scores(path) -> pd.DataFrame:
    return pd.read_csv(path, dtype={"loan_id": str, "as_of": str, "evidence": str}, keep_default_na=False)


def score(run_cli, data, model, out, as_of=T, *extra) -> pd.DataFrame:
    ok(run_cli("score", "--data", data, "--as-of", as_of, "--model", model, "--out", out, *extra))
    return read_scores(out)


def visible(data, loan_id, as_of) -> dict[int, dict]:
    """Per instalment, from the raw CSVs: what had been recorded by `as_of` (SPEC section 5 and RSK-03)."""
    s, p = (pd.read_csv(Path(data) / f"{n}.csv", dtype={"loan_id": str}) for n in ("schedule", "payments"))
    p = p[(p.loan_id == loan_id) & (p.recorded_at <= as_of)].sort_values("paid_at", kind="stable")
    out = {}
    for r in s[s.loan_id == loan_id].itertuples():
        q = p[p.instalment_no == r.instalment_no]
        full = q[q.amount.cumsum() >= r.amount_due - 1.0]
        when = full.paid_at.iloc[0] if len(full) else None
        late = (pd.Timestamp(when or as_of) - pd.Timestamp(r.due_date)).days
        out[int(r.instalment_no)] = {
            "due_date": r.due_date, "amount_due": r.amount_due, "amount_paid": round(q.amount.sum(), 2),
            "paid_in_full_at": when, "days_late": max(0, late),
            "state": "paid" if when else "part_paid" if len(q) else "unpaid" if r.due_date <= as_of else "upcoming",
        }
    return out


def make_report(run_cli, data, model, out: Path, start, end, data_end) -> Path:
    """Back-test `model` and write its report. Returns the path of report.json."""
    csv_file = out / "p.csv"
    ok(run_cli("backtest", "--data", data, "--from", start, "--to", end, "--model", model, "--out", csv_file))
    ok(run_cli("report", "--data", data, "--backtest", csv_file, "--from", start, "--to", end, "--data-end", data_end, "--out", out / "r"))
    return out / "r" / "report.json"


def model_hash(model) -> str:
    """What a report calls the model it is about."""
    return json.loads((Path(model) / "model.json").read_text())["sha256"]


def register(run_cli, env, model, report=None, approve_as=None, password=None):
    """`mizan model register`; with `approve_as`, approved by that user, whose password goes to stdin."""
    extra = ["--report", report] if report else []
    if approve_as:
        extra += ["--approve-as", approve_as, "--password-stdin"]
        password = password or PASSWORDS[approve_as]
    return run_cli("model", "register", "--model", model, *extra, env=env, input=password and password + "\n")


def create_users(run_cli, env, roles=("officer", "risk_lead", "auditor", "admin")):
    """One user per role, named after it."""

    def create(role):
        extra = ["--district", *OFFICER_DISTRICTS] if role == "officer" else []
        ok(run_cli("user", "create", "--username", role, "--role", role, *extra, "--password-stdin", env=env, input=PASSWORDS[role] + "\n"))

    with ThreadPoolExecutor(4) as pool:
        list(pool.map(create, roles))


class Bank:
    """The web API as each role sees it. One TestClient; the session cookie is passed explicitly per call."""

    def __init__(self, client, db_url, data, as_of, weeks):
        self.client, self.db_url, self.data, self.as_of, self.weeks = client, db_url, data, as_of, weeks
        self._tokens: dict[str, str] = {}

    def login(self, username, password, headers=POST):
        r = self.client.post("/api/auth/login", json={"username": username, "password": password}, headers=headers)
        self.client.cookies.clear()
        return r

    def token(self, username, password=None) -> str:
        r = self.login(username, password or PASSWORDS[username])
        assert r.status_code == 200, r.text
        return re.search(r"mizan_session=([^;]+)", r.headers["set-cookie"]).group(1)

    def call(self, who, method, path, headers=None, token=None, **kw):
        """`who` is a user name with a known password, or None for nobody."""
        h = dict(POST if method == "POST" else {}) if headers is None else dict(headers)
        if token is None and who:
            token = self._tokens.get(who) or self._tokens.setdefault(who, self.token(who))
        if token:
            h["Cookie"] = f"mizan_session={token}"
        r = self.client.request(method, "/api" + path, headers=h, **kw)
        self.client.cookies.clear()
        return r

    def get(self, who, path, **params):
        r = self.call(who, "GET", path, params=params)
        assert r.status_code == 200, f"GET {path} as {who}: {r.status_code} {r.text}"
        return r.json()

    def add_user(self, name, role, districts=()):
        PASSWORDS[name] = f"Correct-horse-{name}-9"
        body = {"username": name, "password": PASSWORDS[name], "role": role, "districts": list(districts)}
        r = self.call("admin", "POST", "/users", json=body)
        assert r.status_code == 201, r.text

    def sql(self, statement, **params):
        engine = sa.create_engine(self.db_url)
        try:
            with engine.begin() as c:
                r = c.execute(sa.text(statement), params)
                return r.fetchall() if r.returns_rows else None
        finally:
            engine.dispose()

    def let_time_pass(self, interval: str):
        """Move every stored timestamp back, which is the same as the clock moving on."""
        engine = sa.create_engine(self.db_url)
        cols: dict[str, list[str]] = {}
        with engine.begin() as c:
            q = ("select c.table_name, c.column_name from information_schema.columns c join information_schema.tables t "
                 "using (table_schema, table_name) where t.table_type = 'BASE TABLE' and table_schema = 'public' "
                 "and c.data_type like 'timestamp%'")
            for table, col in c.execute(sa.text(q)):
                cols.setdefault(table, []).append(f"\"{col}\" = \"{col}\" - interval '{interval}'")
        for table, sets in cols.items():
            try:
                with engine.begin() as c:
                    c.execute(sa.text(f'UPDATE "{table}" SET {", ".join(sets)}'))
            except sa.exc.DBAPIError:
                pass  # append-only tables refuse, rightly; they hold no session or lockout state
        engine.dispose()
        self._tokens.clear()  # cached sessions aged too


def upload(data) -> dict:
    return {n: (f"{n}.csv", (Path(data) / f"{n}.csv").read_bytes(), "text/csv") for n in COLUMNS}


# --- List history (RPT-04) --------------------------------------------------------------------------------------
# Time has to pass between lists. Every list is made by the product, for the date T, and is then moved into the past:
# its run gets an earlier date and the list an earlier time. The next one is again for the newest date.
# `list_made (id, run_id, made_at, baseline)` and `listed (list_id, loan_id, district)` hold the history.


def utc(when) -> pd.Timestamp:
    """A time, taken as UTC when it names no zone."""
    return pd.to_datetime(when, utc=True)


def ethiopian(when) -> pd.Timestamp:
    """The same moment on an Ethiopian clock (UTC+3, no summer time)."""
    return utc(when).tz_convert("Etc/GMT-3")


def month_of(when) -> str:
    return ethiopian(when).strftime("%Y-%m")


def rewrite(bank, *statements, **params):
    """Change history: some tables refuse updates and deletes, which a superuser can switch off for one transaction."""
    engine = sa.create_engine(bank.db_url)
    try:
        with engine.begin() as c:
            c.execute(sa.text("set local session_replication_role = replica"))
            for statement in statements:
                used = {k: v for k, v in params.items() if re.search(rf":{k}\b", statement)}
                c.execute(sa.text(statement), used)
    finally:
        engine.dispose()


def forget_lists(bank):
    """Back to the state before the first scoring run. Loans, models, users, capacity and targets stay."""
    tables = ("listed", "list_made", "review_decision", "monitoring", "reason", "loan_score", "scoring_run", "job")
    rewrite(bank, *(f"delete from {t}" for t in tables))


def queue_and_score(bank, as_of=T):
    """Score a date from the current batch the way the worker does."""
    from mizan.jobs import run_pending

    bank.sql(
        "insert into job (kind, payload) select 'score', jsonb_build_object('actor', 'admin', 'batch_id', id, "
        "'as_of', cast(:t as text)) from import_batch where is_current", t=as_of)
    assert run_pending(bank.db_url) == 1
    assert bank.sql("select status, error from job order by id desc limit 1")[0] == ("done", None)


def make_list(bank, as_of=None, made_at=None) -> int:
    """Make a list for T, then move it to the date `as_of` (before T) and the time `made_at`. Returns its id."""
    before = {r[0] for r in bank.sql("select id from list_made")}
    queue_and_score(bank)
    new = [r[0] for r in bank.sql("select id from list_made") if r[0] not in before]
    assert len(new) == 1, "scoring the newest date makes one list"
    move_list(bank, new[0], as_of, made_at)
    return new[0]


def move_list(bank, list_id, as_of=None, made_at=None):
    if as_of:
        assert iso(as_of) < T, "a later list has to be the newest one"
        rewrite(bank, "update scoring_run set as_of = cast(:d as date) where id = (select run_id from list_made where id = :i)",
                d=iso(as_of), i=list_id)
    if made_at is not None:
        rewrite(bank, "update list_made set made_at = cast(:m as timestamptz) where id = :i", m=utc(made_at).isoformat(), i=list_id)


def decide_at(bank, loan, decision, at=None, corrects=None, who="risk_lead") -> int:
    """Record a decision through the API and move it to the time `at`. Returns its id."""
    body = {"decision": decision, "note": "synthetic", **({"corrects_id": corrects} if corrects else {})}
    r = bank.call(who, "POST", f"/loans/{quote(loan, safe='')}/decisions", json=body)
    assert r.status_code == 201, r.text
    if at is not None:
        rewrite(bank, "update review_decision set created_at = cast(:a as timestamptz) where id = :i",
                a=utc(at).isoformat(), i=r.json()["id"])
    return r.json()["id"]
