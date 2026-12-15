-- ADR-006 desktop mode: the browser runs on a person's own Mac / Windows PC
-- (the agent with the native backend); the server keeps the data.
--
-- A desktop worker belongs to the person who paired it (the owner comes from
-- its credential, never from what the agent says); a server worker to nobody.
ALTER TABLE worker ADD COLUMN host_os text NOT NULL DEFAULT 'linux'
    CHECK (host_os IN ('linux', 'windows', 'macos'));
ALTER TABLE worker ADD COLUMN owner_operator_id uuid REFERENCES operator(id);
ALTER TABLE worker ADD CONSTRAINT worker_desktop_owned
    CHECK ((host_os = 'linux') = (owner_operator_id IS NULL));
ALTER TABLE worker_credential ADD COLUMN owner_operator_id uuid REFERENCES operator(id);

-- A desktop profile lives on one machine (its home); it moves only through an
-- explicit transfer. Server profiles run on the Linux worker pool.
ALTER TABLE browser_profile ADD COLUMN runtime_mode text NOT NULL DEFAULT 'server'
    CHECK (runtime_mode IN ('server', 'desktop'));
ALTER TABLE browser_profile ADD COLUMN home_worker_id text REFERENCES worker(id);
ALTER TABLE browser_profile ADD CONSTRAINT profile_home_matches_mode
    CHECK ((runtime_mode = 'desktop') = (home_worker_id IS NOT NULL));
COMMENT ON COLUMN browser_profile.home_worker_id IS 'desktop: the only machine that opens this profile (ADR-006)';
