CREATE TABLE IF NOT EXISTS planner_private.crisis_change_audit (
    audit_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    scenario_id text NOT NULL,
    draft_id text NOT NULL
        REFERENCES planner_private.draft(draft_id) ON DELETE RESTRICT,
    baseline_session_id bigint NOT NULL
        REFERENCES public.context(session_id) ON DELETE RESTRICT,
    -- The id is reserved before the background Finance stage inserts context.
    after_session_id bigint,
    contract_id text NOT NULL
        REFERENCES public.contract(contract_id) ON DELETE RESTRICT,
    change_id text NOT NULL,
    crisis_field text NOT NULL,
    business_field text NOT NULL,
    target_table text NOT NULL,
    target_record_id text NOT NULL,
    target_column text NOT NULL,
    operation text NOT NULL,
    unit text,
    requested_value jsonb NOT NULL,
    before_value jsonb,
    after_value jsonb,
    source_text text NOT NULL,
    parse_confidence double precision NOT NULL
        CHECK (parse_confidence BETWEEN 0 AND 1),
    baseline_hash text NOT NULL,
    execution_status text NOT NULL
        CHECK (execution_status IN ('RUNNING', 'COMPLETE', 'FAILED')),
    error_message text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (
        scenario_id, change_id, target_table, target_record_id, target_column
    )
);

CREATE INDEX IF NOT EXISTS crisis_change_audit_scenario_idx
    ON planner_private.crisis_change_audit (scenario_id, audit_id);

CREATE INDEX IF NOT EXISTS crisis_change_audit_sessions_idx
    ON planner_private.crisis_change_audit (
        baseline_session_id, after_session_id
    );

ALTER TABLE planner_private.crisis_change_audit ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON planner_private.crisis_change_audit FROM PUBLIC;
GRANT SELECT, INSERT, UPDATE ON planner_private.crisis_change_audit TO postgres;
GRANT USAGE, SELECT ON SEQUENCE
    planner_private.crisis_change_audit_audit_id_seq TO postgres;
