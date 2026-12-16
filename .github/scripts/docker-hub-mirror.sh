#!/usr/bin/env bash
# Send Docker Hub pulls on this runner through Google's mirror of Docker Hub (mirror.gcr.io).
# Anonymous Docker Hub pulls from GitHub-hosted runners get refused at times (toomanyrequests, unauthorized).
# Every image this repo pulls is pinned by digest, so the bytes are the same from either host.
# registry-mirrors is reloadable: dockerd re-reads it on reload, and running containers (service
# containers such as Postgres) keep running.
set -euo pipefail
conf=/etc/docker/daemon.json
current=$(sudo cat "$conf" 2>/dev/null || echo '{}')
echo "$current" | jq '.["registry-mirrors"] = ((.["registry-mirrors"] // []) + ["https://mirror.gcr.io"] | unique)' \
  | sudo tee "$conf" >/dev/null
sudo systemctl reload docker
for _ in $(seq 1 20); do
  docker info --format '{{json .RegistryConfig.Mirrors}}' 2>/dev/null | grep -q 'mirror.gcr.io' && exit 0
  sleep 1
done
echo "registry mirror not active after reload" >&2
exit 1
