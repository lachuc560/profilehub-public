-- REVIEW_V5 (2026-10-10): the coordinator's own record of whether any agent
-- ever held a grant for a runtime. A runtime whose first renewal was never
-- accepted cannot have had a container (agents create only after the first
-- grant), which is independent evidence for "never started" (V5-02).
ALTER TABLE runtime ADD COLUMN first_granted_at timestamptz;
