-- Second account engine: ShardX Chromium 157 (docs/plan/SHARDBROWSER_EVAL.md).
-- The check constraints from 0001 named only the two original engines; widen them so
-- a build and a profile can carry the new one. Nothing is rewritten, only the allowed set.

ALTER TABLE engine_build DROP CONSTRAINT IF EXISTS engine_build_engine_check;
ALTER TABLE engine_build ADD CONSTRAINT engine_build_engine_check
    CHECK (engine IN ('camoufox', 'fingerprint_chromium', 'shardx_chromium'));

ALTER TABLE browser_profile DROP CONSTRAINT IF EXISTS browser_profile_engine_check;
ALTER TABLE browser_profile ADD CONSTRAINT browser_profile_engine_check
    CHECK (engine IN ('camoufox', 'fingerprint_chromium', 'shardx_chromium'));
