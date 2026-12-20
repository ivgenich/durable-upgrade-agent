#!/usr/bin/env bash
# Off-host backup copy, end to end and local ($0): starts versitygw (an S3-compatible server on a folder), pinned by
# digest, on 127.0.0.1, runs tests/integration/test_offhost_e2e.py against it and the Postgres in
# DDRA_TEST_DATABASE_URL, then removes the container. MinIO's images are no longer published, so versitygw stands in.
# Usage: DDRA_TEST_DATABASE_URL=... scripts/offhost_e2e.sh
set -euo pipefail
IMAGE="versity/versitygw:v1.12.0@sha256:6c597c8e9f7aa4ea25ebc1c414349949d1b385a08eac84705e1ec2a876bb8158"
NAME="ddra-offhost-e2e-s3"
PORT="${DDRA_TEST_S3_PORT:-59070}"
: "${DDRA_TEST_DATABASE_URL:?set DDRA_TEST_DATABASE_URL}"
ACCESS="e2e-$(openssl rand -hex 4)"
SECRET="$(openssl rand -hex 20)"

docker rm -f "$NAME" >/dev/null 2>&1 || true
trap 'docker rm -f "$NAME" >/dev/null 2>&1 || true' EXIT
docker run -d --name "$NAME" -p "127.0.0.1:${PORT}:7070" -e ROOT_ACCESS_KEY="$ACCESS" -e ROOT_SECRET_KEY="$SECRET" \
  --tmpfs /data "$IMAGE" --port :7070 posix /data >/dev/null
for _ in $(seq 1 30); do
  curl -s -o /dev/null "http://127.0.0.1:${PORT}/" && break
  sleep 1
done

DDRA_TEST_S3_ENDPOINT="http://127.0.0.1:${PORT}" DDRA_TEST_S3_ACCESS_KEY="$ACCESS" DDRA_TEST_S3_SECRET="$SECRET" \
  uv run pytest tests/integration/test_offhost_e2e.py -q -p no:randomly -rs
