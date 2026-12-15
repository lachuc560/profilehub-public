-- M3 Web Remote Viewer (Cloud Browser): store runner WebSocket endpoint and
-- encrypted temporary control token per live runtime, cleared on stop.

ALTER TABLE secret DROP CONSTRAINT IF EXISTS secret_kind_check;
ALTER TABLE secret ADD CONSTRAINT secret_kind_check CHECK (kind IN (
    'proxy_password', 'account_password', 'account_totp_seed',
    'account_recovery', 'operator_totp_seed', 'runtime_control_token'
));

ALTER TABLE runtime ADD COLUMN IF NOT EXISTS remote_url text;
ALTER TABLE runtime ADD COLUMN IF NOT EXISTS remote_token_secret_id uuid REFERENCES secret(id);
