"""The weekly list and the monthly report as files (RPT-03). They are made from the same figures as the pages."""

from __future__ import annotations

import datetime as dt
import io
import json
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Literal

from mizan.adoption import ACT_DAYS, REVIEW_DAYS
from mizan.dates import HERE
from mizan.security import User

FOLDER = Path(__file__).parent
Format = Literal["pdf", "xlsx"]
MEDIA = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}
# The words of the pages (web/src/api.ts).
DECISIONS = {"none": "Not reviewed", "keep_watching": "Keep watching", "contact_borrower": "Contact borrower",
             "prepare_restructuring": "Prepare restructuring", "not_a_concern": "Not a concern"}  # fmt: skip
STATUS = {"met": "Met", "below": "Below", "not_known": "Not known yet"}
FILTERS = {"district": "District", "sector": "Sector", "product": "Product", "decision_status": "Decision"}

PDF_ROWS = 2000  # laying out many more takes gigabytes of memory
Kind = Literal["text", "whole", "money", "share", "date", "time", "code"]


@dataclass
class Table:
    name: str
    columns: list[tuple[str, Kind, float]]  # heading, kind, share of the page's width
    rows: list[list[Any]]
    empty: str = "None."


@dataclass
class Document:
    title: str
    subtitle: str
    tables: list[Table]
    about: list[tuple[str, Any]]
    notes: list[str] = field(default_factory=list)
    stamp: str = ""


def words(code: str) -> str:
    if code == "sme":
        return "SME"
    s = code.replace("_", " ")
    return s[:1].upper() + s[1:]


def _date(d: dt.date) -> str:
    return f"{d.day} {d:%b %Y}"


def _here(iso: str) -> dt.datetime:
    return dt.datetime.fromisoformat(iso).astimezone(HERE).replace(tzinfo=None, microsecond=0)


def _made(user: User) -> tuple[str, list[tuple[str, Any]]]:
    now = dt.datetime.now(HERE).replace(tzinfo=None, microsecond=0)
    stamp = f"Exported by {user.username} on {_text(now, 'time')}"
    return stamp, [("Exported by", user.username), ("Exported at", now)]


def weekly_list(w: dict[str, Any], filters: dict[str, str], user: User) -> Document:
    as_of = dt.date.fromisoformat(w["as_of"])
    stamp, made = _made(user)
    used = "; ".join(
        f"{FILTERS[k]}: {DECISIONS[v] if k == 'decision_status' else v if k == 'district' else words(v)}"
        for k, v in filters.items()
    )
    place: list[tuple[str, Kind, float]] = [("Sector", "code", 3), ("District", "text", 2), ("Outstanding", "money", 3),
                                            ("Currency", "text", 1.5)]  # fmt: skip
    where = lambda x: [x["sector"], x["district"], x["outstanding"], x["currency"]]  # noqa: E731
    whose = "in your districts" if user.role == "officer" else "in the whole bank"
    return Document(
        title="Weekly list",
        subtitle=f"Records as of {_date(as_of)}" + (f". Filters: {used}" if used else ""),
        tables=[
            Table(
                "List",
                [("Rank", "whole", 1.1), ("Loan", "text", 2.3), ("Product", "code", 1.8), ("Main reason", "text", 7.5),
                 ("Records left out", "whole", 1.5), ("Sector", "code", 2.5), ("District", "text", 1.6),
                 ("Outstanding", "money", 2.4), ("Currency", "text", 1.6), ("Weeks flagged", "whole", 1.5),
                 ("Decision", "text", 2.4)],
                [[x["rank"], x["loan_id"], x["product"], x["main_reason"] or "", x["records_set_aside"],
                  *where(x), x["weeks_flagged"], DECISIONS[x["decision_status"]]] for x in w["items"]],
                "No loans match these filters." if used else "No loans to review.",
            ),
            Table(
                "Hidden",
                [("Loan", "text", 3), *place, ("Hidden until", "date", 3)],
                [[x["loan_id"], *where(x), _here(x["hidden_until"]).date()] for x in w["hidden"]["items"]],
            ),
            Table(
                "Too little history",
                [("Loan", "text", 3), *place],
                [[x["loan_id"], *where(x)] for x in w["insufficient_history"]["items"]],
            ),
        ],
        about=[
            ("Records as of", as_of),
            (f"Flagged loans {whose}", w["total_flagged"]),
            ("Review limit for the bank", w["capacity"]),
            ("Flagged loans left off", w["left_off"]),
            ("Filters", used or "None"),
            *made,
        ],
        notes=[
            "Rank puts loans in order. It is not a probability of default.",
            "Hidden: marked not a concern. Too little history: the risk is unknown, not low.",
        ],
        stamp=stamp,
    )  # fmt: skip


