"""Web API (docs/contract.md). Permissions are declared on each route and checked here, never in the browser."""

from __future__ import annotations

import csv
import io
import os
import shutil
import tempfile
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

import sqlalchemy as sa
from fastapi import (
    APIRouter,
    Cookie,
    Depends,
    FastAPI,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
    UploadFile,
)
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import AfterValidator, BaseModel, Field, StringConstraints

from mizan import adoption, amharic, db, export, jobs, monitor, ops, review, security, trail
from mizan.ingest import BadInput, Mapping, read_batch
from mizan.security import User

COOKIE = "mizan_session"
STATIC = Path(__file__).parent / "static"
MAX_IMPORT = 500 * 2**20  # five files together
MAX_BODY = 2**20  # anything else
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
                               "form-action 'self'; frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}  # fmt: skip

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class Login(BaseModel):
    username: str = Field(max_length=100)
    password: str = Field(max_length=256)


class PasswordChange(BaseModel):
    current: str = Field(max_length=256)
    new: str = Field(max_length=256)


class Decision(BaseModel):
    decision: Literal["keep_watching", "contact_borrower", "prepare_restructuring", "not_a_concern"]
    note: Text
    corrects_id: int | None = None
    run_id: int | None = None


class Capacity(BaseModel):
    capacity: int = Field(ge=1, le=10_000, strict=True)


class NewUser(BaseModel):
    username: Name
    password: str
    role: Literal["officer", "risk_lead", "auditor", "admin"]
    districts: list[Name] = []


def _printable(text: str) -> str:
    text = " ".join(text.split())  # a name copied from Word can hold other kinds of spaces
    if not text.isprintable():
        raise ValueError("invisible characters")
    return text


Person = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200), AfterValidator(_printable)
]


class Targets(BaseModel):
    reviewed: float = Field(gt=0, le=1)
    acted: float = Field(gt=0, le=1)
    signed_by: Person
    signed_on: date


class Wording(BaseModel):
    amharic: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
    approved_by: Person
    approved_on: date
    english: str | None = None


Status = Literal["none", "keep_watching", "contact_borrower", "prepare_restructuring", "not_a_concern"]
Month = Annotated[str | None, Query(pattern=r"^20\d\d-(0[1-9]|1[0-2])$")]


def connection(request: Request) -> Iterator[sa.Connection]:
    with db.engine(request.app.state.url).begin() as c:
        yield c


# "function" scope commits before the response is sent, so a client never sees success for work that failed to save.
Db = Annotated[sa.Connection, Depends(connection, scope="function")]


def same_site(x_mizan_request: Annotated[str | None, Header()] = None) -> None:
    """A header that a form on another site cannot send."""
    if x_mizan_request != "1":
        raise HTTPException(403, "missing X-Mizan-Request header")


def signed_in(request: Request, mizan_session: Annotated[str | None, Cookie()] = None) -> User:
    # Its own transaction, so the session clock advances even when the request itself fails.
    with db.engine(request.app.state.url).begin() as c:
        by_hand = request.url.path != "/api/alerts"  # every administrator page asks for these by itself
        user = security.user_for(c, mizan_session, by_hand) if mizan_session else None
    if user is None:
        raise HTTPException(401, "sign in first")
    if request.method != "GET":
        same_site(request.headers.get("x-mizan-request"))
    return user


def allow(*roles: str) -> Callable[[User], User]:
    def check(user: Annotated[User, Depends(signed_in)]) -> User:
        if user.role not in roles:
            raise HTTPException(403, "your role does not allow this")
        return user

    return check


Anyone = Annotated[User, Depends(signed_in)]
Reader = Annotated[User, Depends(allow("officer", "risk_lead", "auditor"))]
Reviewer = Annotated[User, Depends(allow("officer", "risk_lead"))]
Lead = Annotated[User, Depends(allow("risk_lead"))]
LeadOrAuditor = Annotated[User, Depends(allow("risk_lead", "auditor"))]
Auditor = Annotated[User, Depends(allow("auditor"))]
Admin = Annotated[User, Depends(allow("admin"))]
AdminOrAuditor = Annotated[User, Depends(allow("admin", "auditor"))]
NotOfficer = Annotated[User, Depends(allow("risk_lead", "auditor", "admin"))]

