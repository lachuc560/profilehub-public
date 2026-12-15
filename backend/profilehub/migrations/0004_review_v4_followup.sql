-- REVIEW_V4_FOLLOWUP (2026-10-10): data resolution per runtime, one immutable
-- artifact per operation, maintenance re-acquire, agent instance.

-- An agent restart on the same boot must reconcile again before any start.
ALTER TABLE worker ADD COLUMN agent_instance text;

-- Process state (runtime.state / stop proof) and data state are separate.
-- A profile is Ready only when no stopped runtime is left 'dirty':
--   never_started   - stop proof shows the container was never created
--   final_committed - the runtime's final clean full (close + receipt) committed
--   accepted_loss   - an admin accepted the last committed head (audited by the caller)
ALTER TABLE runtime ADD COLUMN data_state text NOT NULL DEFAULT 'unstarted'
    CHECK (data_state IN ('unstarted', 'dirty', 'never_started', 'final_committed', 'accepted_loss'));
ALTER TABLE runtime ADD COLUMN data_resolved_at timestamptz;
ALTER TABLE runtime ADD COLUMN data_resolution jsonb;

ALTER TABLE checkpoint_operation DROP CONSTRAINT checkpoint_operation_state_check;
ALTER TABLE checkpoint_operation ADD CONSTRAINT checkpoint_operation_state_check
    CHECK (state IN ('pending', 'committed', 'resolved_already_committed', 'orphaned', 'abandoned', 'superseded'));

-- One snapshot per data operation; the clean-close receipt travels with it.
ALTER TABLE session_snapshot ADD COLUMN receipt jsonb;
ALTER TABLE session_snapshot ADD COLUMN base_full_rev integer;
ALTER TABLE session_snapshot ADD CONSTRAINT session_snapshot_one_per_operation UNIQUE (operation_id);
-- An overlay names the full revision it applies on; that base can never be
-- deleted (GC) while the overlay exists.
ALTER TABLE session_snapshot ADD CONSTRAINT session_snapshot_base_full_fk
    FOREIGN KEY (profile_id, base_full_rev) REFERENCES session_revision (profile_id, rev);

-- A finished operation never changes; its snapshot binding is set once.
CREATE FUNCTION checkpoint_operation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.state <> 'pending' THEN
        RAISE EXCEPTION 'operation % is %, immutable', OLD.operation_id, OLD.state USING ERRCODE = 'check_violation';
    END IF;
    IF OLD.snapshot_id IS NOT NULL AND NEW.snapshot_id IS DISTINCT FROM OLD.snapshot_id THEN
        RAISE EXCEPTION 'operation % already bound to snapshot %', OLD.operation_id, OLD.snapshot_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.kind <> OLD.kind OR NEW.profile_id <> OLD.profile_id OR NEW.fencing_token <> OLD.fencing_token
       OR NEW.expected_base_rev IS DISTINCT FROM OLD.expected_base_rev
       OR NEW.source_operation_id IS DISTINCT FROM OLD.source_operation_id
       OR NEW.runtime_id IS DISTINCT FROM OLD.runtime_id OR NEW.worker_boot_id IS DISTINCT FROM OLD.worker_boot_id THEN
        RAISE EXCEPTION 'operation % identity is immutable', OLD.operation_id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER checkpoint_operation_guard BEFORE UPDATE ON checkpoint_operation
    FOR EACH ROW EXECUTE FUNCTION checkpoint_operation_guard();

-- Snapshot content and metadata are immutable; status only moves forward.
CREATE FUNCTION session_snapshot_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.operation_id <> OLD.operation_id OR NEW.profile_id <> OLD.profile_id
       OR NEW.ciphertext_sha256 IS DISTINCT FROM OLD.ciphertext_sha256 OR NEW.size IS DISTINCT FROM OLD.size
       OR NEW.format <> OLD.format OR NEW.engine <> OLD.engine OR NEW.engine_build_id <> OLD.engine_build_id
       OR NEW.envelope <> OLD.envelope OR NEW.kind <> OLD.kind OR NEW.receipt IS DISTINCT FROM OLD.receipt
       OR NEW.base_full_rev IS DISTINCT FROM OLD.base_full_rev
       OR (OLD.object_key IS NOT NULL AND NEW.object_key IS DISTINCT FROM OLD.object_key) THEN
        RAISE EXCEPTION 'snapshot % is immutable', OLD.snapshot_id USING ERRCODE = 'check_violation';
    END IF;
    IF NEW.status <> OLD.status AND NOT (
           (OLD.status = 'quarantined' AND NEW.status IN ('uploaded', 'orphan'))
        OR (OLD.status = 'uploading' AND NEW.status IN ('quarantined', 'uploaded', 'orphan'))
        OR (OLD.status = 'uploaded' AND NEW.status IN ('committed', 'orphan'))) THEN
        RAISE EXCEPTION 'snapshot % cannot go from % to %', OLD.snapshot_id, OLD.status, NEW.status
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER session_snapshot_guard BEFORE UPDATE ON session_snapshot
    FOR EACH ROW EXECUTE FUNCTION session_snapshot_guard();
