-- A desktop profile can belong to the person instead of one machine: it opens on any
-- of that person's machines with the same OS, restoring the latest snapshot. The
-- identity seed never changes, so the platform keeps seeing one device even when the
-- work moves from the office PC to the laptop.
ALTER TABLE browser_profile
    ADD COLUMN IF NOT EXISTS roaming boolean NOT NULL DEFAULT false;