r = APIRouter(prefix="/api")


@r.get("/health")
def health(c: Db) -> dict[str, str]:
    c.execute(sa.text("SELECT 1"))
    return {"status": "ok"}


def _me(u: User) -> dict[str, Any]:
    return {"username": u.username, "role": u.role, "districts": list(u.districts)}


@r.post("/auth/login", dependencies=[Depends(same_site)])
def login(body: Login, response: Response, request: Request) -> dict[str, Any]:
    with db.engine(request.app.state.url).begin() as c:
        result, token = security.sign_in(c, body.username, body.password)
        user = security.user_for(c, token) if token else None
    if result == "locked":
        raise HTTPException(423, "too many attempts; try again in 15 minutes")
    if token is None or user is None:
        raise HTTPException(401, "the username or password is wrong")
    response.set_cookie(
        COOKIE, token, httponly=True, samesite="strict", path="/", max_age=security.SESSION_HOURS * 3600,
        secure=os.environ.get("MIZAN_HTTPS", "0") == "1" or bool(os.environ.get("MIZAN_TLS_CERT")),
    )  # fmt: skip
    return _me(user)


@r.post("/auth/logout", status_code=204)
def logout(user: Anyone, c: Db, response: Response, mizan_session: Annotated[str, Cookie()]) -> None:
    security.sign_out(c, mizan_session)
    db.audit(c, user.username, "sign_out")
    response.delete_cookie(COOKIE, path="/", httponly=True, samesite="strict")


@r.get("/auth/me")
def me(user: Anyone) -> dict[str, Any]:
    return _me(user)


@r.post("/auth/password", status_code=204)
def password(body: PasswordChange, user: Anyone, c: Db, mizan_session: Annotated[str, Cookie()]) -> None:
    try:
        done = security.change_password(c, user, body.current, body.new, mizan_session)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    if not done:
        raise HTTPException(403, "the current password is wrong")


@r.get("/worklist")
def get_worklist(
    user: Reader, c: Db, district: str | None = None, sector: str | None = None, product: str | None = None,
    decision_status: Status | None = None,
) -> dict[str, Any]:  # fmt: skip
    found = review.worklist(c, user, district, sector, product, decision_status)
    db.audit(c, user.username, "view", "weekly list", as_of=found["as_of"])
    return found


def _file(name: str, kind: export.Format, body: bytes) -> Response:
    head = {"Content-Disposition": f'attachment; filename="{name}.{kind}"'}
    return Response(body, media_type=export.MEDIA[kind], headers=head)


@r.get("/worklist/export")
def export_worklist(
    user: Reader, c: Db, format: export.Format, district: str | None = None, sector: str | None = None,
    product: str | None = None, decision_status: Status | None = None, reasons: Literal["en", "am"] = "en",
) -> Response:  # fmt: skip
    found = review.worklist(c, user, district, sector, product, decision_status)
    if found["as_of"] is None:
        raise HTTPException(404, "there is no list yet")
    loans = sum(len(x) for x in (found["items"], found["hidden"]["items"], found["insufficient_history"]["items"]))
    if format == "pdf" and loans > export.PDF_ROWS:
        raise HTTPException(422, f"a PDF holds at most {export.PDF_ROWS:,} loans; choose Excel")
    filters = {"district": district, "sector": sector, "product": product, "decision_status": decision_status}
    used = {k: v for k, v in filters.items() if v is not None}
    if reasons == "am":
        for x in found["items"]:
            x["main_reason"] = x["main_reason_amharic"] or x["main_reason"]
    body = export.make(format, export.weekly_list(found, used, user))
    # Logged last: the audit log stays locked from here to the end of the request.
    db.audit(c, user.username, "export", "weekly list", format=format, as_of=found["as_of"],
             loans=len(found["items"]), **used, **({"reasons": "am"} if reasons == "am" else {}))  # fmt: skip
    return _file(f"mizan-weekly-list-{found['as_of']}", format, body)


