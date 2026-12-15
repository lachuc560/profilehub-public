-- Lifecycle tables (CLOUD_SYNC_DESIGN §4.2-§5.6, REVIEW_ROUND2 A-01/A-02).
-- Used by the S1.3/S1.6 spikes through profilehub.coordinator; the product
-- routes stay closed until M2 opens. Snapshot *content* (ADR-003) is only a
-- `format` string here, so this schema does not depend on that review.

CREATE TABLE worker (
    id              text PRIMARY KEY,
    worker_class    text NOT NULL,
    arch            text NOT NULL,
    boot_id         text NOT NULL,
    capacity_slots  integer NOT NULL DEFAULT 4,
    last_seen_at    timestamptz NOT NULL DEFAULT now(),
    reconciled_at   timestamptz,
    state           text NOT NULL DEFAULT 'online' CHECK (state IN ('online', 'unreachable', 'draining'))
);

CREATE TABLE runtime (
    id                 uuid PRIMARY KEY,
    profile_id         uuid NOT NULL REFERENCES browser_profile(id),
    worker_id          text NOT NULL REFERENCES worker(id),
    worker_boot_id     text NOT NULL,
    fencing_token      bigint NOT NULL,
    state              text NOT NULL CHECK (state IN ('starting', 'running', 'closing', 'fenced', 'stopped', 'unknown')),
    base_session_rev   integer,
    started_at         timestamptz NOT NULL DEFAULT now(),
    stop_reason        text,
    stop_confirmed_at  timestamptz,
    stop_evidence      jsonb
);
-- At most one runtime per profile without a stop proof.
CREATE UNIQUE INDEX runtime_unconfirmed_uniq ON runtime (profile_id) WHERE stop_confirmed_at IS NULL;

CREATE TABLE checkpoint_operation (
    operation_id         uuid PRIMARY KEY,
    profile_id           uuid NOT NULL REFERENCES browser_profile(id),
    kind                 text NOT NULL CHECK (kind IN ('initial', 'checkpoint', 'close', 'import', 'restore', 'recovery')),
    source_operation_id  uuid REFERENCES checkpoint_operation(operation_id),
    runtime_id           uuid REFERENCES runtime(id),
    worker_boot_id       text,
    fencing_token        bigint NOT NULL,
    snapshot_id          uuid,
    expected_base_rev    integer,
    state                text NOT NULL DEFAULT 'pending'
                             CHECK (state IN ('pending', 'committed', 'resolved_already_committed', 'orphaned', 'abandoned')),
    created_at           timestamptz NOT NULL DEFAULT now(),
    finished_at          timestamptz,
    CHECK (kind <> 'recovery' OR source_operation_id IS NOT NULL),
    CHECK (kind IN ('initial', 'import', 'restore', 'recovery') OR runtime_id IS NOT NULL)
);

CREATE TABLE session_snapshot (
    snapshot_id          uuid PRIMARY KEY,
    operation_id         uuid NOT NULL REFERENCES checkpoint_operation(operation_id),
    profile_id           uuid NOT NULL REFERENCES browser_profile(id),
    runtime_id           uuid REFERENCES runtime(id),
    fencing_token        bigint NOT NULL,
    expected_base_rev    integer,
    kind                 text NOT NULL,
    format               text NOT NULL,
    engine               text NOT NULL,
    engine_build_id      text NOT NULL,
    object_key           text,
    envelope             jsonb NOT NULL DEFAULT '{}'::jsonb,
    ciphertext_sha256    text,
    size                 bigint,
    identity_version     integer,
    status               text NOT NULL DEFAULT 'uploading'
                             CHECK (status IN ('uploading', 'uploaded', 'committed', 'orphan', 'quarantined')),
    created_at           timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE session_revision (
    profile_id    uuid NOT NULL REFERENCES browser_profile(id),
    rev           integer NOT NULL CHECK (rev >= 0),
    snapshot_id   uuid NOT NULL REFERENCES session_snapshot(snapshot_id),
    operation_id  uuid NOT NULL UNIQUE REFERENCES checkpoint_operation(operation_id),
    kind          text NOT NULL,
    committed_at  timestamptz NOT NULL DEFAULT now(),
    committed_by  text,
    PRIMARY KEY (profile_id, rev)
);

CREATE TABLE profile_lease (
    profile_id              uuid PRIMARY KEY REFERENCES browser_profile(id),
    lease_kind              text NOT NULL CHECK (lease_kind IN ('runtime', 'maintenance')),
    fencing_token           bigint NOT NULL,
    runtime_id              uuid REFERENCES runtime(id),
    worker_id               text REFERENCES worker(id),
    worker_boot_id          text,
    operation_id            uuid REFERENCES checkpoint_operation(operation_id),
    purpose                 text CHECK (purpose IN ('initial', 'import', 'restore', 'recovery')),
    state                   text NOT NULL CHECK (state IN ('starting', 'active', 'closing', 'held', 'expired')),
    renew_sequence          bigint NOT NULL DEFAULT 0,
    renewed_at              timestamptz NOT NULL DEFAULT now(),
    expires_at              timestamptz NOT NULL,
    start_revoked_at        timestamptz,
    control_state           text NOT NULL DEFAULT 'unassigned' CHECK (control_state IN ('held', 'switching', 'unassigned')),
    control_holder_id       uuid REFERENCES operator(id),
    control_epoch           bigint NOT NULL DEFAULT 0,
    base_session_rev        integer,
    CHECK (lease_kind <> 'runtime' OR (runtime_id IS NOT NULL AND worker_boot_id IS NOT NULL AND purpose IS NULL)),
    CHECK (lease_kind <> 'maintenance' OR (operation_id IS NOT NULL AND runtime_id IS NULL AND purpose IS NOT NULL)),
    CHECK (lease_kind <> 'runtime' OR state IN ('starting', 'active', 'closing', 'expired')),
    CHECK (lease_kind <> 'maintenance' OR state IN ('held', 'expired'))
);
