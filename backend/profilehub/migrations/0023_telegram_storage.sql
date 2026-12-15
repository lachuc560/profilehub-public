-- Telegram Cloud Storage (MTProto QR Login + chunked snapshot storage + version pruning).

ALTER TABLE secret DROP CONSTRAINT IF EXISTS secret_kind_check;
ALTER TABLE secret ADD CONSTRAINT secret_kind_check CHECK (kind IN (
    'proxy_password', 'account_password', 'account_totp_seed',
    'account_recovery', 'operator_totp_seed', 'runtime_control_token',
    'telegram_api_hash', 'telegram_session'
));

CREATE TABLE IF NOT EXISTS workspace_storage_config (
    workspace_id                 uuid PRIMARY KEY REFERENCES workspace(id),
    backend                      text NOT NULL DEFAULT 's3' CHECK (backend IN ('s3', 'telegram')),
    telegram_api_id              integer,
    telegram_api_hash_secret_id  uuid REFERENCES secret(id),
    telegram_session_secret_id   uuid REFERENCES secret(id),
    telegram_user_id             bigint,
    telegram_username            text,
    telegram_display_name        text,
    telegram_chat_id             text NOT NULL DEFAULT 'me',
    keep_versions                integer NOT NULL DEFAULT 3 CHECK (keep_versions BETWEEN 1 AND 50),
    connected_at                 timestamptz,
    updated_at                   timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS telegram_object (
    object_key    text PRIMARY KEY,
    workspace_id  uuid NOT NULL REFERENCES workspace(id),
    profile_id    uuid REFERENCES browser_profile(id),
    snapshot_id   uuid,
    chat_id       text NOT NULL,
    message_ids   bigint[] NOT NULL,
    chunk_size    bigint NOT NULL,
    size          bigint NOT NULL,
    sha256        text NOT NULL,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS telegram_object_profile_idx ON telegram_object (profile_id, created_at DESC);
