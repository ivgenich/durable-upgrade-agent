#!/usr/bin/env bash
# Live checks (b) and (c) of ROADMAP 0b with the real GitHub App and a scripted model ($0, no Anthropic key).
#
#   scripts/live_checks_bc.sh preflight   read-only: the App's installation has Issues: read, no ANTHROPIC_API_KEY,
#                                         Postgres up
#   scripts/live_checks_bc.sh run         the live run below (starts the smee forwarder and the service)
#
# DDRA_DATABASE_URL_BASE must be set: the Postgres URL without a database name (postgresql://USER:PASSWORD@HOST:PORT).
# The script has no default, so no password is kept in this file. Set it without showing it on screen or in the
# shell history, for example:
#   read -rs DDRA_DATABASE_URL_BASE && export DDRA_DATABASE_URL_BASE   (paste the URL, press Enter)
# The script never prints it.
#
# Target: ivgenich/ddra-scratch-python, a NEW Dependabot PR "Bump click from 7.1.2 to 8.x" (click 8.1 removed
# click.get_terminal_size, so its CI fails). Before the run, the owner pushes scripts/live_bc/scratch_base/ to main
# (one commit: config/requirements-cli.txt, ext/width.py, ext/tests/test_width.py, .github/ddra.toml,
# .github/workflows/ci.yml, .github/dependabot.yml limit 3 -> 4, which makes Dependabot check at once). No existing
# PR is touched. Dependabot's limit there is 4 open PRs, checked daily, so it can open other PRs than the click one;
# the run works only on the click PR and leaves the others as Dependabot opened them.
#
# One run, three service processes (the evidence counts GitHub writes per process from the request log):
#   phase 1  DDRA_FAILPOINT=publish.before_write: the run posts its proposal; the owner replies /ddra approve <hash>;
#            the issue_comment webhook (Issues: read) wakes the run; the publisher counts the attempt and dies
#            before the write: to the ledger this is a write whose answer it never saw.            -> check (b)
#   phase 2  DDRA_FAILPOINT=publish.after_write_before_ledger: the retry finds no commit, the branch on the expected
#            head and attempts > 0, so it reads GET /repos/R/activity before it writes; nothing removed, so it writes
#            once, and dies after GitHub accepted the commit, before the ledger recorded it.   -> check (c)
#   phase 3  no failpoint: the reconcile finds the commit by its Ddra-Op trailer: CONFIRMED, no second write.
#
# Webhooks GitHub sends while the service restarts between phases are lost (nothing listens on the port then); the
# service's catch-up poller picks those events up on its next pass.
#
# GitHub writes: owner's commit on main; Dependabot's PR; the App's proposal comment; the owner's /ddra approve
# comment; ONE App commit on the PR branch; the App's later comments (outcome) if the run reaches them. No force-push,
# no reset, no merge.
#
# After the verdict, and on any early exit, the script drops its per-run database. The run in it still waits for CI
# or a review: any later service started on that database would resume it, and a plain ddra-serve would call the
# real model. Each model call is logged with its provider's class name (results/live/*.model.jsonl).
set -euo pipefail
set +x # never trace: the webhook secret and the database URL are exported below

REPO=ivgenich/ddra-scratch-python
PORT=${PORT:-8011}
CFG=${HOME}/.config/ddra
ROOT=$(cd "$(dirname "$0")/.." && pwd)
STAMP=$(date -u +%Y%m%dT%H%M%SZ)
OUT=${ROOT}/results/live/live-checks-bc-${STAMP}.json
REQLOG=${ROOT}/results/live/live-checks-bc-${STAMP}.requests.jsonl
MODELLOG=${ROOT}/results/live/live-checks-bc-${STAMP}.model.jsonl
LOGS=${ROOT}/.cache/live-bc/${STAMP} # service and forwarder logs: local only, never committed
cd "$ROOT"

if [[ -z "${DDRA_DATABASE_URL_BASE:-}" ]]; then
  echo "DDRA_DATABASE_URL_BASE is not set; see this script's header (read -rs, never on the command line)" >&2
  exit 2
fi

unset ANTHROPIC_API_KEY DDRA_SECRETS DDRA_FAILPOINT
export DDRA_SECRETS=env DDRA_INGEST=webhook DDRA_REPOS=$REPO DDRA_PUSH_POLICY=approve_first
export DDRA_GITHUB_APP_ID DDRA_GITHUB_APP_SLUG
DDRA_GITHUB_APP_ID=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["id"])' "$CFG/app.json")
DDRA_GITHUB_APP_SLUG=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["slug"])' "$CFG/app.json")
export DDRA_GITHUB_PRIVATE_KEY_PATH=$CFG/app.pem
DDRA_WEBHOOK_SECRET=$(<"$CFG/webhook_secret")
export DDRA_WEBHOOK_SECRET
DB_NAME=ddra_live_bc_$(date -u +%Y%m%d%H%M%S) # fresh: a new instance id, and no older run is resumed
DB_BASE=$DDRA_DATABASE_URL_BASE
export DDRA_DB_BASE=$DB_BASE # read by the inline Python below; never printed
export DDRA_DATABASE_URL=${DB_BASE}/${DB_NAME}
export DDRA_WORK_DIR=${ROOT}/.cache/live-bc

stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

ev() {
  uv run --locked python -m scripts.live_bc.evidence "$@" --repo "$REPO" --out "$OUT" --request-log "$REQLOG" \
    --model-log "$MODELLOG"
}

preflight() { # "$@": --record (in a run) saves the result into the evidence file
  ev preflight "$@"
  uv run --locked python - <<'EOF'
import os
import psycopg
psycopg.connect(os.environ["DDRA_DB_BASE"] + "/postgres", connect_timeout=5).close()
print("postgres: up")
EOF
  docker info >/dev/null && echo "docker: up"
  test -s "$CFG/smee_url" && echo "smee url: present"
}

SERVICE_PID=""
FORWARDER_PID=""
DB_CREATED=""

drop_db() { # the run in it waits for CI/review: a later service on this database would resume it
  [[ -n "$DB_CREATED" ]] || return 0
  uv run --locked python - "$DB_NAME" <<'EOF'
import os
import sys
import psycopg
with psycopg.connect(os.environ["DDRA_DB_BASE"] + "/postgres", autocommit=True) as c:
    c.execute(f'DROP DATABASE IF EXISTS "{sys.argv[1]}" WITH (FORCE)')
print(f"dropped database {sys.argv[1]}")
EOF
  DB_CREATED=""
}

cleanup() {
  if [[ -n "$SERVICE_PID" ]]; then
    kill "$SERVICE_PID" 2>/dev/null || true
    wait "$SERVICE_PID" 2>/dev/null || true
  fi
  [[ -n "$FORWARDER_PID" ]] && kill "$FORWARDER_PID" 2>/dev/null || true
  drop_db || echo "could not drop database $DB_NAME: drop it by hand before any service runs on it" >&2
}

service() { # $1 phase, $2 failpoint or ""
  local phase=$1 fp=$2
  DDRA_BC_PHASE=$phase DDRA_FAILPOINT=$fp uv run --locked python -m scripts.live_bc.service \
    --port "$PORT" --request-log "$REQLOG" --model-log "$MODELLOG" >"$LOGS/service-$phase.log" 2>&1 &
  SERVICE_PID=$!
  echo "$(stamp) phase $phase: service pid $SERVICE_PID${fp:+, failpoint $fp}"
}

expect_kill() { # wait for the service to SIGKILL itself at its failpoint (exit 137)
  local rc=0
  wait "$SERVICE_PID" || rc=$?
  SERVICE_PID=""
  if [[ $rc -ne 137 ]]; then
    echo "$(stamp) expected the failpoint's SIGKILL (137), got $rc; see $LOGS" >&2
    exit 1
  fi
  echo "$(stamp) the service stopped at its failpoint"
}

run() {
  preflight --record
  mkdir -p "$LOGS"
  trap cleanup EXIT
  uv run --locked python - "$DB_NAME" <<'EOF'
import sys
import os
import psycopg
with psycopg.connect(os.environ["DDRA_DB_BASE"] + "/postgres", autocommit=True) as c:
    c.execute(f'CREATE DATABASE "{sys.argv[1]}"')
EOF
  DB_CREATED=1
  # The forwarder needs none of the service's secrets or database URLs.
  env -u DDRA_WEBHOOK_SECRET -u DDRA_DATABASE_URL -u DDRA_DB_BASE \
    npx --yes smee-client@5.0.0 --url "$(<"$CFG/smee_url")" --target "http://127.0.0.1:${PORT}/webhooks/github" \
    >"$LOGS/forwarder.log" 2>&1 &
  FORWARDER_PID=$!

  service 1 publish.before_write
  echo
  echo "$(stamp) OWNER: push scripts/live_bc/scratch_base/ to $REPO main now (one commit)."
  echo "Waiting for Dependabot's click PR..."
  PR=$(ev find-pr --timeout 7200)
  echo "$(stamp) target: https://github.com/$REPO/pull/$PR"
  LINE=$(ev approve-line --pr "$PR" --timeout 3600)
  echo
  echo "$(stamp) OWNER: reply on https://github.com/$REPO/pull/$PR with exactly:  $LINE"
  expect_kill
  ev capture --pr "$PR" --label "phase1: killed at publish.before_write"

  service 2 publish.after_write_before_ledger
  expect_kill
  ev capture --pr "$PR" --label "phase2: killed at publish.after_write_before_ledger"

  service 3 ""
  ev wait-ledger --pr "$PR" --timeout 1800
  ev capture --pr "$PR" --label "phase3: reconciled"
  kill "$SERVICE_PID"
  wait "$SERVICE_PID" 2>/dev/null || true
  SERVICE_PID=""
  local rc=0
  ev verdict --pr "$PR" || rc=$?
  drop_db
  return "$rc"
}

case "${1:-}" in
  preflight) preflight ;;
  run) run ;;
  *)
    echo "usage: $0 preflight|run" >&2
    exit 2
    ;;
esac
