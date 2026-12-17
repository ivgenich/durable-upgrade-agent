-- Migration 0001: the baseline, the schema as it was before numbered migrations (storage/migrate.py).
-- Its statements are the old schema.sql unchanged; they stay idempotent, because adoption may run them on a
-- database an older release built (storage/schema_adopt.py). Never edit this file: add a new one.

CREATE TABLE IF NOT EXISTS webhook_inbox (
    delivery_id   text PRIMARY KEY,                -- X-GitHub-Delivery: duplicates collapse here
    event         text NOT NULL,
    action        text,
    repo          text NOT NULL,
    pr_number     integer,
    head_sha      text,
    payload       jsonb NOT NULL,
    received_at   timestamptz NOT NULL DEFAULT now(),
    processed_at  timestamptz,
    run_id        text
);
CREATE INDEX IF NOT EXISTS webhook_inbox_unprocessed ON webhook_inbox (received_at) WHERE processed_at IS NULL;
-- Retry bookkeeping (inbox_processor): a claim is a lease, a row that keeps failing is marked dead (dead_at, and
-- processed_at so nothing picks it up again). The sweeper deletes processed rows after the retention period.
ALTER TABLE webhook_inbox ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0;
ALTER TABLE webhook_inbox ADD COLUMN IF NOT EXISTS claimed_at timestamptz;
ALTER TABLE webhook_inbox ADD COLUMN IF NOT EXISTS last_error text;
ALTER TABLE webhook_inbox ADD COLUMN IF NOT EXISTS dead_at timestamptz;
CREATE INDEX IF NOT EXISTS webhook_inbox_processed ON webhook_inbox (processed_at) WHERE processed_at IS NOT NULL;

