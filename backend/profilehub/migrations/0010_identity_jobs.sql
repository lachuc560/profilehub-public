-- M2-4 (2026-10-10): a worker generates a new profile's identity offline in
-- its engine image (coordinator/initial.py). The job travels as a command.
ALTER TABLE worker_command DROP CONSTRAINT worker_command_kind_check;
ALTER TABLE worker_command ADD CONSTRAINT worker_command_kind_check
    CHECK (kind IN ('start', 'stop', 'checkpoint', 'identity'));
