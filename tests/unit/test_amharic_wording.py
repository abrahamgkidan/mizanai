"""Amharic wording (EXP-06), without a database."""

from types import SimpleNamespace as Row

import pytest

from mizan import amharic
from mizan.ingest import BadInput

LATE = amharic.DRAFTS["LATE"]


class Approved:
    """Stands in for a connection: every draft is approved."""

    def __init__(self):
        self.rows = [Row(code=c, english=e, amharic=amharic.DRAFTS[c]) for c, e in amharic.ENGLISH.items()]

    def execute(self, _):
        return self.rows


@pytest.mark.parametrize("code", amharic.TEMPLATES)
def test_numbers_are_read_back_from_the_stored_sentence(code):
    slots = amharic._SLOT.findall(amharic.ENGLISH[code])
    values = {s: str(n) for n, s in enumerate(slots, 1)}  # 1 is written "1 day"
    units = {s: v if s == "splits" else "1 day" if v == "1" else f"{v} days" for s, v in values.items()}
    said = amharic.Wording(Approved()).reason(code, amharic.ENGLISH[code].format(**units))
    assert said == amharic.DRAFTS[code].format(**values)


def test_a_sentence_of_another_version_stays_in_english():
    w = amharic.Wording(Approved())
    assert w.reason("LATE", "The last three instalments came 18 days late.") is None
    assert w.period("some other period") is None


def test_changed_english_ends_an_approval(monkeypatch):
    before = Approved()
    monkeypatch.setitem(amharic.TEMPLATES, "LATE", "Instalments were paid {last3} late.")
    assert set(amharic.ENGLISH) - set(amharic.Wording(before).rows) == {"LATE"}


@pytest.mark.parametrize(
    "wording",
    [
        LATE.replace("{last3}", "18"),
        LATE + " {last3}",
        LATE + " {prev3}",
        LATE + " {",
        LATE.replace("{last3}", "{last3!r}"),
        LATE + " ፫",
        "{last3} days late",
        LATE + "\u202e",
        LATE + " ሆን  ብሎ",
        LATE + " ሆን፡ብሎ",
        LATE.replace("{last3}", "-{last3}"),
        LATE.replace("{last3}", "0.{last3}"),
        LATE.replace("{last3}", "\u2212 {last3}"),
    ],
)
def test_refused_wordings(wording):
    with pytest.raises(BadInput):
        amharic.check("LATE", wording)


def test_placeholders_may_not_touch_but_dates_may_follow_a_dash():
    with pytest.raises(BadInput):
        amharic.check("LATE_RISING", "ቀን {last3}{prev3}")
    amharic.check("LATE", "በአማካይ, {last3} ቀን")
    amharic.check("PERIOD", "ከ{start}-{end} (እ.ኤ.አ.)")