@r.get("/loans/{loan_id}")
def get_loan(loan_id: str, user: Reader, c: Db) -> dict[str, Any]:
    page = review.loan_page(c, user, loan_id)
    db.audit(c, user.username, "view", loan_id)
    return page


@r.post("/loans/{loan_id}/decisions", status_code=201)
def post_decision(loan_id: str, body: Decision, user: Reviewer, c: Db) -> dict[str, Any]:
    try:
        return review.decide(c, user, loan_id, body.decision, body.note, body.corrects_id, body.run_id)
    except jobs.Conflict:
        raise
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


@r.post("/capacity")
def post_capacity(body: Capacity, user: Lead, c: Db) -> dict[str, int]:
    return {"capacity": review.set_capacity(c, user, body.capacity)}


@r.get("/reports/performance")
def performance(user: LeadOrAuditor, c: Db) -> dict[str, Any]:
    report = c.execute(sa.text("SELECT report FROM model_version WHERE status = 'active'")).scalar()
    if report is None:
        raise HTTPException(404, "the active model has no back-test report")
    db.audit(c, user.username, "view", "performance report")
    return report


@r.get("/reports/monthly")
def monthly(user: LeadOrAuditor, c: Db, month: Month = None) -> dict[str, Any]:
    found = adoption.monthly(c, month)
    db.audit(c, user.username, "view", "monthly report", month=found["month"])
    return found


@r.get("/reports/monthly/export")
def export_monthly(user: LeadOrAuditor, c: Db, format: export.Format, month: Month = None) -> Response:
    found = adoption.monthly(c, month)
    if found["counted_since"] is None:
        raise HTTPException(404, "there is no list yet")
    body = export.make(format, export.monthly(found, user))
    db.audit(c, user.username, "export", "monthly report", format=format, month=found["month"])
    return _file(f"mizan-monthly-report-{found['month']}", format, body)


@r.post("/targets")
def post_targets(body: Targets, user: Lead, c: Db) -> dict[str, Any]:
    return adoption.set_targets(c, user.username, body.reviewed, body.acted, body.signed_by, body.signed_on)


@r.get("/templates")
def templates(user: LeadOrAuditor, c: Db) -> dict[str, Any]:
    return amharic.templates(c)


@r.post("/templates/{code}")
def approve_wording(code: str, body: Wording, user: Lead, c: Db) -> dict[str, Any]:
    return amharic.approve(c, user.username, code, body.amharic, body.approved_by, body.approved_on, body.english)


@r.post("/templates/{code}/withdraw")
def withdraw_wording(code: str, user: Lead, c: Db) -> dict[str, Any]:
    return amharic.withdraw(c, user.username, code)


@r.get("/models")
def models(user: LeadOrAuditor, c: Db) -> list[dict[str, Any]]:
    q = sa.text("SELECT id, kind, status, created_at, approved_by, run_record->'metrics' AS metrics, "
                "report->'model'->'metrics' AS backtest FROM model_version ORDER BY id DESC")  # fmt: skip
    return [{**m._mapping, "created_at": m.created_at.isoformat()} for m in c.execute(q)]


@r.get("/models/{model_id}/report")
def model_report(model_id: int, user: LeadOrAuditor, c: Db) -> dict[str, Any]:
    report = c.execute(sa.text("SELECT report FROM model_version WHERE id = :i"), {"i": model_id}).scalar()
    if report is None:
        raise HTTPException(404, "that model has no back-test report")
    db.audit(c, user.username, "view", f"report of model {model_id}")
    return report


@r.post("/models/{model_id}/approve")
def approve(model_id: int, user: Lead, c: Db) -> dict[str, Any]:
    return {"id": model_id, "status": jobs.approve_model(c, model_id, user.username)}


@r.post("/models/{model_id}/rollback")
def rollback(model_id: int, user: Lead, c: Db) -> dict[str, Any]:
    status, rescoring = jobs.rollback_model(c, model_id, user.username)
    return {"id": model_id, "status": status, "rescoring": rescoring}


@r.get("/alerts")
def alerts(user: Admin, c: Db) -> dict[str, Any]:
    return {"items": ops.alerts(c)}


