-- M2-5 (2026-10-10): the holder's heartbeat. A live runtime whose holder sent
-- none for the idle limit (default 30 min) is closed normally (final full
-- committed) by the scheduler, audited as runtime.auto_close_idle. Until the
-- remote view (M3) sends control heartbeats, the holder's open app does.
ALTER TABLE runtime ADD COLUMN last_heartbeat_at timestamptz;