def monthly(m: dict[str, Any], user: User) -> Document:
    stamp, made = _made(user)
    first, t = dt.date.fromisoformat(m["from"]), m["targets"]
    names = {
        "reviewed": f"Flags reviewed within {REVIEW_DAYS} days",
        "acted": f"Flags acted on within {ACT_DAYS} days",
    }
    signed = f"{t['signed_by']}, {_date(dt.date.fromisoformat(t['signed_on']))}" if t["signed_by"] else "Nobody yet"
    return Document(
        title="Monthly report",
        subtitle=f"Flags first shown in {first:%B %Y}: {m['flags']}",
        tables=[
            Table(
                "Report",
                [("Measure", "text", 5), ("Done", "whole", 1), ("Of", "whole", 1), ("Share", "share", 1),
                 ("Waiting", "whole", 1), ("Target", "share", 1), ("Status", "text", 2)],
                [[label, x["done"], x["of"], x["share"], x["waiting"], x["target"], STATUS[x["status"]]]
                 for k, label in names.items() if (x := m[k])],
            ),
            Table(
                "Districts",
                [("District", "text", 2), ("Flags", "whole", 1), ("Reviewed", "whole", 1), ("Reviewed of", "whole", 1),
                 ("Reviewed share", "share", 1), ("Acted on", "whole", 1), ("Acted on of", "whole", 1),
                 ("Acted on share", "share", 1)],
                [[d["district"], d["flags"], *(d[k][v] for k in names for v in ("done", "of", "share"))]
                 for d in m["districts"]],
                "No new flags this month.",
            ),
            Table(
                "Lists",
                [("Records as of", "date", 1), ("Made at", "time", 1), ("Loans", "whole", 1)],
                [[dt.date.fromisoformat(x["as_of"]), _here(x["made_at"]), x["listed"]] for x in m["lists"]],
                "No list was made this month.",
            ),
        ],
        about=[
            ("Month", m["month"]),
            ("New flags", m["flags"]),
            ("Counting began", dt.date.fromisoformat(m["counted_since"])),
            ("Targets signed by", signed),
            *made,
        ],
        notes=[*m["notes"], "Waiting: flags still within their time. They are not in the share."],
        stamp=stamp,
    )  # fmt: skip


def _text(v: Any, kind: Kind) -> str:
    """A value as the page writes it."""
    if v is None:
        return "Not known yet"
    if kind == "share":
        return f"{(Decimal(str(v)) * 100).quantize(Decimal(1), ROUND_HALF_UP)}%"
    if kind in ("money", "whole"):
        return f"{Decimal(str(v)).quantize(Decimal(1), ROUND_HALF_UP):,}"
    if kind == "time":
        return f"{_date(v)}, {v:%H:%M}"
    if kind == "code":
        return words(v)
    return _date(v) if kind == "date" else str(v)


def _kind(v: Any) -> Kind:
    if isinstance(v, dt.datetime):
        return "time"
    if isinstance(v, dt.date):
        return "date"
    return "whole" if isinstance(v, int) else "text"


def make(kind: Format, d: Document) -> bytes:
    return _xlsx(d) if kind == "xlsx" else _pdf(d)


# ---------- XLSX ----------


def _xlsx(d: Document) -> bytes:
    import xlsxwriter

    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True})
    book.set_properties({"title": f"MizanAI {d.title.lower()}"})
    looks: dict[str, dict[str, Any]] = {
        "text": {"text_wrap": True}, "code": {}, "whole": {"num_format": "#,##0"}, "money": {"num_format": "#,##0"},
        "share": {"num_format": "0%"}, "date": {"num_format": "d mmm yyyy", "align": "left"},
        "time": {"num_format": "d mmm yyyy, hh:mm", "align": "left"},
    }  # fmt: skip
    style = {k: book.add_format({"valign": "top", **v}) for k, v in looks.items()}
    head = book.add_format({"bold": True, "bottom": 1, "text_wrap": True, "valign": "top"})

    def put(sheet: Any, row: int, col: int, v: Any, kind: Kind) -> None:
        if v is None:
            sheet.write_blank(row, col, None, style[kind])
        elif kind in ("text", "code"):
            sheet.write_string(row, col, str(v), style[kind])  # never a formula or a link, whatever it begins with
        elif kind in ("date", "time"):
            sheet.write_datetime(row, col, v, style[kind])
        else:
            sheet.write_number(row, col, v, style[kind])

    for t in d.tables:
        sheet = book.add_worksheet(t.name)
        sheet.freeze_panes(1, 0)
        sheet.set_landscape()
        sheet.set_paper(9)
        sheet.fit_to_pages(1, 0)
        sheet.repeat_rows(0)
        for i, (name, _, _) in enumerate(t.columns):
            sheet.write_string(0, i, name, head)
            sheet.set_column(i, i, {"Main reason": 60, "Measure": 34, "Made at": 20}.get(name, 15))
        for r, row in enumerate(t.rows, 1):
            for i, v in enumerate(row):
                put(sheet, r, i, v, t.columns[i][1])
        if t.rows:
            sheet.autofilter(0, 0, len(t.rows), len(t.columns) - 1)
    sheet = book.add_worksheet("About")
    sheet.set_column(0, 0, 34)
    sheet.set_column(1, 1, 60)
    for r, (label, v) in enumerate(d.about):
        sheet.write_string(r, 0, label, head)
        put(sheet, r, 1, v, _kind(v))
    for r, note in enumerate(d.notes, len(d.about) + 1):
        sheet.write_string(r, 0, note)
    book.close()
    return out.getvalue()


# ---------- PDF ----------


def _pdf(d: Document) -> bytes:
    """The layout is in export.typ. Everything is handed over as data, so no text can act as markup."""
    import typst

    tables = [
        {
            "name": t.name,
            "heads": [name for name, _, _ in t.columns],
            "widths": [width for _, _, width in t.columns],
            "right": [kind in ("whole", "money", "share") for _, kind, _ in t.columns],
            "rows": [[_text(v, kind) for v, (_, kind, _) in zip(row, t.columns, strict=True)] for row in t.rows],
            "empty": t.empty,
        }
        for t in d.tables
    ]
    data = {"title": d.title, "subtitle": d.subtitle, "notes": d.notes, "tables": tables, "stamp": d.stamp,
            "about": [[k, _text(v, _kind(v))] for k, v in d.about]}  # fmt: skip
    return bytes(
        typst.compile(FOLDER / "export.typ", sys_inputs={"data": json.dumps(data)},
                      font_paths=[FOLDER / "fonts"], ignore_system_fonts=True)
    )  # fmt: skip
