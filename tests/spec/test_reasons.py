"""E-EXP-02: fixed templates, honest numbers and careful language."""

from __future__ import annotations

import re
import string

import pytest

from .support import score

METRICS = {"avg_days_late_last3", "avg_days_late_prev3", "lateness_change", "max_days_late_last6", "split_count_last6",
           "days_past_due"}
MONTH = r"Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"  # a filled-in date is not a metric value
EXAMPLE = "The last three instalments were paid 18 days late on average, up from 3."


class Sample(float):
    """Formats under a numeric or a text format spec."""

    def __format__(self, spec):
        for value in (float(self), int(self), str(int(self))):
            try:
                return format(value, spec)
            except ValueError:
                continue
        raise ValueError(f"cannot format with {spec!r}")


def pattern(template):
    parts = [re.escape(lit) + (f"(?P<f{i}>.+?)" if field is not None else "")
             for i, (lit, field, _, _) in enumerate(string.Formatter().parse(template))]
    return re.compile("".join(parts))


@pytest.fixture(scope="module")
def flagged(bank):
    """Loan pages of every flagged loan."""
    pages = [bank.get("risk_lead", f"/loans/{i['loan_id']}") for i in bank.get("risk_lead", "/worklist")["items"]]
    assert pages, "loans in steep decline must be flagged, or these tests check nothing"
    return pages


def test_templates_render_and_pass_the_language_check():
    """EXP-03, EXP-04, E-EXP-02: every template renders to a clean English sentence with no banned phrase."""
    from mizan.reasons import TEMPLATES, check_sentence

    assert TEMPLATES
    for code, template in TEMPLATES.items():
        fields = {f for _, f, _, _ in string.Formatter().parse(template) if f is not None}
        assert fields and all(f.isidentifier() for f in fields), f"{code} must quote at least one named value"
        text = template.format(**{f: Sample(18) for f in fields})
        assert re.fullmatch(r"[A-Z0-9][ -~]+\.", text) and not re.search(r"[{}]|\bnan\b|None", text), (code, text)
        check_sentence(text)


def test_banned_phrases():
    """EXP-04, E-EXP-02: every banned phrase is rejected in any letter case; the spec's own example passes."""
    from mizan.reasons import BANNED_PHRASES, check_sentence

    assert BANNED_PHRASES and all(p == p.lower() and p.strip() for p in BANNED_PHRASES)
    for p in BANNED_PHRASES:
        for form in (p, p.upper(), p.capitalize()):
            with pytest.raises(ValueError):
                check_sentence(f"The loan record shows {form} here.")
    check_sentence(EXAMPLE)


@pytest.mark.parametrize("text", [
    "Instalments were late because sales fell.", "The late payments were caused by drought.",
    "The borrower is dishonest.", "The late payments suggest fraud.",
    "This loan will default.", "The borrower is certain to miss the next instalment."])
def test_causal_accusatory_and_certain_claims_are_rejected(text):
    """EXP-04: never claim a cause, accuse the borrower or state that default is certain."""
    from mizan.reasons import check_sentence

    with pytest.raises(ValueError):
        check_sentence(text)


def test_every_flag_has_one_to_three_reasons(flagged):
    """EXP-01, EXP-03: one to three distinct reasons, each from a template, with metric, value and period."""
    from mizan.reasons import TEMPLATES, check_sentence

    for page in flagged:
        reasons = page["reasons"]
        assert 1 <= len(reasons) <= 3
        assert len({r["code"] for r in reasons}) == len(reasons)
        for r in reasons:
            assert pattern(TEMPLATES[r["code"]]).fullmatch(r["sentence"]), r
            assert r["period"] and r["evidence"]
            assert {e["metric"] for e in r["evidence"]} <= METRICS
            check_sentence(r["sentence"])


def test_quoted_values_equal_recalculated_values(bank, flagged):
    """EXP-02: evidence equals the metric recalculated from the loan's records."""
    from common import Book
    from run_evals import o

    book = Book(bank.data)
    facts = book.facts(o(bank.as_of))
    facts.index = book.ids
    for page in flagged:
        for r in page["reasons"]:
            for e in r["evidence"]:
                assert e["value"] == pytest.approx(facts.at[page["loan"]["loan_id"], e["metric"]], abs=0.006), (page["loan"], e)


def test_numbers_in_sentences_are_the_evidence(flagged):
    """EXP-02, EXP-03: each number filled into a template is one of that reason's evidence values, rounded."""
    from mizan.reasons import TEMPLATES

    seen = 0
    for page in flagged:
        for r in page["reasons"]:
            filled = pattern(TEMPLATES[r["code"]]).fullmatch(r["sentence"]).groupdict().values()
            for shown in (n for x in filled if not re.search(MONTH, x) for n in re.findall(r"^-?\d+(?:\.\d+)?(?= |$)", x)):
                places = len(shown.partition(".")[2])
                gap = min(abs(abs(float(shown)) - abs(e["value"])) for e in r["evidence"])
                assert gap <= 0.5 * 10**-places + 0.006, (r["sentence"], r["evidence"])
                seen += 1
    assert seen, "no number found in any sentence"


def test_commands_and_screens_quote_the_same_values(bank, run_cli, rules_model, tmp_path, flagged):
    """EXP-02: the evidence in the `score` file agrees with the loan page."""
    import json

    d = score(run_cli, bank.data, rules_model, tmp_path / "s.csv").set_index("loan_id")
    assert set(d.index[d.flagged == 1]) == {p["loan"]["loan_id"] for p in flagged}
    for page in flagged:
        csv = {e["metric"]: e["value"] for e in json.loads(d.evidence[page["loan"]["loan_id"]])}
        api = {e["metric"]: e["value"] for r in page["reasons"] for e in r["evidence"]}
        assert set(csv) & set(api)
        assert all(csv[m] == pytest.approx(api[m], abs=0.006) for m in set(csv) & set(api))
