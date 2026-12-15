-- A profile must be opened on the platform it was pinned to (20/11/2026).
--
-- ShardX ships a different Chromium build per platform (Windows 158.0.8127.36,
-- macOS arm64 157.0.8103.50) and the canvas/scrollbar/rasterisation of the host leak
-- through regardless of the persona. Opening a Windows-pinned profile on a Mac would
-- change the browser version mid-life of the same account: exactly the "two different
-- devices" signal this column exists to prevent. `allow_host_drift` is the audited
-- escape hatch; the normal answer for a Mac user is a Windows agent (VM or VPS).
ALTER TABLE browser_profile ADD COLUMN IF NOT EXISTS allow_host_drift boolean NOT NULL DEFAULT false;
