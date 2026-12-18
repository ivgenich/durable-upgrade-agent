-- Migration 0002: isolation between repositories and installations (docs/SETTINGS.md).
--
-- The GitHub account (user or organization) whose App installation held each run's repo when its repair began
-- (begin_round_step records it from the installation lookup). An account's daily cap counts the runs with its id,
-- so a repo that is renamed or moved to another account later never moves spend that was already made into another
-- account's scope. The account id, not the installation id: a reinstall gives a new installation id, same account.
ALTER TABLE repair_runs ADD COLUMN IF NOT EXISTS account_id bigint;

-- The per-scope spend queries (storage/spend_scope.py) start from the rows of the last 24 hours (an index on the
-- time column) and look each run up by its primary key, so their cost follows the window, not the whole history.
-- call_intents had no index on its time column. A repo's cap may also start from that repo's runs (case folded).
-- An account's runs are found through the window only, so they need no index of their own.
CREATE INDEX IF NOT EXISTS call_intents_updated ON call_intents (updated_at);
CREATE INDEX IF NOT EXISTS repair_runs_repo_lower ON repair_runs (lower(repo));
