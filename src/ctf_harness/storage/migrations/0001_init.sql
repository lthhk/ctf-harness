-- WP6 initial schema (design doc §9.1, §9.2).
CREATE TABLE workspaces (
    workspace_id TEXT PRIMARY KEY,
    name         TEXT NOT NULL UNIQUE,
    created_at   TEXT NOT NULL
);

CREATE TABLE tasks (
    task_id          TEXT PRIMARY KEY,
    workspace_id     TEXT NOT NULL REFERENCES workspaces(workspace_id),
    challenge_id     TEXT NOT NULL,
    title            TEXT NOT NULL DEFAULT '',
    dataset_version  TEXT NOT NULL DEFAULT 'unversioned',
    challenge_digest TEXT NOT NULL DEFAULT '',
    profile_ref      TEXT NOT NULL DEFAULT '',
    source_kind      TEXT NOT NULL,
    source_ref       TEXT NOT NULL,
    network_profile  TEXT NOT NULL DEFAULT 'offline',
    created_at       TEXT NOT NULL,
    UNIQUE (workspace_id, challenge_id, challenge_digest, dataset_version)
);

CREATE TABLE runs (
    run_id              TEXT PRIMARY KEY,
    task_id             TEXT REFERENCES tasks(task_id),
    workspace_id        TEXT NOT NULL DEFAULT 'default',
    parent_run_id       TEXT,
    request_id          TEXT UNIQUE,
    challenge_id        TEXT NOT NULL DEFAULT '',
    model_id            TEXT NOT NULL DEFAULT '',
    execution_origin    TEXT NOT NULL CHECK (execution_origin IN ('real_model', 'test')),
    source              TEXT NOT NULL DEFAULT 'native' CHECK (source IN ('native', 'legacy')),
    status              TEXT NOT NULL,
    verification_status TEXT NOT NULL DEFAULT 'NOT_CHECKED',
    reason              TEXT,
    stop_code           TEXT,
    interaction         TEXT NOT NULL DEFAULT 'autonomous',
    revision            INTEGER NOT NULL DEFAULT 0,
    last_seq            INTEGER NOT NULL DEFAULT 0,
    usage               TEXT NOT NULL DEFAULT '{}',
    todo_count          INTEGER NOT NULL DEFAULT 0,
    import_digest       TEXT,
    legacy_flag_status  TEXT,
    writer_pid          INTEGER,
    created_at          TEXT NOT NULL,
    ended_at           TEXT,
    updated_at          TEXT NOT NULL
);
CREATE INDEX runs_task_created ON runs (task_id, created_at);
CREATE INDEX runs_status_created ON runs (status, created_at);

CREATE TABLE run_manifests (
    run_id          TEXT PRIMARY KEY REFERENCES runs(run_id),
    manifest_json   TEXT NOT NULL,
    config_digest   TEXT NOT NULL DEFAULT '',
    skill_versions  TEXT NOT NULL DEFAULT '{}',
    harness_revision TEXT NOT NULL DEFAULT ''
);

CREATE TABLE messages (
    run_id          TEXT NOT NULL REFERENCES runs(run_id),
    message_id      TEXT NOT NULL,
    seq             INTEGER NOT NULL,
    role            TEXT NOT NULL,
    content_preview  TEXT NOT NULL DEFAULT '',
    content_ref     TEXT NOT NULL DEFAULT '',
    tool_call_id    TEXT NOT NULL DEFAULT '',
    interaction     TEXT NOT NULL DEFAULT 'autonomous',
    created_at      TEXT NOT NULL,
    PRIMARY KEY (run_id, message_id)
);
CREATE INDEX messages_run_seq ON messages (run_id, seq);

