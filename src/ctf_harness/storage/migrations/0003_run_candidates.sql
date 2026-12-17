-- Candidate records and the flag status of a run.
ALTER TABLE runs ADD COLUMN flag_status TEXT NOT NULL DEFAULT 'candidate';
ALTER TABLE runs ADD COLUMN final_answer TEXT;

CREATE TABLE IF NOT EXISTS run_candidates (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    candidate_id TEXT NOT NULL,
    candidate_hash TEXT NOT NULL,
    candidate_value TEXT NOT NULL DEFAULT '',
    origin TEXT NOT NULL DEFAULT 'model_proposed',
    format_verdict TEXT NOT NULL DEFAULT 'invalid',
    evidence_verdict TEXT NOT NULL DEFAULT 'unknown',
    independent_verdict TEXT NOT NULL DEFAULT 'unavailable',
    first_seen_attempt_id TEXT,
    first_seen_artifact_ref TEXT,
    derivation_ref TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY (run_id, candidate_id)
);

CREATE INDEX IF NOT EXISTS idx_run_candidates_run ON run_candidates(run_id);
