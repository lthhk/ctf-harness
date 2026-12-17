-- Ingest method and evaluation scope are separate from the execution origin.
-- A replayed run is not a live execution, and a run may be judged on its
-- transcript instead of a submitted candidate.
ALTER TABLE runs ADD COLUMN ingest_method TEXT NOT NULL DEFAULT 'native';
ALTER TABLE runs ADD COLUMN evaluation_scope TEXT NOT NULL DEFAULT 'full';

CREATE INDEX IF NOT EXISTS idx_runs_ingest_method ON runs(ingest_method, execution_origin);
