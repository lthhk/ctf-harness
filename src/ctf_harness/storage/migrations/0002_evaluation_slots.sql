-- Evaluation plan slots: the batch keeps every planned attempt, even when one fails to start.
CREATE TABLE IF NOT EXISTS evaluation_slots (
    batch_id TEXT NOT NULL REFERENCES evaluation_batches(batch_id),
    slot_id TEXT NOT NULL,
    task_id TEXT,
    task_version TEXT,
    attempt_index INTEGER NOT NULL DEFAULT 0,
    planned_config_digest TEXT,
    slot_status TEXT NOT NULL DEFAULT 'planned',
    run_id TEXT,
    started_at TEXT,
    finished_at TEXT,
    error_reason TEXT,
    replacement_for TEXT,
    PRIMARY KEY (batch_id, slot_id)
);

CREATE INDEX IF NOT EXISTS idx_evaluation_slots_batch
    ON evaluation_slots(batch_id, slot_status);
