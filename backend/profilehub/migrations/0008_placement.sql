-- M2-2 (2026-10-10): placement, per-operator quota and the open queue.

-- Who asked for the runtime: the holder shown to the team, counted in their quota.
ALTER TABLE runtime ADD COLUMN requested_by uuid REFERENCES operator(id);

-- Readiness per (engine build, worker class) (ADR-002/004). Production places
-- a profile only where its build is `qualified` on that worker class; DEV may
-- run experimental builds (PROFILEHUB_ALLOW_EXPERIMENTAL_ENGINES).
CREATE TABLE engine_qualification (
    engine_build_id text NOT NULL REFERENCES engine_build(id),
    worker_class    text NOT NULL,
    readiness       text NOT NULL CHECK (readiness IN ('experimental', 'dev_verified', 'qualified')),
    evidence        text NOT NULL DEFAULT '',
    updated_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (engine_build_id, worker_class)
);

-- "Đang chờ slot": an open request waits here until a compatible worker has a
-- free slot. One queued request per profile.
CREATE TABLE runtime_request (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id    uuid NOT NULL REFERENCES workspace(id),
    profile_id      uuid NOT NULL REFERENCES browser_profile(id),
    operator_id     uuid NOT NULL REFERENCES operator(id),
    state           text NOT NULL DEFAULT 'queued' CHECK (state IN ('queued', 'placed', 'cancelled', 'failed')),
    runtime_id      uuid REFERENCES runtime(id),
    worker_id       text REFERENCES worker(id),
    reason          text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    finished_at     timestamptz,
    CHECK (state <> 'placed' OR runtime_id IS NOT NULL)
);
CREATE UNIQUE INDEX runtime_request_queued_uniq ON runtime_request (profile_id) WHERE state = 'queued';
CREATE INDEX runtime_request_queue ON runtime_request (created_at) WHERE state = 'queued';
