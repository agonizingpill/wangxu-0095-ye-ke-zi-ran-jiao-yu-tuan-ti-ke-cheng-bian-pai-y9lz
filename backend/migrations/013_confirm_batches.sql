CREATE TABLE wild_capacity_revisions (
    session_day date PRIMARY KEY,
    revision bigint NOT NULL DEFAULT 0
);

CREATE TABLE wild_confirm_batches (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    session_day date NOT NULL,
    state text NOT NULL DEFAULT 'confirmed'
        CHECK (state IN ('confirmed','superseded')),
    revision_after bigint NOT NULL,
    requested_by bigint REFERENCES users(id),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX wild_one_confirmed_batch_per_day
    ON wild_confirm_batches(session_day) WHERE state='confirmed';
CREATE INDEX wild_confirm_batches_day ON wild_confirm_batches(session_day, id DESC);

CREATE TABLE wild_confirm_entries (
    batch_id bigint NOT NULL REFERENCES wild_confirm_batches(id),
    cohort_code text NOT NULL REFERENCES wild_cohorts(code),
    outcome text NOT NULL CHECK (outcome IN ('accepted','rejected')),
    plan_id bigint REFERENCES wild_plans(id),
    blocked jsonb,
    PRIMARY KEY (batch_id, cohort_code),
    CHECK ((outcome='accepted') = (plan_id IS NOT NULL)),
    CHECK ((outcome='rejected') = (blocked IS NOT NULL))
);
CREATE INDEX wild_confirm_entries_cohort ON wild_confirm_entries(cohort_code, batch_id DESC);
