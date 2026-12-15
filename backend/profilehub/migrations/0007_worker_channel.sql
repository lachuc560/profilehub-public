-- M2-1 (ADR-005, 2026-10-10): the worker channel.

-- A worker authenticates with a random token; only its SHA-256 is stored.
-- The worker id comes from the credential, never from what a client says.
CREATE TABLE worker_credential (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    worker_id       text NOT NULL,
    token_sha256    text NOT NULL UNIQUE CHECK (token_sha256 ~ '^[0-9a-f]{64}$'),
    created_at      timestamptz NOT NULL DEFAULT now(),
    created_by      uuid REFERENCES operator(id),
    revoked_at      timestamptz
);
CREATE INDEX worker_credential_live ON worker_credential (worker_id) WHERE revoked_at IS NULL;

-- What the worker reports about itself (placement checks engine image digests in M2-2).
ALTER TABLE worker ADD COLUMN image_digests jsonb NOT NULL DEFAULT '{}'::jsonb;

-- Commands for a worker, fetched by its long-poll. Delivery is not execution:
-- results come back through the coordinator calls themselves.
CREATE TABLE worker_command (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    worker_id       text NOT NULL REFERENCES worker(id),
    kind            text NOT NULL CHECK (kind IN ('start', 'stop', 'checkpoint')),
    runtime_id      uuid REFERENCES runtime(id),
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now(),
    delivered_at    timestamptz,
    acked_at        timestamptz,
    result          jsonb
);
CREATE INDEX worker_command_pending ON worker_command (worker_id, created_at) WHERE acked_at IS NULL;

-- One artifact per data operation, issued by the coordinator before the
-- worker seals: snapshot id, object key and the data key wrapped by the
-- master key (the worker gets the plain data key over the channel, never the
-- master key). Immutable once issued.
CREATE TABLE operation_artifact (
    operation_id    uuid PRIMARY KEY REFERENCES checkpoint_operation(operation_id),
    snapshot_id     uuid NOT NULL UNIQUE,
    object_key      text NOT NULL UNIQUE,
    envelope        jsonb NOT NULL,
    worker_id       text NOT NULL,
    issued_at       timestamptz NOT NULL DEFAULT now()
);
CREATE FUNCTION operation_artifact_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'artifact of operation % is immutable', OLD.operation_id USING ERRCODE = 'check_violation';
END $$;
CREATE TRIGGER operation_artifact_immutable BEFORE UPDATE OR DELETE ON operation_artifact
    FOR EACH ROW EXECUTE FUNCTION operation_artifact_immutable();