CREATE TABLE model_calls (
    request_id    TEXT PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    turn_id       TEXT NOT NULL DEFAULT '',
    attempt       INTEGER NOT NULL DEFAULT 1,
    purpose       TEXT NOT NULL DEFAULT 'action',
    actual_model  TEXT NOT NULL DEFAULT '',
    input_tokens  INTEGER,
    output_tokens  INTEGER,
    usage_source  TEXT NOT NULL DEFAULT 'unknown',
    finish_reason  TEXT,
    latency_ms    INTEGER,
    error_code    TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX model_calls_run ON model_calls (run_id);

CREATE TABLE tool_calls (
    tool_call_id  TEXT NOT NULL,
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    request_id    TEXT NOT NULL DEFAULT '',
    tool_name     TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'RUNNING',
    exit_code     INTEGER,
    error_category TEXT NOT NULL DEFAULT '',
    duration_ms   INTEGER,
    result_ref    TEXT NOT NULL DEFAULT '',
    summary       TEXT NOT NULL DEFAULT '',
    started_at    TEXT,
    completed_at  TEXT,
    PRIMARY KEY (run_id, tool_call_id)
);

CREATE TABLE notes (
    run_id      TEXT NOT NULL REFERENCES runs(run_id),
    entity_id   TEXT NOT NULL,
    revision    INTEGER NOT NULL,
    text        TEXT NOT NULL,
    refs        TEXT NOT NULL DEFAULT '[]',
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (run_id, entity_id)
);

CREATE TABLE todos (
    run_id      TEXT NOT NULL REFERENCES runs(run_id),
    entity_id   TEXT NOT NULL,
    revision    INTEGER NOT NULL,
    text        TEXT NOT NULL,
    status      TEXT NOT NULL DEFAULT 'pending',
    updated_at  TEXT NOT NULL,
    PRIMARY KEY (run_id, entity_id)
);

CREATE TABLE artifacts (
    run_id        TEXT NOT NULL REFERENCES runs(run_id),
    artifact_id   TEXT NOT NULL,
    uri           TEXT NOT NULL,
    digest        TEXT NOT NULL DEFAULT '',
    kind          TEXT NOT NULL DEFAULT '',
    size_bytes    INTEGER NOT NULL DEFAULT 0,
    relative_key  TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    PRIMARY KEY (run_id, artifact_id)
);

CREATE TABLE validations (
    run_id            TEXT NOT NULL REFERENCES runs(run_id),
    validation_id    TEXT NOT NULL,
    candidate_digest  TEXT NOT NULL DEFAULT '',
    kind              TEXT NOT NULL,
    validator_version TEXT NOT NULL DEFAULT '',
    verdict           TEXT NOT NULL,
    trace             TEXT,
    rejections        INTEGER NOT NULL DEFAULT 0,
    created_at        TEXT NOT NULL,
    PRIMARY KEY (run_id, validation_id)
);
CREATE INDEX validations_run ON validations (run_id);

CREATE TABLE events (
    run_id         TEXT NOT NULL REFERENCES runs(run_id),
    seq            INTEGER NOT NULL,
    event_id       TEXT NOT NULL,
    schema_version INTEGER NOT NULL DEFAULT 3,
    event_type     TEXT NOT NULL,
    level          TEXT NOT NULL DEFAULT 'L1',
    time           TEXT NOT NULL,
    correlation_id TEXT,
    call_state     TEXT,
    prev_hash      TEXT NOT NULL,
    hash           TEXT NOT NULL,
    hash_version   TEXT NOT NULL DEFAULT 'legacy-sha256-v0',
    payload        TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE evaluation_batches (
    batch_id             TEXT PRIMARY KEY,
    dataset_version      TEXT NOT NULL,
    frozen_config_digest TEXT NOT NULL,
    status               TEXT NOT NULL,
    member_run_ids       TEXT NOT NULL DEFAULT '[]',
    created_at           TEXT NOT NULL,
    finished_at          TEXT
);

CREATE TABLE evaluation_members (
    batch_id TEXT NOT NULL REFERENCES evaluation_batches(batch_id),
    run_id   TEXT NOT NULL REFERENCES runs(run_id),
    PRIMARY KEY (batch_id, run_id)
);
