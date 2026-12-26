"""The review limit set by the credit-risk lead (REV-05)."""

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES = """
-- The newest row counts; earlier limits are kept.
CREATE TABLE review_capacity (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  capacity int NOT NULL CHECK (capacity > 0),
  username text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER review_capacity_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON review_capacity
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(TABLES)


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")
