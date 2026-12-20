-- Migration 0004: one active run per pull request whatever the letter case of the repo name, and indexes for reading
-- audit_events by run.
--
-- GitHub names are not case-sensitive. A repo whose owner changes only the case of its name (Acme/Widget to
-- acme/widget) gets webhooks in the new spelling. The old index compared the exact spelling, so a delivery in the new
-- spelling could start a second run while the old-spelled run was still active. The new index compares lower(repo),
-- and so do the lookups in storage/runs.py, reopen_guard.py, poll_targets.py and inbox_processor.py. Run ids keep
-- the spelling they were made with: a run in flight keeps its id, its workflow and its inbox rows.
--
-- The table is locked for the whole migration, so no run can be made between the check below and the new index.
-- repair_runs has one row per run, so the lock is short.
LOCK TABLE repair_runs IN ACCESS EXCLUSIVE MODE;

-- Two active runs for one pull request, their repo spelled in two cases: the new index cannot be built. This stops
-- the migration and names them. Nothing of it is applied; the older release still runs on this database.
DO $$
DECLARE
    clash text;
BEGIN
    SELECT string_agg(line, '; ' ORDER BY line) INTO clash FROM (
        SELECT format('%s#%s: %s', lower(repo), pr_number, string_agg(run_id, ', ' ORDER BY run_id)) AS line
        FROM repair_runs WHERE NOT terminal
        GROUP BY lower(repo), pr_number HAVING count(*) > 1
    ) c;
    IF clash IS NOT NULL THEN
        RAISE EXCEPTION 'pull requests with more than one active run, the repo spelled in another letter case: %',
            clash
            USING HINT = 'Start the older release again and let each of these pull requests keep one active run'
                ' (approve or reject what waits, or let a run end), then upgrade again.';
    END IF;
END
$$;

CREATE UNIQUE INDEX IF NOT EXISTS repair_runs_one_active_per_pr_lower
    ON repair_runs (lower(repo), pr_number) WHERE NOT terminal;
DROP INDEX IF EXISTS repair_runs_one_active_per_pr;

-- audit_events had no index but its primary key. A run's events are read by run_id and kind, newest to oldest
-- (runs.py, admission.py, the waiting-runs report in mac/report.py). Events with no run (reopen_refused,
-- inbox_dead) are read by age when `ddra-admin prune` counts or deletes them.
CREATE INDEX IF NOT EXISTS audit_events_run_kind ON audit_events (run_id, kind, id);
CREATE INDEX IF NOT EXISTS audit_events_no_run ON audit_events (created_at) WHERE run_id IS NULL;
