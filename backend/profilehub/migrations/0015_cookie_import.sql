-- D3 (ADR-006): cookies brought in from elsewhere (a file an operator uploads).
-- They are applied at the profile's next start and saved with it from then on;
-- their values sit in the vault, never in this table or the audit.
ALTER TABLE secret DROP CONSTRAINT secret_kind_check;
ALTER TABLE secret ADD CONSTRAINT secret_kind_check CHECK (kind IN (
    'proxy_password', 'account_password', 'account_totp_seed', 'account_recovery', 'operator_totp_seed',
    'cookie_import'));

CREATE TABLE cookie_import (
    id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id  uuid NOT NULL REFERENCES workspace(id),
    profile_id    uuid NOT NULL REFERENCES browser_profile(id),
    secret_id     uuid NOT NULL REFERENCES secret(id),
    cookie_count  integer NOT NULL CHECK (cookie_count > 0),
    domains       text[] NOT NULL,
    created_by    uuid REFERENCES operator(id),
    created_at    timestamptz NOT NULL DEFAULT now(),
    runtime_id    uuid REFERENCES runtime(id),  -- the launch it was last handed to
    applied_at    timestamptz,                  -- that launch reached running: the cookies are in the browser
    cancelled_at  timestamptz
);
CREATE INDEX cookie_import_pending ON cookie_import (profile_id) WHERE applied_at IS NULL AND cancelled_at IS NULL;
