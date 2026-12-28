"""Approved Amharic wording of the reasons (EXP-06)."""

from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TABLES = """
-- The newest row of a code counts; `amharic` is null when the wording was withdrawn.
CREATE TABLE reason_wording (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  code text NOT NULL,
  english text NOT NULL,
  amharic text,
  approved_by text,
  approved_on date,
  username text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  CHECK (amharic IS NULL OR (approved_by IS NOT NULL AND approved_on IS NOT NULL))
);
CREATE INDEX ON reason_wording (code, id DESC);
CREATE TRIGGER reason_wording_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON reason_wording
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(TABLES)


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")
