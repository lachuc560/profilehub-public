-- REVIEW_V6 V6-01 (2026-10-10): 0005 added runtime.first_granted_at without a
-- backfill, so every runtime that existed before it read NULL = "never
-- granted" although it may have been granted and running. NULL can only mean
-- "never granted" for a runtime the coordinator tracked from its creation.
--
-- grant_tracked: true only when the INSERT itself says so (today's
-- acquire_runtime). Every existing row gets false = grant history unknown,
-- including rows written while 0005 was live, since the migration cannot prove
-- no old writer was still running then. The default stays false, so a writer
-- that does not know this column (an old coordinator that was not quiesced)
-- also creates conservative rows. first_granted_at is not backfilled: no
-- timestamp is invented for an unknown history.
--
-- Verdicts already recorded are not rewritten here (no data is deleted or
-- accepted as lost); `python -m profilehub.cli audit-grant-history` lists
-- untracked runtimes resolved as never_started on basis never_granted.
ALTER TABLE runtime ADD COLUMN grant_tracked boolean NOT NULL DEFAULT false;
COMMENT ON COLUMN runtime.grant_tracked IS
    'true: created under grant tracking, so first_granted_at IS NULL means no agent was ever granted (V6-01)';
COMMENT ON COLUMN runtime.first_granted_at IS
    'first accepted renewal; NULL is evidence of "never granted" only when grant_tracked';
