#!/bin/sh
# Run on the sandbox host (as root, or with DOCKER_HOST pointing at it): list every container and fail when one is
# privileged, has a bind mount of a host path, or runs under another runtime than RUNTIME (default runsc). The one
# container allowed on runc is the egress proxy (its pinned image, below; src/ddra/sandbox/egress_proxy.py).
# It is a check you run (by hand or from a timer), not an enforcement: Docker would still start such a container.
# A Docker authorization plugin that refuses them is not built (docs/REMOTE-SANDBOX.md, known gaps).
#   deploy/remote-sandbox/audit-containers.sh            exit 0: clean; 1: findings printed; 2: Docker unreachable
set -eu
RUNTIME=${RUNTIME:-runsc}
PROXY_IMAGE="python:3.14.10-alpine3.23@sha256:f6a7dec95e6205059dccfcb07faca3ca38729ea35df01231caf1d127bacedec8"
ids=$(docker ps -q --no-trunc) || exit 2
bad=0
for id in $ids; do
  line=$(docker inspect --format '{{.Name}}|{{.HostConfig.Runtime}}|{{.HostConfig.Privileged}}|{{.Config.Image}}|{{range .Mounts}}{{.Type}}:{{.Source}} {{end}}' "$id") || continue
  name=${line%%|*}; rest=${line#*|}
  runtime=${rest%%|*}; rest=${rest#*|}
  privileged=${rest%%|*}; rest=${rest#*|}
  image=${rest%%|*}; mounts=${rest#*|}
  [ "$privileged" = "true" ] && { echo "FAIL $name: privileged"; bad=1; }
  case " $mounts" in *" bind:"*) echo "FAIL $name: bind mount ($mounts)"; bad=1 ;; esac
  if [ "$runtime" != "$RUNTIME" ] && [ "$image" != "$PROXY_IMAGE" ]; then
    echo "FAIL $name: runtime ${runtime:-default}, want $RUNTIME"; bad=1
  fi
done
[ "$bad" -eq 0 ] && echo "audit: $(echo "$ids" | grep -c . || true) containers, no findings"
exit "$bad"
