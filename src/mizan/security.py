"""Accounts, passwords, sessions and lockout (SEC-01)."""

from __future__ import annotations

import hashlib
import os
import secrets
from dataclasses import dataclass

import sqlalchemy as sa
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from mizan.db import audit

ROLES = ("officer", "risk_lead", "auditor", "admin")
MIN_PASSWORD = 12
MAX_FAILURES = 5
LOCK_MINUTES = 15
IDLE_MINUTES = int(os.environ.get("MIZAN_SESSION_IDLE_MINUTES", "30"))
SESSION_HOURS = 10

_hasher = PasswordHasher()
_DUMMY = _hasher.hash(secrets.token_hex(16))


@dataclass(frozen=True)
class User:
    username: str
    role: str
    districts: tuple[str, ...]

    def sees(self, district: str) -> bool:
        return self.role in ("risk_lead", "auditor") or (self.role == "officer" and district in self.districts)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_password_rules(username: str, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"the password must have at least {MIN_PASSWORD} characters")
    if len(password) > 256:
        raise ValueError("the password is too long")
    if password.lower() == username.lower() or len(set(password)) < 5:
        raise ValueError("the password is too easy to guess")


def create_user(c: sa.Connection, username: str, password: str, role: str, districts: list[str], actor: str) -> None:
    username = username.strip()
    if not username or len(username) > 100:
        raise ValueError("enter a username of up to 100 characters")
    if role not in ROLES:
        raise ValueError(f"role must be one of {', '.join(ROLES)}")
    check_password_rules(username, password)
    if c.execute(sa.text("SELECT 1 FROM app_user WHERE username = :u"), {"u": username}).scalar():
        raise FileExistsError("that username is taken")
    c.execute(
        sa.text("INSERT INTO app_user (username, password_hash, role, districts) VALUES (:u, :p, :r, :d)"),
        {"u": username, "p": _hasher.hash(password), "r": role, "d": sorted(set(districts))},
    )
    audit(c, actor, "user_create", username, role=role, districts=sorted(set(districts)))


def block_user(c: sa.Connection, username: str, actor: str) -> None:
    q = "UPDATE app_user SET active = false WHERE username = :u AND active RETURNING id"
    user = c.execute(sa.text(q), {"u": username}).scalar()
    if user is None:
        raise ValueError("no open account has that username")
    c.execute(sa.text("DELETE FROM app_session WHERE user_id = :i"), {"i": user})
    audit(c, actor, "user_block", username)


def _matches(stored: str, password: str) -> bool:
    try:
        return _hasher.verify(stored, password)
    except (VerificationError, InvalidHashError):
        return False


def sign_in(c: sa.Connection, username: str, password: str) -> tuple[str, str | None]:
    """Returns ("ok", token), ("locked", None) or ("refused", None). The caller commits in every case."""
    who = {"u": username}
    # One attempt per name at a time, so parallel guesses cannot slip past the counter.
    c.execute(sa.text("SELECT pg_advisory_xact_lock(7303, hashtext(:u))"), who)
    if c.execute(sa.text("SELECT 1 FROM login_failure WHERE username = :u AND locked_until > now()"), who).scalar():
        known = c.execute(sa.text("SELECT 1 FROM app_user WHERE username = :u"), who).scalar()
        audit(c, username if known else "unknown", "sign_in_refused")
        return "locked", None
    row = c.execute(sa.text("SELECT id, password_hash FROM app_user WHERE username = :u AND active"), who).first()
    # Hash something either way, so timing does not reveal which names exist.
    if not _matches(row.password_hash if row else _DUMMY, password) or row is None:
        c.execute(
            sa.text(
                "INSERT INTO login_failure AS f (username, failures) VALUES (:u, 1) ON CONFLICT (username) DO UPDATE "
                "SET failures = CASE WHEN f.last_at < now() - make_interval(mins => :m) THEN 1 "
                "ELSE f.failures + 1 END, last_at = now(), locked_until = NULL"
            ),
            {**who, "m": LOCK_MINUTES},
        )
        locked = c.execute(
            sa.text("UPDATE login_failure SET locked_until = now() + make_interval(mins => :m), failures = 0 "
                    "WHERE username = :u AND failures >= :n RETURNING 1"),
            {**who, "m": LOCK_MINUTES, "n": MAX_FAILURES},
        ).scalar()  # fmt: skip
        # An unknown name may be a password typed in the wrong box, so it is not written down.
        audit(c, username if row else "unknown", "sign_in_locked" if locked else "sign_in_failed")
        return "refused", None
    c.execute(sa.text("DELETE FROM login_failure WHERE username = :u"), who)
    c.execute(sa.text("DELETE FROM app_session WHERE expires_at < now()"))
    token = secrets.token_urlsafe(32)
    c.execute(
        sa.text("INSERT INTO app_session (token_hash, user_id, expires_at) "
                "VALUES (:t, :i, now() + make_interval(hours => :h))"),
        {"t": _token_hash(token), "i": row.id, "h": SESSION_HOURS},
    )  # fmt: skip
    audit(c, username, "sign_in")
    return "ok", token


def user_for(c: sa.Connection, token: str, active: bool = True) -> User | None:
    """`active`: a person did this. A page that refreshes itself must not keep an unattended session alive."""
    row = c.execute(
        sa.text(
            "UPDATE app_session s SET last_seen = CASE WHEN :a THEN now() ELSE s.last_seen END "
            "FROM app_user u WHERE s.token_hash = :t AND u.id = s.user_id "
            "AND u.active AND s.expires_at > now() AND s.last_seen > now() - make_interval(mins => :m) "
            "RETURNING u.username, u.role, u.districts"
        ),
        {"t": _token_hash(token), "m": IDLE_MINUTES, "a": active},
    ).first()
    return User(row.username, row.role, tuple(row.districts)) if row else None


def sign_out(c: sa.Connection, token: str) -> None:
    c.execute(sa.text("DELETE FROM app_session WHERE token_hash = :t"), {"t": _token_hash(token)})


def change_password(c: sa.Connection, user: User, current: str, new: str, token: str) -> bool:
    stored = c.execute(
        sa.text("SELECT password_hash FROM app_user WHERE username = :u"), {"u": user.username}
    ).scalar_one()  # fmt: skip
    if not _matches(stored, current):
        return False
    check_password_rules(user.username, new)
    c.execute(sa.text("UPDATE app_user SET password_hash = :p WHERE username = :u"),
              {"p": _hasher.hash(new), "u": user.username})  # fmt: skip
    c.execute(
        sa.text("DELETE FROM app_session s USING app_user u WHERE u.id = s.user_id AND u.username = :u "
                "AND s.token_hash <> :t"),
        {"u": user.username, "t": _token_hash(token)},
    )  # fmt: skip
    audit(c, user.username, "password_change")
    return True
