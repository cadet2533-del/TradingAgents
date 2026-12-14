CREATE TABLE pilot_slots (
  slot_ms INTEGER PRIMARY KEY,
  run_start_ms INTEGER NOT NULL,
  started_ms INTEGER NOT NULL,
  finished_ms INTEGER,
  state TEXT NOT NULL CHECK (state IN ('RESERVED', 'DONE')),
  synthetic_value INTEGER,
  CHECK (run_start_ms % 60000 = 0),
  CHECK (slot_ms % 60000 = 0),
  CHECK (slot_ms >= run_start_ms AND slot_ms < run_start_ms + 1800000),
  CHECK (started_ms >= slot_ms AND started_ms < slot_ms + 60000),
  CHECK ((state = 'RESERVED' AND finished_ms IS NULL AND synthetic_value IS NULL)
      OR (state = 'DONE' AND finished_ms IS NOT NULL AND synthetic_value IS NOT NULL
          AND finished_ms >= started_ms AND finished_ms < run_start_ms + 1800000
          AND synthetic_value = (slot_ms / 60000) % 97))
);
