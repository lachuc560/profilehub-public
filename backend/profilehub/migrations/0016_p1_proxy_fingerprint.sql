-- P1: one real proxy per account, and a fingerprint no other profile can share.
--
-- Proxy: what the vendor actually sold (kind, rotation, expiry) so the list can
-- be filtered by what breaks in practice: a residential sticky endpoint that
-- silently rotates is worse than a datacenter one that does not.
ALTER TABLE proxy ADD COLUMN provider text NOT NULL DEFAULT '';
ALTER TABLE proxy ADD COLUMN kind text NOT NULL DEFAULT 'unknown'
    CHECK (kind IN ('unknown', 'datacenter', 'isp', 'residential', 'mobile'));
ALTER TABLE proxy ADD COLUMN rotation text NOT NULL DEFAULT 'static'
    CHECK (rotation IN ('static', 'sticky', 'rotating'));
ALTER TABLE proxy ADD COLUMN expires_at timestamptz;
-- Two failed checks in a row is what the UI colours as dead; one failure after a
-- long sleep is usually the agent's own network.
ALTER TABLE proxy ADD COLUMN fail_streak integer NOT NULL DEFAULT 0;
CREATE INDEX proxy_expiry ON proxy (workspace_id, expires_at) WHERE deleted_at IS NULL;
CREATE INDEX proxy_kind ON proxy (workspace_id, kind) WHERE deleted_at IS NULL;

-- Fingerprint: the seed the engine derives canvas / WebGL / audio / font noise
-- from. One persona per profile, drawn by the control plane, unique in the
-- workspace: two profiles never share noise, which is what makes them look like
-- two machines rather than one browser twice.
ALTER TABLE browser_profile ADD COLUMN fingerprint_seed bigint
    CHECK (fingerprint_seed IS NULL OR (fingerprint_seed BETWEEN 1 AND 2147483647));
-- What the identity ended up presenting, for the list and for duplicate reports.
ALTER TABLE browser_profile ADD COLUMN fingerprint_hash text;
ALTER TABLE browser_profile ADD COLUMN fingerprint_summary jsonb;
CREATE UNIQUE INDEX browser_profile_seed_uniq ON browser_profile (workspace_id, fingerprint_seed)
    WHERE fingerprint_seed IS NOT NULL AND deleted_at IS NULL;
COMMENT ON COLUMN browser_profile.fingerprint_seed IS
    'per-profile persona seed (1..2^31-1); unique per workspace, see services/fingerprints.py';
COMMENT ON COLUMN browser_profile.fingerprint_summary IS
    'coarse specs the identity presents (os, screen, cores, brand, tz, locale, ua)';
