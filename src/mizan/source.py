"""Read-only access to a lender's database (SEC-03).

A read-only session can be switched back by whoever holds it, so the account itself must have no way to write.
This check runs before every use of the source.
"""

from __future__ import annotations

import sqlalchemy as sa

from mizan.db import engine

# Every role the account belongs to counts, including those it would have to switch to with SET ROLE.
_POWERS = """
WITH me AS (SELECT * FROM pg_roles WHERE pg_has_role(current_user, oid, 'MEMBER')),
ns AS (SELECT oid FROM pg_namespace WHERE nspname NOT LIKE 'pg\\_%' AND nspname <> 'information_schema')
SELECT
  EXISTS (SELECT 1 FROM me WHERE rolsuper OR rolcreatedb OR rolcreaterole) AS admin,
  EXISTS (SELECT 1 FROM me WHERE has_database_privilege(me.oid, current_database(), 'CREATE')) AS create_schema,
  EXISTS (SELECT 1 FROM me, ns WHERE has_schema_privilege(me.oid, ns.oid, 'CREATE')) AS create_table,
  EXISTS (SELECT 1 FROM me, pg_class t JOIN ns ON ns.oid = t.relnamespace WHERE t.relkind IN ('r', 'p', 'v', 'm', 'f')
          AND (has_table_privilege(me.oid, t.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
               OR has_any_column_privilege(me.oid, t.oid, 'INSERT, UPDATE') OR t.relowner = me.oid)) AS write_rows
"""


def _check(c: sa.Connection) -> None:
    held = [name for name, on in c.execute(sa.text(_POWERS)).one()._mapping.items() if on]
    if held:
        raise PermissionError(f"the source account is not read-only: it has {', '.join(held)}")


def assert_read_only(database_url: str) -> None:
    with engine(database_url).connect() as c:
        _check(c)


def connect(database_url: str) -> sa.Connection:
    c = engine(database_url).connect()
    try:
        _check(c)
        c.rollback()
        return c.execution_options(postgresql_readonly=True)
    except BaseException:
        c.close()
        raise
