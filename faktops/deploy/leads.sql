CREATE TABLE IF NOT EXISTS leads (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    created_at timestamptz NOT NULL DEFAULT now(),
    payload jsonb NOT NULL,
    emailed_at timestamptz,
    next_email_attempt_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS leads_pending_email_idx
    ON leads (next_email_attempt_at, id) WHERE emailed_at IS NULL;