@r.post("/jobs/{job_id}/retry")
def retry(job_id: int, user: Admin, c: Db) -> dict[str, Any]:
    return ops.retry(c, job_id, user.username)


@r.get("/monitoring")
def monitoring(user: LeadOrAuditor, c: Db) -> dict[str, Any]:
    return monitor.latest(c)


_BATCH = (
    "SELECT b.id, b.status, b.created_at, b.rows_total, b.rows_defective, b.report, b.is_current, "
    "j.payload->>'as_of' AS as_of, j.status AS job_status, j.error AS job_error FROM import_batch b "
    "LEFT JOIN job j ON (j.payload->>'batch_id')::bigint = b.id"
)


def _batch(b: Any) -> dict[str, Any]:
    scoring = {"as_of": b.as_of, "status": b.job_status, "error": b.job_error} if b.job_status else None
    return {
        "id": b.id,
        "status": b.status,
        "created_at": b.created_at.isoformat(),
        "rows_total": b.rows_total,
        "rows_defective": b.rows_defective,
        "is_current": b.is_current,
        "defects": {**b.report["defects"], **b.report["other_defects"]},
        "scoring": scoring,
    }


@r.get("/imports")
def imports(user: NotOfficer, c: Db) -> dict[str, Any]:
    return {"items": [_batch(b) for b in c.execute(sa.text(f"{_BATCH} ORDER BY b.id DESC LIMIT 200"))]}


@r.post("/imports", status_code=201)
def post_import(
    user: Admin, request: Request, response: Response, as_of: Annotated[date, Form()], loans: UploadFile,
    schedule: UploadFile, payments: UploadFile, events: UploadFile, watchlist: UploadFile,
) -> dict[str, Any]:  # fmt: skip
    url = request.app.state.url
    mapping = Mapping.load(os.environ.get("MIZAN_MAPPING") or None)
    given = {"loans": loans, "schedule": schedule, "payments": payments, "events": events, "watchlist": watchlist}
    with tempfile.TemporaryDirectory(prefix="mizan-") as tmp:
        for name, f in given.items():
            # the uploaded file name is ignored
            with open(Path(tmp) / Path(mapping.files.get(name, f"{name}.csv")).name, "wb") as out:
                shutil.copyfileobj(f.file, out)
        flat = Mapping({k: Path(v).name for k, v in mapping.files.items()}, mapping.columns, mapping.codes)
        batch = read_batch(tmp, flat)
    if batch.accepted:  # before anything is stored, so a mistyped date changes nothing
        t = batch.tables
        jobs.check_date(as_of.isoformat(), t["payments"].recorded_at.unique(), t["schedule"].due_date.to_numpy())
    batch_id, new = db.store_batch(url, batch, user.username)
    with db.engine(url).begin() as c:
        if new and batch.accepted:
            jobs.enqueue(c, "score", {"as_of": as_of.isoformat(), "actor": user.username, "batch_id": batch_id})
        body = _batch(c.execute(sa.text(f"{_BATCH} WHERE b.id = :i"), {"i": batch_id}).one())
    response.status_code = 422 if not batch.accepted else 201 if new else 200
    return body


@r.get("/imports/{batch_id}/defects.csv")
def defects(batch_id: int, user: Admin, c: Db) -> Response:
    report = c.execute(sa.text("SELECT report FROM import_batch WHERE id = :i"), {"i": batch_id}).scalar()
    if report is None:
        raise HTTPException(404, "no such import")
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["table", "line", "codes"])
    w.writerows([x["table"], x["line"], " ".join(x["codes"])] for x in report["rows"])
    db.audit(c, user.username, "export", f"defects of batch {batch_id}")
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="defects-{batch_id}.csv"'})  # fmt: skip


@r.get("/audit")
def audit_log(user: Auditor, c: Db, limit: int = 200) -> dict[str, Any]:
    q = sa.text("SELECT id, at, actor, action, object, detail FROM audit_event ORDER BY id DESC LIMIT :n")
    rows = c.execute(q, {"n": max(1, min(limit, 1000))})
    return {"items": [{**a._mapping, "at": a.at.isoformat()} for a in rows]}


