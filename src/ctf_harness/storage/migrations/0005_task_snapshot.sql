-- The registered task keeps its own public snapshot: the execution follows the
-- registration, not whatever the source file says today.
ALTER TABLE tasks ADD COLUMN public_snapshot TEXT NOT NULL DEFAULT '';
