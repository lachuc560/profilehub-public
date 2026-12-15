-- M1 core schema: workspace, operators and sessions, groups and grants,
-- secrets, proxies, engine builds, profiles, identity versions, audit.
-- Lifecycle tables for M2 (lease, runtime, snapshot, revision, operation) come
-- in a later migration, after ADR-003 is reviewed; the profile row already
-- carries the lifecycle columns they need (CLOUD_SYNC_DESIGN §4.4).

CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE workspace (
    id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name        text NOT NULL,
    settings    jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- Secrets: AES-256-GCM envelope, DEK per secret wrapped by the master key.
-- AAD = workspace_id|secret_id|kind. The master key never enters the DB.
CREATE TABLE key_version (
    version     integer PRIMARY KEY,
    status      text NOT NULL CHECK (status IN ('active', 'retired')),
    created_at  timestamptz NOT NULL DEFAULT now(),
    retired_at  timestamptz
);

CREATE TABLE secret (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id          uuid NOT NULL REFERENCES workspace(id),
    kind                  text NOT NULL CHECK (kind IN (
                              'proxy_password', 'account_password', 'account_totp_seed',
                              'account_recovery', 'operator_totp_seed')),
    envelope_version      integer NOT NULL,
    wrapping_key_version  integer NOT NULL REFERENCES key_version(version),
    wrapped_dek           bytea NOT NULL,
    dek_nonce             bytea NOT NULL,
    nonce                 bytea NOT NULL,
    ciphertext            bytea NOT NULL,
    created_at            timestamptz NOT NULL DEFAULT now(),
    rotated_at            timestamptz
);

CREATE TABLE operator (
    id              uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id    uuid NOT NULL REFERENCES workspace(id),
    email           text NOT NULL,
    name            text NOT NULL,
    role            text NOT NULL CHECK (role IN ('admin', 'staff')),
    password_hash   text NOT NULL,
    totp_secret_id  uuid REFERENCES secret(id),
    mfa_enabled     boolean NOT NULL DEFAULT false,
    mfa_required    boolean NOT NULL DEFAULT false,
    mfa_last_step   bigint,  -- last accepted TOTP time step, against code replay
    auth_epoch      integer NOT NULL DEFAULT 0,
    max_runtimes    integer NOT NULL DEFAULT 5 CHECK (max_runtimes BETWEEN 0 AND 50),
    disabled_at     timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now(),
    CHECK (role <> 'admin' OR mfa_required)
);
CREATE UNIQUE INDEX operator_email_uniq ON operator (workspace_id, lower(email));

CREATE TABLE operator_session (
    id                   uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    operator_id          uuid NOT NULL REFERENCES operator(id),
    token_hash           bytea NOT NULL UNIQUE,
    csrf_hash            bytea NOT NULL,
    auth_epoch           integer NOT NULL,
    mfa_passed           boolean NOT NULL DEFAULT false,
    created_at           timestamptz NOT NULL DEFAULT now(),
    last_seen_at         timestamptz NOT NULL DEFAULT now(),
    idle_expires_at      timestamptz NOT NULL,
    absolute_expires_at  timestamptz NOT NULL,
    revoked_at           timestamptz,
    ip                   inet,
    user_agent           text
);
CREATE INDEX operator_session_operator ON operator_session (operator_id) WHERE revoked_at IS NULL;

CREATE TABLE profile_group (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspace(id),
    name          text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX profile_group_name_uniq ON profile_group (workspace_id, lower(name));

-- Builds an engine can run, and their readiness per worker class (ADR-004).
CREATE TABLE engine_build (
    id                     text PRIMARY KEY,
    engine                 text NOT NULL CHECK (engine IN ('camoufox', 'fingerprint_chromium')),
    browser_version        text NOT NULL,
    archive_sha256         jsonb NOT NULL,
    adapter_version        text NOT NULL,
    config_schema_version  integer NOT NULL,
    snapshot_format        text NOT NULL,
    readiness              text NOT NULL DEFAULT 'experimental'
                               CHECK (readiness IN ('experimental', 'dev_verified', 'qualified')),
    enabled_for_new        boolean NOT NULL DEFAULT true,
    notes                  text NOT NULL DEFAULT '',
    created_at             timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE proxy (
    id                  uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id        uuid NOT NULL REFERENCES workspace(id),
    label               text NOT NULL,
    protocol            text NOT NULL CHECK (protocol IN ('http', 'https', 'socks5')),
    host                text NOT NULL,
    port                integer NOT NULL CHECK (port BETWEEN 1 AND 65535),
    username            text,
    password_secret_id  uuid REFERENCES secret(id),
    exit_policy         text NOT NULL DEFAULT 'static_ip'
                            CHECK (exit_policy IN ('static_ip', 'country', 'sticky_unpinned')),
    expected_ip         inet,
    expected_country    text CHECK (expected_country IS NULL OR expected_country ~ '^[A-Z]{2}$'),
    note                text NOT NULL DEFAULT '',
    fixture             boolean NOT NULL DEFAULT false,
    created_by          uuid REFERENCES operator(id),
    created_at          timestamptz NOT NULL DEFAULT now(),
    updated_at          timestamptz NOT NULL DEFAULT now(),
    deleted_at          timestamptz
);
-- One live proxy row per endpoint+user: two rows for the same exit would let
-- two profiles share it despite the one-proxy-one-profile rule.
CREATE UNIQUE INDEX proxy_endpoint_uniq ON proxy
    (workspace_id, protocol, lower(host), port, coalesce(username, ''))
    WHERE deleted_at IS NULL;
CREATE INDEX proxy_label_trgm ON proxy USING gin (label gin_trgm_ops);

CREATE TABLE proxy_check (
    id           bigserial PRIMARY KEY,
    proxy_id     uuid NOT NULL REFERENCES proxy(id),
    via          text NOT NULL CHECK (via IN ('manual', 'preflight', 'browser')),
    ok           boolean NOT NULL,
    exit_ip      inet,
    country      text,
    timezone     text,
    latency_ms   integer,
    error_code   text,
    details      jsonb NOT NULL DEFAULT '{}'::jsonb,
    checked_by   uuid REFERENCES operator(id),
    checked_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX proxy_check_latest ON proxy_check (proxy_id, checked_at DESC);

CREATE TABLE browser_profile (
    id                       uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id             uuid NOT NULL REFERENCES workspace(id),
    name                     text NOT NULL CHECK (length(name) BETWEEN 1 AND 120),
    group_id                 uuid REFERENCES profile_group(id),
    tags                     text[] NOT NULL DEFAULT '{}',
    note                     text NOT NULL DEFAULT '',
    assignee_id              uuid REFERENCES operator(id),
    engine                   text NOT NULL CHECK (engine IN ('camoufox', 'fingerprint_chromium')),
    engine_build_id          text NOT NULL REFERENCES engine_build(id),
    target_os                text NOT NULL CHECK (target_os IN ('windows', 'macos', 'linux')),
    identity_request         jsonb NOT NULL,
    current_identity_version integer,
    proxy_id                 uuid REFERENCES proxy(id),
    lifecycle_state          text NOT NULL DEFAULT 'maintenance' CHECK (lifecycle_state IN (
                                 'maintenance', 'ready', 'starting', 'running', 'closing',
                                 'recovery_required', 'sync_error', 'conflict',
                                 'binding_conflict', 'runtime_incompatible')),
    pending_operation        text CHECK (pending_operation IN ('initial', 'import', 'restore', 'recovery')),
    state_reason             text,
    head_session_rev         integer,
    last_commit_at           timestamptz,
    engine_locked_at         timestamptz,
    lease_seq                bigint NOT NULL DEFAULT 0,
    fixture                  boolean NOT NULL DEFAULT false,
    created_by               uuid REFERENCES operator(id),
    created_at               timestamptz NOT NULL DEFAULT now(),
    updated_at               timestamptz NOT NULL DEFAULT now(),
    deleted_at               timestamptz,
    deleted_by               uuid REFERENCES operator(id),
    -- A new profile is held by its initial operation until r0 is committed.
    CHECK (lifecycle_state <> 'ready' OR head_session_rev IS NOT NULL),
    CHECK (head_session_rev IS NULL OR engine_locked_at IS NOT NULL)
);
CREATE UNIQUE INDEX browser_profile_proxy_uniq ON browser_profile (proxy_id)
    WHERE deleted_at IS NULL AND proxy_id IS NOT NULL;
CREATE UNIQUE INDEX browser_profile_name_uniq ON browser_profile (workspace_id, lower(name))
    WHERE deleted_at IS NULL;
CREATE INDEX browser_profile_list ON browser_profile (workspace_id, deleted_at, group_id);
CREATE INDEX browser_profile_tags ON browser_profile USING gin (tags);
CREATE INDEX browser_profile_assignee ON browser_profile (assignee_id);
CREATE INDEX browser_profile_state ON browser_profile (lifecycle_state);
CREATE INDEX browser_profile_engine ON browser_profile (engine);
CREATE INDEX browser_profile_name_trgm ON browser_profile USING gin (name gin_trgm_ops);
CREATE INDEX browser_profile_updated ON browser_profile (updated_at DESC, id);

-- The engine of a profile never changes (ADR-004). A build change inside the
-- same engine is an audited migration done by the service layer.
CREATE FUNCTION browser_profile_engine_fixed() RETURNS trigger AS $$
BEGIN
    IF NEW.engine IS DISTINCT FROM OLD.engine THEN
        RAISE EXCEPTION 'engine of profile % is fixed', OLD.id USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER browser_profile_engine_fixed BEFORE UPDATE ON browser_profile
    FOR EACH ROW EXECUTE FUNCTION browser_profile_engine_fixed();

CREATE TABLE permission_grant (
    id                    uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id          uuid NOT NULL REFERENCES workspace(id),
    operator_id           uuid NOT NULL REFERENCES operator(id),
    target_kind           text NOT NULL CHECK (target_kind IN ('group', 'profile')),
    target_id             uuid NOT NULL,
    can_run               boolean NOT NULL DEFAULT false,
    can_view_credentials  boolean NOT NULL DEFAULT false,
    can_edit_config       boolean NOT NULL DEFAULT false,
    can_export_session    boolean NOT NULL DEFAULT false,
    created_by            uuid REFERENCES operator(id),
    created_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (operator_id, target_kind, target_id)
);
CREATE INDEX permission_grant_target ON permission_grant (target_kind, target_id);

-- Immutable identity versions (CLOUD_SYNC_DESIGN §2.1, ADR-004).
CREATE TABLE identity_version (
    profile_id             uuid NOT NULL REFERENCES browser_profile(id),
    version                integer NOT NULL CHECK (version >= 1),
    engine                 text NOT NULL,
    engine_build_id        text NOT NULL REFERENCES engine_build(id),
    config_schema_version  integer NOT NULL,
    target_os              text NOT NULL,
    locale                 text NOT NULL,
    timezone               text NOT NULL,
    geolocation            jsonb,
    payload                jsonb NOT NULL,
    checksum               text NOT NULL,
    identity_hash          text NOT NULL,
    is_current             boolean NOT NULL DEFAULT true,
    reason                 text NOT NULL CHECK (reason IN ('create', 'engine_migration', 'manual_edit')),
    created_by             uuid REFERENCES operator(id),
    created_at             timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (profile_id, version)
);
CREATE UNIQUE INDEX identity_version_current ON identity_version (profile_id) WHERE is_current;
-- Guards against cloning one configuration by mistake, not against common values (A-14).
CREATE UNIQUE INDEX identity_version_hash ON identity_version (identity_hash) WHERE is_current;

CREATE FUNCTION identity_version_immutable() RETURNS trigger AS $$
BEGIN
    IF NEW.payload IS DISTINCT FROM OLD.payload OR NEW.checksum IS DISTINCT FROM OLD.checksum
       OR NEW.engine IS DISTINCT FROM OLD.engine OR NEW.version IS DISTINCT FROM OLD.version THEN
        RAISE EXCEPTION 'identity versions are immutable' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER identity_version_immutable BEFORE UPDATE ON identity_version
    FOR EACH ROW EXECUTE FUNCTION identity_version_immutable();

CREATE TABLE audit_event (
    id                 bigserial PRIMARY KEY,
    workspace_id       uuid NOT NULL REFERENCES workspace(id),
    at                 timestamptz NOT NULL DEFAULT now(),
    actor_kind         text NOT NULL CHECK (actor_kind IN ('operator', 'system', 'agent', 'cli')),
    actor_id           uuid,
    client_session_id  uuid,
    action             text NOT NULL,
    result             text NOT NULL DEFAULT 'ok' CHECK (result IN ('ok', 'denied', 'error')),
    target_kind        text,
    target_id          uuid,
    profile_id         uuid,
    details            jsonb NOT NULL DEFAULT '{}'::jsonb,
    ip                 inet
);
CREATE INDEX audit_event_at ON audit_event (workspace_id, at DESC);
CREATE INDEX audit_event_profile ON audit_event (profile_id, at DESC) WHERE profile_id IS NOT NULL;
CREATE INDEX audit_event_actor ON audit_event (actor_id, at DESC);

CREATE FUNCTION audit_event_insert_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'audit_event is insert-only' USING ERRCODE = 'insufficient_privilege';
END $$ LANGUAGE plpgsql;
CREATE TRIGGER audit_event_no_update BEFORE UPDATE OR DELETE ON audit_event
    FOR EACH ROW EXECUTE FUNCTION audit_event_insert_only();
CREATE TRIGGER audit_event_no_truncate BEFORE TRUNCATE ON audit_event
    FOR EACH STATEMENT EXECUTE FUNCTION audit_event_insert_only();
