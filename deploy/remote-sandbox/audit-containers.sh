#!/bin/sh
# Run on the sandbox host (as root, or with DOCKER_HOST pointing at it): list every container, running or stopped,
# and fail when one has a setting the sandbox never uses:
#   - privileged; host network, PID, IPC or user namespace; added capabilities; devices; an "unconfined" security
#     option;
#   - a bind mount, or a volume whose driver options bind a host path (o=bind, or device=);
#   - a runtime other than RUNTIME (default runsc). The one container allowed on runc is the egress proxy
#     (src/ddra/sandbox/egress_proxy.py), and only when it matches all of its own settings below: its pinned
#     image, the ddra=1 label, a ddra-...-egress-proxy-... name, user 10001:10001, read-only root, all
#     capabilities dropped and no-new-privileges.
# It is a check you run (by hand or from a timer), not an enforcement: Docker would still start such a container.
# It asks the engine, so an engine an attacker controls can lie to it (docs/REMOTE-SANDBOX.md, known gaps).
#   deploy/remote-sandbox/audit-containers.sh            exit 0: clean; 1: findings printed; 2: Docker unreachable
set -eu
RUNTIME=${RUNTIME:-runsc}
PROXY_IMAGE="python:3.14.10-alpine3.23@sha256:f6a7dec95e6205059dccfcb07faca3ca38729ea35df01231caf1d127bacedec8"
ids=$(docker ps -a -q --no-trunc) || exit 2
bad=0
fail() { echo "FAIL $1: $2"; bad=1; }

F='{{.Name}}|{{.HostConfig.Runtime}}|{{.HostConfig.Privileged}}|{{.Config.Image}}'
F="$F"'|{{.HostConfig.NetworkMode}}|{{.HostConfig.PidMode}}|{{.HostConfig.IpcMode}}|{{.HostConfig.UsernsMode}}'
F="$F"'|{{len .HostConfig.CapAdd}}|{{len .HostConfig.Devices}}|{{join .HostConfig.SecurityOpt ","}}'
F="$F"'|{{.HostConfig.ReadonlyRootfs}}|{{.Config.User}}|{{index .Config.Labels "ddra"}}|{{join .HostConfig.CapDrop ","}}'
F="$F"'|{{range .Mounts}}{{.Type}}:{{if eq .Type "volume"}}{{.Name}}{{else}}{{.Source}}{{end}} {{end}}'

for id in $ids; do
  line=$(docker inspect --format "$F" "$id") || continue
  IFS='|' read -r name runtime privileged image netmode pidmode ipcmode userns capadd devices secopt \
    readonly user ddra capdrop mounts <<EOF
$line
EOF
  [ "$privileged" = "true" ] && fail "$name" "privileged"
  [ "$netmode" = "host" ] && fail "$name" "host network"
  [ "$pidmode" = "host" ] && fail "$name" "host PID namespace"
  [ "$ipcmode" = "host" ] && fail "$name" "host IPC namespace"
  [ "$userns" = "host" ] && fail "$name" "host user namespace"
  [ "$capadd" != "0" ] && fail "$name" "added capabilities"
  [ "$devices" != "0" ] && fail "$name" "devices"
  case "$secopt" in *unconfined*) fail "$name" "unconfined security option ($secopt)" ;; esac
  for m in $mounts; do
    case "$m" in
      bind:*) fail "$name" "bind mount (${m#bind:})" ;;
      volume:*)
        opts=$(docker volume inspect --format '{{range $k, $v := .Options}}{{$k}}={{$v}} {{end}}' "${m#volume:}") ||
          { fail "$name" "volume ${m#volume:} cannot be inspected"; continue; }
        case " $opts" in *" o=bind"* | *",bind"* | *" device="*) fail "$name" "volume ${m#volume:} binds a host path ($opts)" ;; esac ;;
    esac
  done
  if [ "$runtime" != "$RUNTIME" ]; then
    proxy=no
    case "$name" in
      /ddra-*-egress-proxy-*)
        [ "$image" = "$PROXY_IMAGE" ] && [ "$ddra" = "1" ] && [ "$user" = "10001:10001" ] && [ "$readonly" = "true" ] &&
          [ "$capdrop" = "ALL" ] && case "$secopt" in *no-new-privileges*) true ;; *) false ;; esac && proxy=yes ;;
    esac
    [ "$proxy" = "yes" ] || fail "$name" "runtime ${runtime:-default}, want $RUNTIME"
  fi
done
[ "$bad" -eq 0 ] && echo "audit: $(echo "$ids" | grep -c . || true) containers, no findings"
exit "$bad"
