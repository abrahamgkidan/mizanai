"""Amharic wording of the reasons, shown only once a fluent credit professional has approved it (EXP-06).

The numbers are taken from the English sentence that was stored with the score, so the two can never differ.
"""

from __future__ import annotations

import datetime as dt
import re
from collections import ChainMap
from functools import lru_cache
from typing import Any

import sqlalchemy as sa

from mizan import db
from mizan.dates import HERE
from mizan.ingest import BadInput
from mizan.jobs import Conflict
from mizan.reasons import PERIODS, TEMPLATES

ENGLISH = ChainMap(PERIODS, TEMPLATES)  # reasons first when listed

# Drafts, not checked by a fluent speaker. They are shown to the risk lead and the auditor only.
DRAFTS: dict[str, str] = {
    "LATE_RISING": "የመክፈያ ጊዜያቸው የደረሱት የመጨረሻዎቹ ሦስት የብድር ክፍያዎች በአማካይ {last3} ቀን ዘግይተው ተከፍለዋል፤ "
    "ከዚያ በፊት አማካዩ {prev3} ቀን ነበር።",
    "LATE_RISING_OPEN": "እስካሁን ያልተከፈለውን ጨምሮ፣ የመክፈያ ጊዜያቸው የደረሱት የመጨረሻዎቹ ሦስት የብድር ክፍያዎች እስካሁን በአማካይ {last3} ቀን ዘግይተዋል፤ "
    "ከዚያ በፊት አማካዩ {prev3} ቀን ነበር።",
    "LATE": "የመክፈያ ጊዜያቸው የደረሱት የመጨረሻዎቹ ሦስት የብድር ክፍያዎች በአማካይ {last3} ቀን ዘግይተው ተከፍለዋል።",
    "LATE_OPEN": "እስካሁን ያልተከፈለውን ጨምሮ፣ የመክፈያ ጊዜያቸው የደረሱት የመጨረሻዎቹ ሦስት የብድር ክፍያዎች እስካሁን በአማካይ {last3} ቀን ዘግይተዋል።",
    "SPLIT": "የመክፈያ ጊዜያቸው ከደረሱት የመጨረሻዎቹ ስድስት የብድር ክፍያዎች ውስጥ በከፊል ወይም ከአንድ ጊዜ በላይ ተከፋፍለው የተከፈሉት ብዛት {splits} ነው።",
    "SPLIT_SHORT": "እስካሁን የመክፈያ ጊዜያቸው ከደረሱት የብድር ክፍያዎች ውስጥ በከፊል ወይም ከአንድ ጊዜ በላይ ተከፋፍለው የተከፈሉት ብዛት {splits} ነው።",
    "OVERDUE": "ሙሉ በሙሉ ካልተከፈሉት የብድር ክፍያዎች መካከል ከሁሉም ቀድሞ መከፈል የነበረበት ክፍያ የመክፈያ ቀኑ ካለፈ {dpd} ቀን ሆኖታል።",
    "LONGEST": "የመክፈያ ጊዜያቸው ከደረሱት የመጨረሻዎቹ ስድስት የብድር ክፍያዎች ረጅሙ መዘግየት {longest} ቀን ነበር።",
    "LONGEST_OPEN": "የመክፈያ ጊዜያቸው ከደረሱት የመጨረሻዎቹ ስድስት የብድር ክፍያዎች ረጅሙ መዘግየት እስካሁን {longest} ቀን ነው።",
    "LONGEST_SHORT": "እስካሁን የመክፈያ ጊዜያቸው ከደረሱት የብድር ክፍያዎች ረጅሙ መዘግየት {longest} ቀን ነበር።",
    "LONGEST_SHORT_OPEN": "እስካሁን የመክፈያ ጊዜያቸው ከደረሱት የብድር ክፍያዎች ረጅሙ መዘግየት {longest} ቀን ነው፤ አሁንም አልተከፈለም።",
    "PERIOD_ONE": "የመክፈያ ቀኑ {start} (እ.ኤ.አ.) የሆነ የብድር ክፍያ",
    "PERIOD": "የመክፈያ ቀናቸው ከ{start} እስከ {end} (እ.ኤ.አ.) የሆኑ የብድር ክፍያዎች",
    "AS_OF": "እስከ {day} (እ.ኤ.አ.) ባለው መረጃ መሠረት",
}

# Words for a cause, an accusation or a prediction (EXP-04). A second line of defence: the person who approves decides.
BANNED: tuple[str, ...] = (
    "ምክንያት", "ምክኒያት", "ሳቢያ", "የተነሳ", "የተነሣ",  # because of
    "ማጭበርበር", "አጭበር", "ያጭበረብ", "አታላይ", "ቸልተ", "ፈቃደኛ", "እምቢ",  # fraud, deceiver, negligent, unwilling, refuses
    "ሆን ብሎ", "ሆነ ብሎ", "ሆን ብለ", "ሆን ተብሎ",  # deliberately
    "በእርግጥ", "እርግጠኛ", "በእርግጠኝነት", "አይከፍልም", "አይከፍሉም",  # certainly, will not pay
)  # fmt: skip

_SLOT = re.compile(r"\{(\w+)\}")
_DATE = r"\d{4}-\d\d-\d\d"
_FILL = {"splits": r"\d+", "start": _DATE, "end": _DATE, "day": _DATE}
_EXAMPLE = {"last3": "18", "prev3": "5", "splits": "3", "dpd": "12", "longest": "25",
            "start": "2025-01-31", "end": "2025-03-31", "day": "2025-03-31"}  # fmt: skip


