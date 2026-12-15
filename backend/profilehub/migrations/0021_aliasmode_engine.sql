-- Experimental account engine: Aliasmode Chromium 159 (Apostate-based).
-- Widen engine CHECK constraints so engine_build and browser_profile accept aliasmode_chromium.

ALTER TABLE engine_build DROP CONSTRAINT IF EXISTS engine_build_engine_check;
ALTER TABLE engine_build ADD CONSTRAINT engine_build_engine_check
    CHECK (engine IN ('camoufox', 'fingerprint_chromium', 'shardx_chromium', 'aliasmode_chromium'));

ALTER TABLE browser_profile DROP CONSTRAINT IF EXISTS browser_profile_engine_check;
ALTER TABLE browser_profile ADD CONSTRAINT browser_profile_engine_check
    CHECK (engine IN ('camoufox', 'fingerprint_chromium', 'shardx_chromium', 'aliasmode_chromium'));
