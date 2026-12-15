-- Remove deprecated Camoufox engine build and tighten engine CHECK constraints.
DELETE FROM engine_build WHERE engine = 'camoufox';

ALTER TABLE engine_build DROP CONSTRAINT IF EXISTS engine_build_engine_check;
ALTER TABLE engine_build ADD CONSTRAINT engine_build_engine_check
    CHECK (engine IN ('fingerprint_chromium', 'shardx_chromium', 'aliasmode_chromium', 'aliasmode_firefox'));

ALTER TABLE browser_profile DROP CONSTRAINT IF EXISTS browser_profile_engine_check;
ALTER TABLE browser_profile ADD CONSTRAINT browser_profile_engine_check
    CHECK (engine IN ('fingerprint_chromium', 'shardx_chromium', 'aliasmode_chromium', 'aliasmode_firefox'));
