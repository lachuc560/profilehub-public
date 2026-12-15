-- Vault (IMPLEMENTATION_PLAN §4.1): account references bound to a profile and
-- their credentials. Plaintext only ever lives in `secret` (AES-256-GCM).

CREATE TABLE account_ref (
    id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    workspace_id   uuid NOT NULL REFERENCES workspace(id),
    profile_id     uuid NOT NULL REFERENCES browser_profile(id),
    platform       text NOT NULL CHECK (platform ~ '^[a-z0-9][a-z0-9_.-]{0,39}$'),
    handle         text NOT NULL CHECK (length(handle) BETWEEN 1 AND 200),
    display_label  text NOT NULL DEFAULT '',
    created_by     uuid REFERENCES operator(id),
    created_at     timestamptz NOT NULL DEFAULT now(),
    unbound_at     timestamptz
);
-- One live binding per account, and one account per platform per profile.
CREATE UNIQUE INDEX account_ref_handle_uniq ON account_ref (workspace_id, platform, lower(handle))
    WHERE unbound_at IS NULL;
CREATE UNIQUE INDEX account_ref_profile_platform_uniq ON account_ref (profile_id, platform)
    WHERE unbound_at IS NULL;

-- A profile that once held an account of a platform never gets a different
-- handle of that platform (no rotating accounts through one device).
CREATE FUNCTION account_ref_no_rotation() RETURNS trigger AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM account_ref a
               WHERE a.profile_id = NEW.profile_id AND a.platform = NEW.platform
                 AND lower(a.handle) <> lower(NEW.handle) AND a.id <> NEW.id) THEN
        RAISE EXCEPTION 'profile % already held another % account', NEW.profile_id, NEW.platform
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$ LANGUAGE plpgsql;
CREATE TRIGGER account_ref_no_rotation BEFORE INSERT ON account_ref
    FOR EACH ROW EXECUTE FUNCTION account_ref_no_rotation();

CREATE TABLE account_credential (
    account_ref_id      uuid PRIMARY KEY REFERENCES account_ref(id),
    login_id            text NOT NULL DEFAULT '',
    password_secret_id  uuid REFERENCES secret(id),
    totp_secret_id      uuid REFERENCES secret(id),
    recovery_secret_id  uuid REFERENCES secret(id),
    updated_by          uuid REFERENCES operator(id),
    updated_at          timestamptz NOT NULL DEFAULT now()
);

-- Operator-set login label per platform (TEAM_APP_SPEC: set by a person, not verified).
CREATE TABLE login_status (
    profile_id  uuid NOT NULL REFERENCES browser_profile(id),
    platform    text NOT NULL,
    state       text NOT NULL CHECK (state IN ('not_logged_in', 'logged_in_by_operator', 'needs_relogin',
                                               'locked_or_restricted')),
    set_by      uuid REFERENCES operator(id),
    set_at      timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (profile_id, platform)
);
