-- Experimental account engine: Aliasmode Firefox 159 (MPL-2.0, Camoufox-based).
-- Widen engine CHECK constraints so engine_build and browser_profile accept aliasmode_firefox.

ALTER TABLE engine_build DROP CONSTRAINT IF EXISTS engine_build_engine_check;
ALTER TABLE engine_build ADD CONSTRAINT engine_build_engine_check
    CHECK (engine IN ('camoufox', 'fingerprint_chromium', 'shardx_chromium', 'aliasmode_chromium', 'aliasmode_firefox'));

ALTER TABLE browser_profile DROP CONSTRAINT IF EXISTS browser_profile_engine_check;
ALTER TABLE browser_profile ADD CONSTRAINT browser_profile_engine_check
    CHECK (engine IN ('camoufox', 'fingerprint_chromium', 'shardx_chromium', 'aliasmode_chromium', 'aliasmode_firefox'));

INSERT INTO engine_build (
    id, engine, browser_version, archive_sha256, adapter_version, config_schema_version,
    snapshot_format, readiness, enabled_for_new, notes
)
VALUES (
    'aliasmode_firefox@159.0-beta.43+a1',
    'aliasmode_firefox',
    '159.0-beta.43',
    '{"amd64": "ef1558f2ed83c635a0813c648b0910a83936b7e082001402cb65e0631c3d3543", "arm64": "82b4d18b68eab2f21e59fe2db3f7626d4c6a7915f41a690ff8c591e293172287"}'::jsonb,
    '1',
    1,
    'camoufox-profile/v1',
    'experimental',
    true,
    'AliasMode Firefox 159 (MPL-2.0, vá C++ tầng engine, không giới hạn phiên).'
)
ON CONFLICT (id) DO NOTHING;
