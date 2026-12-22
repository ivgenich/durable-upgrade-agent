-- Migration 0003: the active-run limit (DDRA_MAX_ACTIVE_RUNS, storage/admission.py).
--
-- A run made from an inbox delivery starts out waiting: its row exists, its workflow does not. The drainer starts
-- waiting runs in the order they were made, while fewer than the limit are doing work. Rows from before this
-- migration, and runs made any other way (a successor, ddra-live), are not waiting: they start as before.
ALTER TABLE repair_runs ADD COLUMN IF NOT EXISTS waiting boolean NOT NULL DEFAULT false;

-- The admission pass reads the oldest waiting runs.
CREATE INDEX IF NOT EXISTS repair_runs_waiting ON repair_runs (created_at, run_id) WHERE waiting AND NOT terminal;
-- test only: this edit must be refused by the upgrade-notes check
