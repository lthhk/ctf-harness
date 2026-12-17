-- The writer of a run is a process, not a pid: a pid is reused and it does not
-- survive a reboot. New rows keep the boot id and the start time of the
-- writing process; older rows keep working with the pid alone.
ALTER TABLE runs ADD COLUMN writer_boot_id TEXT;
ALTER TABLE runs ADD COLUMN writer_start_ticks INTEGER;
