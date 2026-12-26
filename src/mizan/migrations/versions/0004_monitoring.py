"""The monitoring result of each scoring run (MLO-03)."""

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

TABLES = """
CREATE TABLE monitoring (
  run_id bigint PRIMARY KEY REFERENCES scoring_run,
  result jsonb NOT NULL,
  checked_at timestamptz NOT NULL DEFAULT now()
);
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(TABLES)


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")
