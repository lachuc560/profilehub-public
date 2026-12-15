ALTER TABLE operator DROP CONSTRAINT IF EXISTS operator_max_runtimes_check;
ALTER TABLE operator ADD CONSTRAINT operator_max_runtimes_check CHECK (max_runtimes BETWEEN 0 AND 200);
ALTER TABLE operator ALTER COLUMN max_runtimes SET DEFAULT 50;
UPDATE operator SET max_runtimes = 50 WHERE max_runtimes <= 5;

ALTER TABLE worker ALTER COLUMN capacity_slots SET DEFAULT 50;
UPDATE worker SET capacity_slots = 50 WHERE capacity_slots <= 5;