@r.get("/audit/check")
def audit_check(
    user: Auditor, request: Request, seal: Annotated[str | None, Query(max_length=100)] = None
) -> dict[str, Any]:
    return trail.verify(db.engine(request.app.state.url), seal or None)


@r.get("/users")
def users(user: AdminOrAuditor, c: Db) -> dict[str, Any]:
    q = sa.text("SELECT username, role, districts, active FROM app_user ORDER BY username")
    return {"items": [dict(u._mapping) for u in c.execute(q)]}


@r.post("/users", status_code=201)
def post_user(body: NewUser, user: Admin, c: Db) -> dict[str, Any]:
    try:
        security.create_user(c, body.username, body.password, body.role, body.districts, user.username)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e
    except FileExistsError as e:
        raise HTTPException(409, str(e)) from e
    return {"username": body.username, "role": body.role, "districts": sorted(set(body.districts)), "active": True}


@r.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def unknown(rest: str) -> None:
    raise HTTPException(404, "no such address")


class Gate:
    """Refuses a request body before any of it is read: too large, or an import by someone who may not import."""

    def __init__(self, app: Any, url: str):
        self.app, self.url = app, url

    def refusal(self, request: Request) -> tuple[int, str] | None:
        importing = request.url.path.rstrip("/") == "/api/imports"
        if importing:
            token = request.cookies.get(COOKIE)
            with db.engine(self.url).begin() as c:
                user = security.user_for(c, token) if token else None
            if user is None:
                return 401, "sign in first"
            if user.role != "admin" or request.headers.get("x-mizan-request") != "1":
                return 403, "your role does not allow this"
        length = request.headers.get("content-length", "")
        if "transfer-encoding" in request.headers and not length:
            return 411, "the request must state its length"
        # the server itself holds a client to the length it states
        if length and (not length.isdigit() or int(length) > (MAX_IMPORT if importing else MAX_BODY)):
            return 413, "the request is too large"
        return None

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] == "http" and scope["method"] not in ("GET", "HEAD"):
            no = await run_in_threadpool(self.refusal, Request(scope))
            if no:
                await JSONResponse({"detail": no[1]}, no[0], {"Connection": "close"})(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app(database_url: str) -> FastAPI:
    app = FastAPI(title="MizanAI", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.url = database_url
    app.include_router(r)

    app.add_middleware(Gate, url=database_url)

    @app.middleware("http")
    async def headers(request: Request, call_next: Any) -> Response:
        response = await call_next(request)
        response.headers.update(HEADERS)
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def fail(code: int) -> Any:
        return lambda _request, exc: JSONResponse({"detail": str(exc)}, code)

    app.add_exception_handler(LookupError, fail(404))
    app.add_exception_handler(jobs.Conflict, fail(409))
    app.add_exception_handler(BadInput, fail(422))

    def bad_value(_request: Request, exc: Exception) -> JSONResponse:
        cause = getattr(exc, "orig", None)
        details = cause.args[0] if cause and cause.args and isinstance(cause.args[0], dict) else {}
        if not str(details.get("C", "")).startswith("22"):  # class 22: a value the database cannot hold
            raise exc
        return JSONResponse({"detail": "a value is not valid"}, 422)

    app.add_exception_handler(sa.exc.DBAPIError, bad_value)

    def bad_body(_request: Request, exc: Exception) -> JSONResponse:
        """Says what is wrong without sending back what was sent, which can be a password or half a character."""
        errors = exc.errors() if isinstance(exc, RequestValidationError) else []
        return JSONResponse({"detail": [{k: e[k] for k in ("type", "loc", "msg")} for e in errors]}, 422)

    app.add_exception_handler(RequestValidationError, bad_body)

    @app.get("/{path:path}", include_in_schema=False)
    def screen(path: str) -> FileResponse:
        wanted = (STATIC / path).resolve()
        if path and wanted.is_file() and wanted.is_relative_to(STATIC.resolve()):
            return FileResponse(wanted)
        if path.startswith("assets/") or not (STATIC / "index.html").is_file():
            raise HTTPException(404, "not found")
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    return app
