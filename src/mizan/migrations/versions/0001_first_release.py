"""First release: imports, scores, reasons, reviews, users, jobs and audit."""

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

TABLES = """
CREATE TABLE app_user (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  username text NOT NULL UNIQUE,
  password_hash text NOT NULL,
  role text NOT NULL CHECK (role IN ('officer', 'risk_lead', 'auditor', 'admin')),
  districts text[] NOT NULL DEFAULT '{}',
  active boolean NOT NULL DEFAULT true,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE app_session (
  token_hash text PRIMARY KEY,
  user_id bigint NOT NULL REFERENCES app_user ON DELETE CASCADE,
  created_at timestamptz NOT NULL DEFAULT now(),
  last_seen timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
-- Kept by name, not by user, so an unknown name behaves exactly like a real one.
CREATE TABLE login_failure (
  username text PRIMARY KEY,
  failures int NOT NULL,
  last_at timestamptz NOT NULL DEFAULT now(),
  locked_until timestamptz
);

CREATE TABLE import_batch (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  fingerprint text NOT NULL,
  status text NOT NULL CHECK (status IN ('accepted', 'rejected')),
  is_current boolean NOT NULL DEFAULT false,
  created_at timestamptz NOT NULL DEFAULT now(),
  created_by text NOT NULL,
  rows_total bigint NOT NULL,
  rows_defective bigint NOT NULL,
  report jsonb NOT NULL,
  CHECK (NOT is_current OR status = 'accepted'),
  UNIQUE (fingerprint, status)
);
CREATE UNIQUE INDEX import_batch_one_current ON import_batch (is_current) WHERE is_current;

CREATE TABLE loan (
  batch_id bigint NOT NULL REFERENCES import_batch,
  loan_id text NOT NULL,
  borrower_id text NOT NULL,
  sector text NOT NULL,
  district text NOT NULL,
  product text NOT NULL,
  disbursed_at date NOT NULL,
  principal double precision NOT NULL,
  currency text NOT NULL,
  frequency_months int NOT NULL,
  instalment_count int NOT NULL,
  PRIMARY KEY (batch_id, loan_id)
);
CREATE TABLE instalment (
  batch_id bigint NOT NULL,
  loan_id text NOT NULL,
  instalment_no int NOT NULL,
  due_date date NOT NULL,
  amount_due double precision NOT NULL,
  PRIMARY KEY (batch_id, loan_id, instalment_no),
  FOREIGN KEY (batch_id, loan_id) REFERENCES loan
);
CREATE TABLE payment (
  batch_id bigint NOT NULL,
  loan_id text NOT NULL,
  instalment_no int NOT NULL,
  paid_at date NOT NULL,
  recorded_at date NOT NULL,
  amount double precision NOT NULL,
  FOREIGN KEY (batch_id, loan_id, instalment_no) REFERENCES instalment
);
CREATE INDEX payment_loan ON payment (batch_id, loan_id);
CREATE TABLE loan_event (
  batch_id bigint NOT NULL,
  loan_id text NOT NULL,
  event_type text NOT NULL,
  event_date date NOT NULL,
  FOREIGN KEY (batch_id, loan_id) REFERENCES loan
);
CREATE INDEX loan_event_loan ON loan_event (batch_id, loan_id);
CREATE TABLE watchlist_entry (
  batch_id bigint NOT NULL,
  loan_id text NOT NULL,
  entered_at date NOT NULL,
  FOREIGN KEY (batch_id, loan_id) REFERENCES loan
);
CREATE INDEX watchlist_entry_loan ON watchlist_entry (batch_id, loan_id);
-- How many of a loan's rows were defective and left out; its figures may be wrong.
CREATE TABLE set_aside (
  batch_id bigint NOT NULL,
  loan_id text NOT NULL,
  records int NOT NULL,
  PRIMARY KEY (batch_id, loan_id),
  FOREIGN KEY (batch_id, loan_id) REFERENCES loan
);

CREATE TABLE model_version (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL,
  status text NOT NULL DEFAULT 'candidate' CHECK (status IN ('candidate', 'active', 'retired')),
  sha256 text NOT NULL UNIQUE,
  meta jsonb NOT NULL,
  body bytea NOT NULL,
  run_record jsonb NOT NULL,
  report jsonb,
  created_at timestamptz NOT NULL DEFAULT now(),
  approved_by text,
  approved_at timestamptz,
  previous_id bigint REFERENCES model_version,
  CHECK (status = 'candidate' OR approved_by IS NOT NULL)
);
CREATE UNIQUE INDEX model_version_one_active ON model_version (status) WHERE status = 'active';

CREATE TABLE scoring_run (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  batch_id bigint NOT NULL REFERENCES import_batch,
  model_version_id bigint NOT NULL REFERENCES model_version,
  as_of date NOT NULL,
  run_record jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  -- The run last asked for is the one shown, so scoring again after a rollback brings the earlier run back.
  chosen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
  UNIQUE (batch_id, model_version_id, as_of)
);
CREATE INDEX scoring_run_as_of ON scoring_run (as_of, chosen_at);
CREATE TABLE loan_score (
  run_id bigint NOT NULL REFERENCES scoring_run,
  loan_id text NOT NULL,
  status text NOT NULL,
  score double precision NOT NULL,
  flagged boolean NOT NULL,
  outstanding double precision NOT NULL,
  PRIMARY KEY (run_id, loan_id)
);
CREATE INDEX loan_score_loan ON loan_score (loan_id);
CREATE TABLE reason (
  run_id bigint NOT NULL,
  loan_id text NOT NULL,
  position int NOT NULL,
  code text NOT NULL,
  sentence text NOT NULL,
  period text NOT NULL,
  evidence jsonb NOT NULL,
  PRIMARY KEY (run_id, loan_id, position),
  FOREIGN KEY (run_id, loan_id) REFERENCES loan_score
);

CREATE TABLE review_decision (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  loan_id text NOT NULL,
  run_id bigint NOT NULL REFERENCES scoring_run,
  decision text NOT NULL
    CHECK (decision IN ('keep_watching', 'contact_borrower', 'prepare_restructuring', 'not_a_concern')),
  note text NOT NULL,
  username text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  corrects_id bigint REFERENCES review_decision
);
CREATE INDEX review_decision_loan ON review_decision (loan_id, id);
CREATE TABLE audit_event (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  at timestamptz NOT NULL DEFAULT now(),
  actor text NOT NULL,
  action text NOT NULL,
  object text NOT NULL DEFAULT '',
  detail jsonb NOT NULL DEFAULT '{}'
);
CREATE TABLE job (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  kind text NOT NULL,
  payload jsonb NOT NULL,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'done', 'failed')),
  error text,
  created_at timestamptz NOT NULL DEFAULT now(),
  finished_at timestamptz
);

CREATE FUNCTION refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '% is append-only', TG_TABLE_NAME;
END $$;
CREATE TRIGGER review_decision_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON review_decision
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
CREATE TRIGGER audit_event_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit_event
  FOR EACH STATEMENT EXECUTE FUNCTION refuse_change();
"""


def upgrade() -> None:
    op.get_bind().exec_driver_sql(TABLES)


def downgrade() -> None:
    raise NotImplementedError("restore a backup instead; a downgrade would delete review history")
