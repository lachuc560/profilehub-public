ALTER TABLE profile_group
    ADD COLUMN IF NOT EXISTS created_by uuid REFERENCES operator(id) ON DELETE SET NULL;

UPDATE profile_group g
SET created_by = a.actor_id
FROM (
    SELECT DISTINCT ON (target_id) target_id, actor_id
    FROM audit_event
    WHERE action = 'group.create' AND target_kind = 'group' AND actor_id IS NOT NULL
    ORDER BY target_id, at ASC, id ASC
) a
WHERE g.id = a.target_id AND g.created_by IS NULL;
