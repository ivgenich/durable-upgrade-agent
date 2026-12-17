#!/bin/sh
# A second Docker engine on this machine, reached only over mutual TLS: a stand-in for the sandbox host, so the
# remote-engine path runs for real (nothing on this host's disk is visible to it). For tests, not for use.
#   scripts/remote_sandbox/test_engine.sh up <cert dir from make-certs.sh> [port]   (default port 23760)
#   scripts/remote_sandbox/test_engine.sh down
# `up` prints the three variables that point the docker CLI (and so ddra) at it. It needs a privileged
# container (Docker in Docker); `down` removes the container and its data volume.
set -eu
NAME=ddra-remote-engine-test
DATA=ddra-remote-engine-test-data
# docker:29.10.2-dind, pinned like every other image (2026-12-17).
IMAGE=docker:29.10.2-dind@sha256:13e787938caa6db4659ffe840640dddf1c406e2cff139d315df75c3407345ca5

case "${1:-}" in
up)
  certs=$(cd "$2" && pwd); port=${3:-23760}
  docker run -d --privileged --name "$NAME" -e DOCKER_TLS_CERTDIR= \
    -v "$DATA:/var/lib/docker" -v "$certs/server:/certs:ro" -p "127.0.0.1:$port:2376" "$IMAGE" \
    dockerd --host=tcp://0.0.0.0:2376 --tlsverify --tlscacert=/certs/ca.pem \
    --tlscert=/certs/server-cert.pem --tlskey=/certs/server-key.pem \
    --no-new-privileges --icc=false >/dev/null  # as deploy/remote-sandbox/daemon.json
  i=0
  until DOCKER_HOST="tcp://localhost:$port" DOCKER_TLS_VERIFY=1 DOCKER_CERT_PATH="$certs/client" \
    docker info >/dev/null 2>&1; do
    i=$((i + 1)); [ "$i" -lt 60 ] || { docker logs --tail 20 "$NAME" >&2; exit 1; }; sleep 1
  done
  echo "export DOCKER_HOST=tcp://localhost:$port DOCKER_TLS_VERIFY=1 DOCKER_CERT_PATH=$certs/client"
  ;;
down)
  docker rm -f "$NAME" >/dev/null 2>&1 || true
  docker volume rm -f "$DATA" >/dev/null
  ;;
*)
  echo "usage: $0 up <cert dir> [port] | down" >&2; exit 2 ;;
esac
