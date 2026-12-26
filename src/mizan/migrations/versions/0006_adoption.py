"""Which loans each weekly list held, and the lender's signed targets (RPT-04)."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

TABLES = """
CREATE TABLE list_made (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  run_id bigint NOT NULL REFERENCES scoring_run,
  made_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  baseline boolean NOT NULL DEFAULT false
);
CREATE TABLE listed (
  list_id bigint NOT NULL REFERENCES list_made,
  loan_id text NOT NULL,
  district text NOT NULL,
  PRIMARY KEY (list_id, loan_id)
);
-- The newest row counts; earlier targets are kept.
CREATE TABLE adoption_target (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  reviewed float8 NOT NULL CHECK (reviewed > 0 AND reviewed <= 1),
  acted float8 NOT NULL CHECK (acted > 0 AND acted <= 1),
  signed_by text NOT NULL,
  signed_on date NOT NULL,
  username text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TRIGGER adoption_target_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON adoption_target
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();

-- What is flagged on the list on screen now was shown before counting began.
WITH newest AS (
  SELECT id, batch_id FROM scoring_run ORDER BY as_of DESC, chosen_at DESC, id DESC LIMIT 1
), made AS (
  INSERT INTO list_made (run_id, baseline) SELECT id, true FROM newest RETURNING id
)
INSERT INTO listed (list_id, loan_id, district)
SELECT made.id, s.loan_id, l.district
FROM made, newest JOIN loan_score s ON s.run_id = newest.id AND s.flagged
JOIN loan l ON l.batch_id = newest.batch_id AND l.loan_id = s.loan_id;
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(TABLES)


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead")
