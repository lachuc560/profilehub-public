-- Allow importing a .phprofile bundle back into the same ProfileHub server
-- (e.g. sharing a profile file with another operator) while preserving its exact
-- fingerprint & session independently under a new profile_id.
DROP INDEX IF EXISTS identity_version_hash;
CREATE INDEX IF NOT EXISTS identity_version_hash_idx ON identity_version (identity_hash) WHERE is_current;
