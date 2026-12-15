-- Device presets (engines/devices.py): a profile presents a CPU core count and
-- its runtime container is pinned to that many CPUs. A worker reports how many
-- CPUs its Docker host has; placement only uses workers with enough of them.
ALTER TABLE worker ADD COLUMN cpu_count integer CHECK (cpu_count IS NULL OR cpu_count > 0);
COMMENT ON COLUMN worker.cpu_count IS 'CPUs the worker''s Docker host gives containers (docker info NCPU); NULL = not reported';
