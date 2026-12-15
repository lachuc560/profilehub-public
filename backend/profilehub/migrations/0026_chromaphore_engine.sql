-- Experimental account engine: Chromaphore Chromium 158 (v2.1.0, open-source).
-- Widen engine CHECK constraints and insert engine_build row.

ALTER TABLE engine_build DROP CONSTRAINT IF EXISTS engine_build_engine_check;
ALTER TABLE engine_build ADD CONSTRAINT engine_build_engine_check
    CHECK (engine IN ('fingerprint_chromium', 'shardx_chromium', 'aliasmode_chromium', 'aliasmode_firefox', 'chromaphore_chromium'));

ALTER TABLE browser_profile DROP CONSTRAINT IF EXISTS browser_profile_engine_check;
ALTER TABLE browser_profile ADD CONSTRAINT browser_profile_engine_check
    CHECK (engine IN ('fingerprint_chromium', 'shardx_chromium', 'aliasmode_chromium', 'aliasmode_firefox', 'chromaphore_chromium'));

INSERT INTO engine_build (
    id, engine, browser_version, archive_sha256, adapter_version, config_schema_version,
    snapshot_format, readiness, enabled_for_new, notes
)
VALUES (
    'chromaphore_chromium@158.0.8127.36+a1',
    'chromaphore_chromium',
    '158.0.8127.36',
    '{"amd64": "d2107978a4c8519c318160d25b71c7c72aa1d028a434c9ed88198fa4cdac8770"}'::jsonb,
    '1',
    1,
    'chromium-user-data/v1',
    'experimental',
    true,
    'Chromaphore Chromium 158 (v2.1.0, vá C++ theo seed, không giới hạn phiên).'
)
ON CONFLICT (id) DO NOTHING;
