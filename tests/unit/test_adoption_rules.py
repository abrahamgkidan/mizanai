"""Which decision counts for which flag (RPT-04), without a database."""

import datetime as dt
from types import SimpleNamespace as Row

import pytest

from mizan import adoption

START = dt.datetime(2026, 3, 2, 9, tzinfo=dt.UTC)


class Book:
    """Stands in for a connection: gives back fixed rows."""

    def __init__(self, *rows):
        self.rows = [
            Row(id=i, loan_id="L1", decision=d, created_at=START + after, corrects_id=corrects)
            for i, (d, after, corrects) in enumerate(rows, 1)
        ]

    def execute(self, _):
        return self.rows


def judged(*rows):
    flag = adoption.Flag("L1", "D1", START, START - dt.timedelta(days=3))
    adoption._judge([flag], adoption._decisions(Book(*rows)))
    return flag.reviewed, flag.acted


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        ([], (False, False)),
        ([("keep_watching", dt.timedelta(days=7), None)], (True, False)),
        ([("keep_watching", dt.timedelta(days=7, seconds=1), None)], (False, False)),
        ([("contact_borrower", dt.timedelta(days=14), None)], (False, True)),
        ([("contact_borrower", dt.timedelta(days=-4), None)], (False, False)),
        # Shown between two lists, for example after the limit was raised.
        ([("contact_borrower", dt.timedelta(days=-3), None)], (True, True)),
        # A late correction speaks for the entry it corrects, and so does a correction of a correction.
        ([("keep_watching", dt.timedelta(days=1), None), ("contact_borrower", dt.timedelta(days=40), 1)], (True, True)),
        (
            [
                ("contact_borrower", dt.timedelta(days=1), None),
                ("prepare_restructuring", dt.timedelta(days=2), 1),
                ("not_a_concern", dt.timedelta(days=3), 2),
            ],
            (True, False),
        ),
    ],
)
def test_decisions_that_count(rows, expected):
    assert judged(*rows) == expected


def test_months_run_back_over_the_new_year():
    assert adoption._months(dt.date(2025, 11, 30), dt.date(2026, 2, 1)) == ["2026-02", "2026-01", "2025-12", "2025-11"]
