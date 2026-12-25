"""The evals must judge a day only by payments recorded by that day (RSK-03)."""

import sys
from pathlib import Path

import pandas as pd
import pytest

from mizan.asof import METRICS, Portfolio
from mizan.dates import to_day
from mizan.ingest import read_batch

sys.path.insert(0, str(Path(__file__).parents[2] / "evals"))
import generate_synthetic
from common import Book


def write_book(folder: Path, payments: list[tuple[str, str, int]]) -> Book:
    """One loan with 1,000 due on 1 July 2024 and on 1 July 2025."""
    tables = {
        "loans": [
            {
                "loan_id": "L1", "borrower_id": "B1", "sector": "sme", "district": "D1", "product": "term",
                "disbursed_at": "2024-01-01", "principal": 2000, "currency": "ETB", "frequency_months": 12,
                "instalment_count": 2,
            }
        ],
        "schedule": [
            {"loan_id": "L1", "instalment_no": n, "due_date": d, "amount_due": 1000}
            for n, d in [(1, "2024-07-01"), (2, "2025-07-01")]
        ],
    }  # fmt: skip
    for name, rows in tables.items():
        pd.DataFrame(rows).to_csv(folder / f"{name}.csv", index=False)
    rows = [("L1", 1, *p) for p in payments]
    columns = ["loan_id", "instalment_no", "paid_at", "recorded_at", "amount"]
    pd.DataFrame(rows, columns=columns).to_csv(folder / "payments.csv", index=False)
    (folder / "events.csv").write_text("loan_id,event_type,event_date\n")
    (folder / "watchlist.csv").write_text("loan_id,entered_at\n")
    return Book(folder)


def test_part_payment_counts_while_the_other_part_is_unrecorded(tmp_path):
    book = write_book(tmp_path, [("2024-07-01", "2024-07-05", 400), ("2024-07-02", "2024-07-02", 600)])
    assert book.facts(to_day("2024-07-03")).split_count_last6[0] == 1


def test_recorded_payments_settle_an_instalment_despite_an_unrecorded_one(tmp_path):
    late = ("2024-07-02", "2024-08-20", 600)
    book = write_book(tmp_path, [late, ("2024-07-05", "2024-07-05", 600), ("2024-07-09", "2024-07-09", 600)])
    facts = book.facts(to_day("2024-07-29"))
    assert facts.days_past_due[0] == 0
    assert facts.max_days_late_last6[0] == 8


def test_no_payments(tmp_path):
    assert write_book(tmp_path, []).facts(to_day("2024-07-29")).days_past_due[0] == 28


@pytest.mark.parametrize("seed", [1, 2])
def test_evals_and_product_agree(tmp_path, seed):
    generate_synthetic.write(generate_synthetic.generate(seed, 3000), tmp_path)
    book, product = Book(tmp_path), Portfolio(read_batch(tmp_path).tables)
    for day in range(to_day("2024-01-01"), to_day("2025-03-31") + 1, 7):
        ours, theirs = product.facts(day).set_index("loan_id"), book.facts(day).set_index(book.ids)
        for column in [*METRICS, "eligible"]:
            assert (abs(ours[column].astype(float) - theirs.loc[ours.index, column]) < 1e-6).all(), (day, column)
