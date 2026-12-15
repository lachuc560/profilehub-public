-- M2-3 (2026-10-10): an identity is stored as its exact canonical JSON text.
-- jsonb is not byte-exact for identities: Postgres writes 3.4028234663852886e+38
-- (Float32 max, in Camoufox's audio fingerprint) back as a 39-digit integer,
-- which changes the value's type, breaks the browser launch and the checksum.
-- `canonical` is what a worker launches with; `payload` stays for queries.
-- Rows without it are launched only if the columns still reproduce the
-- stored checksum (coordinator/identity.py); otherwise the launch is refused.
ALTER TABLE identity_version ADD COLUMN canonical text;