@lru_cache
def _pattern(english: str) -> re.Pattern[str]:
    """Reads the numbers back from a sentence. The unit, "days", belongs to the template."""
    parts = _SLOT.split(english)
    odd = [f"(?P<{p}>{_FILL[p]})" if p in _FILL else f"(?P<{p}>-?\\d+) days?" for p in parts[1::2]]
    return re.compile("".join(re.escape(a) + b for a, b in zip(parts[::2], [*odd, ""], strict=True)))


def _filled(wording: str, values: dict[str, str]) -> str:
    return _SLOT.sub(lambda m: values[m[1]], wording)


def check(code: str, wording: str) -> None:
    if len(wording) > 500:
        raise BadInput("the wording is longer than 500 characters")
    want = sorted(_SLOT.findall(ENGLISH[code]))
    if sorted(_SLOT.findall(wording)) != want or re.search(r"[{}]", _SLOT.sub("", wording)):
        raise BadInput(f"the wording needs {' and '.join('{' + w + '}' for w in want)}, once each, and no other braces")
    plain = _SLOT.sub("", wording)
    if any(x.isnumeric() for x in plain):
        raise BadInput("the wording has a digit of its own; numbers come only from the placeholders")
    if "}{" in wording or re.search(r"(?:[.,]|[-+\u2010-\u2015\u2212]\s*)\{(?!start|end|day)", wording):
        raise BadInput("a sign or another placeholder right before a number would change it")
    if not re.search(r"[\u1200-\u135a]", plain):
        raise BadInput("the wording is not in Amharic")
    if not wording.isprintable():
        raise BadInput("the wording has a line break or an invisible character")
    for word in BANNED:
        if word in re.sub(r"[\s\u1361]+", " ", plain):
            raise BadInput(f"the wording names a cause, accuses or predicts: {word}")


for _code, _draft in DRAFTS.items():
    check(_code, _draft)


class Wording:
    """The approved wording, as it is now."""

    def __init__(self, c: sa.Connection) -> None:
        q = "SELECT DISTINCT ON (code) * FROM reason_wording ORDER BY code, id DESC"
        self.rows = {
            x.code: x
            for x in c.execute(sa.text(q))
            if x.amharic is not None and x.english == ENGLISH.get(x.code)
        }  # fmt: skip

    def reason(self, code: str | None, sentence: str | None) -> str | None:
        x, found = self.rows.get(code or ""), None
        if x is not None and sentence is not None:
            found = _pattern(x.english).fullmatch(sentence)
        return _filled(x.amharic, found.groupdict()) if x is not None and found else None

    def period(self, text: str) -> str | None:
        return next((said for code in PERIODS if (said := self.reason(code, text))), None)

    def item(self, code: str) -> dict[str, Any]:
        x, english = self.rows.get(code), ENGLISH[code]
        days = {k: v if k in _FILL else f"{v} days" for k, v in _EXAMPLE.items()}
        amharic = x.amharic if x else None
        return {
            "code": code, "english": english, "draft": DRAFTS[code], "amharic": amharic,
            "approved_by": x.approved_by if x else None,
            "approved_on": x.approved_on.isoformat() if x else None,
            "set_by": x.username if x else None,
            "example": {"english": _filled(english, days), "draft": _filled(DRAFTS[code], _EXAMPLE),
                        "amharic": _filled(amharic, _EXAMPLE) if amharic else None},
        }  # fmt: skip


def templates(c: sa.Connection) -> dict[str, Any]:
    w = Wording(c)
    return {"items": [w.item(code) for code in ENGLISH]}


def _known(code: str) -> None:
    if code not in ENGLISH:
        raise LookupError("no such template")


def _write(c: sa.Connection, code: str, username: str, amharic: str | None, by: str | None, on: dt.date | None) -> None:
    q = ("INSERT INTO reason_wording (code, english, amharic, approved_by, approved_on, username) "
         "VALUES (:c, :e, :a, :b, :o, :u)")  # fmt: skip
    c.execute(sa.text(q), {"c": code, "e": ENGLISH[code], "a": amharic, "b": by, "o": on, "u": username})


def _lock(c: sa.Connection) -> None:
    """One change at a time, so the audit log tells them in the order in which they count."""
    c.execute(sa.text("LOCK TABLE reason_wording IN SHARE ROW EXCLUSIVE MODE"))


def approve(
    c: sa.Connection, username: str, code: str, wording: str, by: str, on: dt.date, english: str | None = None
) -> dict[str, Any]:
    _known(code)
    if english not in (None, ENGLISH[code]):
        raise Conflict("the English of this reason has changed; load the page again and compare")
    check(code, wording)
    if on > dt.datetime.now(HERE).date():
        raise BadInput("the date of approval is in the future")
    _lock(c)
    _write(c, code, username, wording, by, on)
    db.audit(c, username, "approve_wording", code, amharic=wording, approved_by=by, approved_on=on.isoformat())
    return Wording(c).item(code)


def withdraw(c: sa.Connection, username: str, code: str) -> dict[str, Any]:
    _known(code)
    _lock(c)
    if code not in Wording(c).rows:
        raise Conflict("no wording is approved for this reason")
    _write(c, code, username, None, None, None)
    db.audit(c, username, "withdraw_wording", code)
    return Wording(c).item(code)
