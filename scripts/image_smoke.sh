#!/usr/bin/env bash
# Smoke test of the service image, local and $0: its version is pyproject.toml's, it holds every file of src/ddra, its
# commands and the docker CLI start, `ddra-admin migrate` applies every migration of this checkout to an empty Postgres,
# and the service, started by the image's own command, goes live, stays live and answers another container.
# It runs hardened as in deploy/compose/compose.yaml. The network is internal: nothing reaches GitHub or a model.
# Webhook mode with the catch-up off makes no GitHub call at start, and no Docker engine is needed.
# The App key and every secret are throwaway values made here. Everything it creates has one random name and is
# removed at the end; on a failure the logs are printed before that.
# Usage: docker build -f deploy/image/Dockerfile -t ddra:smoke . && scripts/image_smoke.sh ddra:smoke
set -euo pipefail
IMAGE="${1:?usage: scripts/image_smoke.sh IMAGE}"
PG_WAIT_S=60
LIVE_WAIT_S=90
STAY_S=5
cd "$(dirname "${BASH_SOURCE[0]}")/.."

NAME="ddra-smoke-$(openssl rand -hex 4)"
TMP="$(mktemp -d)"

cleanup() {
  status=$?
  trap - EXIT
  trap '' PIPE  # a closed output (`| head`) must not stop the clean-up
  set +e
  if [ "$status" -ne 0 ]; then
    echo "image smoke: FAILED (exit $status)" >&2
    for c in "$NAME-pg" "$NAME-serve"; do
      echo "--- logs of $c" >&2
      docker logs --tail 200 "$c" >&2 2>&1 || true
    done
  fi
  docker rm -fv "$NAME-serve" "$NAME-once" "$NAME-pg" >/dev/null 2>&1 || true
  docker volume rm "$NAME-state" >/dev/null 2>&1 || true
  docker network rm "$NAME" >/dev/null 2>&1 || true
  rm -rf "$TMP"
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

fail() {
  echo "image smoke: $*" >&2
  exit 1
}

# The compose stack's Postgres, by digest (the same pin as in ci.yml): read, not copied, so there is one pin less.
PG_IMAGE="$(sed -n 's/^ *image: *\([^ ]*postgres:[^ ]*@sha256:[0-9a-f]*\).*$/\1/p' deploy/compose/compose.yaml | sort -u)"
[ "$(wc -l <<<"$PG_IMAGE")" -eq 1 ] && [ -n "$PG_IMAGE" ] || fail "expected one pinned Postgres image, got: $PG_IMAGE"

# The files are readable by the container's uid 10100, as compose's secrets are. They hold nothing real.
password="$(openssl rand -hex 16)"
openssl genrsa -out "$TMP/github-app.pem" 2048 2>/dev/null
printf 'postgresql://ddra:%s@%s-pg:5432/ddra' "$password" "$NAME" >"$TMP/database-url"
printf 'not-a-real-key' >"$TMP/anthropic-api-key"
openssl rand -hex 32 >"$TMP/webhook-secret"
chmod 0644 "$TMP"/*

hardened=(
  --pull never --network "$NAME" --user 10100:10100 --read-only --cap-drop ALL
  --security-opt no-new-privileges:true --tmpfs "/tmp:size=256m,mode=1777"
  -e DDRA_ENV_FILES=none
  -e DDRA_DATABASE_URL_FILE=/run/secrets/database-url
  -v "$TMP/database-url:/run/secrets/database-url:ro"
)
service=(
  -e DDRA_GITHUB_PRIVATE_KEY_PATH=/run/secrets/github-app.pem
  -e ANTHROPIC_API_KEY_FILE=/run/secrets/anthropic-api-key
  -e DDRA_WEBHOOK_SECRET_FILE=/run/secrets/webhook-secret
  -e DDRA_GITHUB_APP_ID=1 -e DDRA_GITHUB_APP_SLUG=ddra-smoke
  -e DDRA_REPOS=example/example -e DDRA_BUDGET_USD_PER_DAY=1
  -e DDRA_INGEST=webhook -e DDRA_WEBHOOK_CATCH_UP_S=0
  -v "$TMP/github-app.pem:/run/secrets/github-app.pem:ro"
  -v "$TMP/anthropic-api-key:/run/secrets/anthropic-api-key:ro"
  -v "$TMP/webhook-secret:/run/secrets/webhook-secret:ro"
  -v "$NAME-state:/var/lib/ddra"
)

# One command in a throwaway container of the image.
once() { docker run --rm --name "$NAME-once" "${hardened[@]}" "$IMAGE" "$@"; }

docker network create --internal "$NAME" >/dev/null

want="$(sed -n 's/^version = "\(.*\)"$/\1/p' pyproject.toml)"
got="$(once python -c 'from importlib.metadata import version; print(version("durable-upgrade-agent"))')"
[ -n "$want" ] && [ "$got" = "$want" ] || fail "the image holds version '$got', pyproject.toml says '$want'"
echo "version: $got"

# Some files are read only while a repair runs (the npm reporters), so a missing one would not stop the start.
find_files='find . -type f ! -path "*/__pycache__/*" | LC_ALL=C sort'
(cd src/ddra && sh -c "$find_files") >"$TMP/files-source"
once sh -c "cd \"\$(python -c 'import ddra; print(ddra.__path__[0])')\" && $find_files" >"$TMP/files-image"
[ -s "$TMP/files-source" ] || fail "no files under src/ddra"
diff "$TMP/files-source" "$TMP/files-image" >&2 || fail "the ddra package in the image (>) is not src/ddra (<)"
echo "files: $(wc -l <"$TMP/files-image" | tr -d ' ')"

once docker --version
once docker buildx version
# Every command of pyproject.toml but ddra-mac, which the Dockerfile removes.
commands="$(sed -n '/^\[project.scripts\]$/,/^$/s/^\(ddra-[a-z-]*\) = .*$/\1/p' pyproject.toml | grep -vx ddra-mac)"
# shellcheck disable=SC2016,SC2086  # $c is for the container's shell; the names are split on purpose
once sh -c 'for c; do "$c" --help >/dev/null || { echo "$c --help failed" >&2; exit 1; }; done' sh $commands
echo "commands: $(tr '\n' ' ' <<<"$commands")"

docker image inspect "$PG_IMAGE" >/dev/null 2>&1 || docker pull -q "$PG_IMAGE" >/dev/null
# The data folder is a tmpfs, so no volume is left behind.
docker run -d --name "$NAME-pg" --network "$NAME" --tmpfs /var/lib/postgresql \
  -e POSTGRES_USER=ddra -e POSTGRES_DB=ddra -e POSTGRES_PASSWORD="$password" "$PG_IMAGE" >/dev/null
end=$((SECONDS + PG_WAIT_S))
# Over TCP: the server that sets up the data folder listens on the socket only.
until docker exec "$NAME-pg" pg_isready -q -h 127.0.0.1 -U ddra -d ddra; do
  [ "$SECONDS" -lt "$end" ] || fail "Postgres was not ready in $PG_WAIT_S s"
  sleep 1
done

# A last migration file missing from the image leaves no gap that the service could see, so compare with the source.
applied="$(once ddra-admin migrate | awk '{print $1}')"
expected="$(for f in src/ddra/storage/migrations/*.sql; do basename "$f" .sql; done)"
[ "$applied" = "$expected" ] || fail "migrations applied:
$applied
in this checkout:
$expected"
echo "migrations: $(tr '\n' ' ' <<<"$applied")"

# No command: the image's own.
docker run -d --name "$NAME-serve" "${hardened[@]}" "${service[@]}" "$IMAGE" >/dev/null
began=$SECONDS
end=$((SECONDS + LIVE_WAIT_S))
until state="$(docker exec "$NAME-serve" python -m ddra.app.liveness 2>&1)"; do
  [ "$(docker inspect -f '{{.State.Running}}' "$NAME-serve")" = true ] || fail "the service exited"
  [ "$SECONDS" -lt "$end" ] || fail "the service was not live in $LIVE_WAIT_S s: $state"
  sleep 1
done
echo "service: $state after $((SECONDS - began)) s"

# Live once is not enough: a loop may stop the service right after.
sleep "$STAY_S"
[ "$(docker inspect -f '{{.State.Running}}' "$NAME-serve")" = true ] || fail "the service exited after it was live"
state="$(docker exec "$NAME-serve" python -m ddra.app.liveness 2>&1)" || fail "no longer live after $STAY_S s: $state"
# The check above is on the container's loopback. Compose publishes the port, so it must listen on every address. Any
# HTTP answer counts: /healthz refuses this Host name with 403.
once python -c 'import sys; from ddra.app.liveness import read; sys.exit(read(sys.argv[1]) is None)' \
  "http://$NAME-serve:8000/healthz" || fail "port 8000 does not answer another container"
echo "service: still live after $STAY_S s, and port 8000 answers another container"
echo "image smoke: ok"
