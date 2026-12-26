"""A seal on every audit event, so that a change in the database shows (SEC-05)."""

from alembic import op

from mizan import trail

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    c = op.get_bind()
    c.exec_driver_sql("""
CREATE TABLE audit_head (
  one_row boolean PRIMARY KEY DEFAULT true CHECK (one_row),
  last_id bigint NOT NULL,
  last_mac text NOT NULL,
  mac text NOT NULL,
  key_mark text NOT NULL
);
LOCK TABLE audit_event IN ACCESS EXCLUSIVE MODE;
ALTER TABLE audit_event ALTER COLUMN id DROP IDENTITY;
ALTER TABLE audit_event ADD COLUMN mac text;
ALTER TABLE audit_event DISABLE TRIGGER audit_event_append_only;
""")
    trail.seal_existing(c)
    c.exec_driver_sql("""
ALTER TABLE audit_event ALTER COLUMN mac SET NOT NULL;
ALTER TABLE audit_event ENABLE TRIGGER audit_event_append_only;
""")


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")