CREATE TABLE IF NOT EXISTS repair_runs (
    run_id            text PRIMARY KEY,            -- ddra:v1:{repo}:{pr}:{initial_head_sha}
    repo              text NOT NULL,
    pr_number         integer NOT NULL,
    initial_head_sha  text NOT NULL,
    base_sha          text NOT NULL,
    state             text NOT NULL,
    terminal          boolean NOT NULL DEFAULT false,
    reason_code       text,
    created_at        timestamptz NOT NULL DEFAULT now(),
    updated_at        timestamptz NOT NULL DEFAULT now()
);
-- Dropped: never written or read (the patch hash lives in the round's record and the proposal marker).
ALTER TABLE repair_runs DROP COLUMN IF EXISTS patch_sha256;
-- One active run per pull request.
CREATE UNIQUE INDEX IF NOT EXISTS repair_runs_one_active_per_pr ON repair_runs (repo, pr_number) WHERE NOT terminal;
-- A random id per run row. The run id is deterministic (a fresh database gives a new run for the same head the same
-- id), so the proposal marker names this too: a run never takes an earlier run's proposal, or the approvals given to
-- it, as its own (approval/proposal.py). Rows from before this column get their own random value.
ALTER TABLE repair_runs ADD COLUMN IF NOT EXISTS instance_id text NOT NULL
    DEFAULT replace(gen_random_uuid()::text, '-', '');

CREATE TABLE IF NOT EXISTS action_ledger (
    op_key         text PRIMARY KEY,               -- written into the commit trailer: Ddra-Op: <op_key>
    run_id         text NOT NULL REFERENCES repair_runs (run_id),
    kind           text NOT NULL CHECK (kind IN ('COMMIT', 'COMMENT')),
    status         text NOT NULL CHECK (status IN ('INTENT', 'UNKNOWN', 'CONFIRMED', 'REJECTED', 'NEEDS_HUMAN')),
    repo           text NOT NULL,
    branch         text,
    parent_sha     text,                           -- the expected head we wrote against
    result_sha     text,                           -- our commit, once confirmed (the router ignores these heads)
    attempts       integer NOT NULL DEFAULT 0,
    last_error     text,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS action_ledger_result_sha ON action_ledger (result_sha) WHERE result_sha IS NOT NULL;

-- One row per PAID model call. A recovered step that pays again is a second call with its own request id, so it
-- gets its own row: SUM(usd) per run is what was really spent. (call_key, request_id) makes a re-sent insert a no-op.
CREATE TABLE IF NOT EXISTS usage_records (
    call_key         text NOT NULL,                -- {run_id}:{round}:{turn}
    request_id       text NOT NULL,                -- the API request id (or a local id when the provider has none)
    run_id           text NOT NULL REFERENCES repair_runs (run_id),
    model            text NOT NULL,
    input_tokens     integer NOT NULL,
    output_tokens    integer NOT NULL,
    cache_read       integer NOT NULL DEFAULT 0,
    cache_write      integer NOT NULL DEFAULT 0,
    usd              numeric(12, 6) NOT NULL,
    pricing_version  text NOT NULL,
    created_at       timestamptz NOT NULL DEFAULT now()
);
-- Migration from the first layout (call_key PRIMARY KEY, request_id nullable). Each statement is a no-op after.
ALTER TABLE usage_records DROP CONSTRAINT IF EXISTS usage_records_pkey;
UPDATE usage_records SET request_id = 'legacy:' || call_key WHERE request_id IS NULL;
ALTER TABLE usage_records ALTER COLUMN request_id SET NOT NULL;
CREATE UNIQUE INDEX IF NOT EXISTS usage_records_paid_call ON usage_records (call_key, request_id);
CREATE INDEX IF NOT EXISTS usage_records_run ON usage_records (run_id);
CREATE INDEX IF NOT EXISTS usage_records_created ON usage_records (created_at);  -- the optional daily cap

CREATE TABLE IF NOT EXISTS audit_events (
    id          bigserial PRIMARY KEY,
    run_id      text REFERENCES repair_runs (run_id),
    kind        text NOT NULL,
    data        jsonb NOT NULL DEFAULT '{}',
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- What verification saw (storage/evidence.py): one row per (run, kind, label), written by the verify steps.
CREATE TABLE IF NOT EXISTS evidence (
    id          bigserial PRIMARY KEY,
    run_id      text NOT NULL REFERENCES repair_runs (run_id),
    kind        text NOT NULL,                     -- check_output | patch | gate_findings
    sha256      text NOT NULL,                     -- of content
    content     jsonb NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE evidence ADD COLUMN IF NOT EXISTS label text NOT NULL DEFAULT '';  -- base | head | patched | ...
CREATE UNIQUE INDEX IF NOT EXISTS evidence_run_kind_label ON evidence (run_id, kind, label);

-- Open reservations of the spend cap across runs (storage/spend.py): one per model call in flight, deleted when its
-- usage row is written, ignored after an hour.
CREATE TABLE IF NOT EXISTS spend_reservations (
    call_key    text PRIMARY KEY,                  -- {run_id}:{round}:{turn}, like usage_records.call_key
    run_id      text NOT NULL REFERENCES repair_runs (run_id),
    usd         numeric(12, 6) NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- One row per model call (storage/call_intents.py), written in its own step before the paid call. While a call is in
-- flight its worst case counts against both caps; a call killed before its usage row is written stays counted
-- (orphaned_usd) when the replay calls the model again.
CREATE TABLE IF NOT EXISTS call_intents (
    call_key       text PRIMARY KEY,                -- {run_id}:{round}:{turn}, like usage_records.call_key
    run_id         text NOT NULL REFERENCES repair_runs (run_id),
    usd            numeric(12, 6) NOT NULL,         -- the call's reserved worst case
    state          text NOT NULL DEFAULT 'open',    -- open | calling | settled
    attempt        text NOT NULL DEFAULT '',        -- the token of the attempt now calling (or last settled)
    orphaned_calls integer NOT NULL DEFAULT 0,      -- attempts that called and were never settled (a kill)
    orphaned_usd   numeric(12, 6) NOT NULL DEFAULT 0,
    updated_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS call_intents_run ON call_intents (run_id);

-- One row per service process name, updated every minute while it runs (app/heartbeat.py). `ddra-mac report` and
-- its alerts read it: a beat older than 30 minutes means the service is down.
CREATE TABLE IF NOT EXISTS service_heartbeat (
    name        text PRIMARY KEY,                  -- "serve"
    beat_at     timestamptz NOT NULL DEFAULT now(),
    started_at  timestamptz NOT NULL DEFAULT now(),
    first_started_at timestamptz NOT NULL DEFAULT now(),  -- never moved: poll mode's cut-off for old PRs
    pid         integer NOT NULL,
    version     text NOT NULL,                     -- APPLICATION_VERSION
    ingest      text NOT NULL                      -- webhook | poll
);
ALTER TABLE service_heartbeat ADD COLUMN IF NOT EXISTS first_started_at timestamptz NOT NULL DEFAULT now();
