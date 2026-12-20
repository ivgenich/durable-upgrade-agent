#!/bin/sh
# Run on the sandbox host (as root, or with DOCKER_HOST pointing at it): list every container, running or stopped,
# and fail when one has a setting the sandbox never uses:
#   - privileged; host network, PID, IPC, UTS, cgroup or user namespace; added capabilities; devices; an
#     "unconfined" security option;
#   - a bind mount; a volume whose driver options bind a host path (o=bind, or device=); a volume of a driver
#     other than "local";
#   - a runtime other than RUNTIME (default runsc). The one container allowed on runc is the egress proxy
#     (src/ddra/sandbox/egress_proxy.py), and only when it matches all of its own settings below: its pinned
#     image, the ddra=1 and ddra.role=egress-proxy labels, user 10001:10001, read-only root, all capabilities
#     dropped and no-new-privileges. It is found by that label, not by name: resource_name shortens a long run
#     id's name, and "egress-proxy" is then cut off. Any client with the certificate can set that label or copy
#     all those settings; the most such a copy gets is that one hardened shape (non-root, no capabilities,
#     read-only) under runc.
# Every field is read as JSON, one per line, so no label or path can shift the fields.
# It is a check you run (by hand or from a timer), not an enforcement: Docker would still start such a container.
# It asks the engine, so an engine an attacker controls can lie to it (docs/REMOTE-SANDBOX.md, known gaps).
#   deploy/remote-sandbox/audit-containers.sh            exit 0: clean; 1: findings printed; 2: Docker unreachable
set -eu
RUNTIME=${RUNTIME:-runsc}
PROXY_IMAGE="python:3.14.10-alpine3.23@sha256:f6a7dec95e6205059dccfcb07faca3ca38729ea35df01231caf1d127bacedec8"
ids=$(docker ps -a -q --no-trunc) || exit 2
bad=0
fail() { echo "FAIL $1: $2"; bad=1; }
# The last no-new-privileges entry of a SecurityOpt JSON list: Docker applies the last one.
nnp_last() { printf '%s' "$1" | tr -d '[]"' | tr ',' '\n' | grep '^no-new-privileges' | tail -n 1; }

# One JSON value per line, in this order; then one line per mount: "<type> <json name> <json source>".
F='{{json .Name}}
{{json .HostConfig.Runtime}}
{{json .HostConfig.Privileged}}
{{json .Config.Image}}
{{json .HostConfig.NetworkMode}}
{{json .HostConfig.PidMode}}
{{json .HostConfig.IpcMode}}
{{json .HostConfig.UTSMode}}
{{json .HostConfig.CgroupnsMode}}
{{json .HostConfig.UsernsMode}}
{{json .HostConfig.CapAdd}}
{{json .HostConfig.Devices}}
{{json .HostConfig.SecurityOpt}}
{{json .HostConfig.ReadonlyRootfs}}
{{json .Config.User}}
{{json (index .Config.Labels "ddra")}}
{{json .HostConfig.CapDrop}}
{{json (index .Config.Labels "ddra.role")}}
{{range .Mounts}}{{json .Type}} {{json .Name}} {{json .Source}}
{{end}}'

errf=$(mktemp); trap 'rm -f "$errf"' EXIT
for id in $ids; do
  # stderr apart from stdout: a CLI warning on stderr must not shift the fields.
  if ! out=$(docker container inspect --format "$F" "$id" 2>"$errf"); then
    err=$(cat "$errf")
    case "$(printf '%s' "$err" | tr '[:upper:]' '[:lower:]')" in
      *"no such object"* | *"no such container"*) continue ;;  # removed since the list was read
      *) fail "$id" "cannot be inspected: $err"; continue ;;  # an older engine API, for example: not a pass
    esac
  fi
  n=0; mounts=""
  while IFS= read -r line; do
    n=$((n + 1))
    case $n in
      1) name=$(printf '%s' "$line" | tr -d '"') ;;
      2) runtime=$line ;; 3) privileged=$line ;; 4) image=$line ;; 5) netmode=$line ;; 6) pidmode=$line ;;
      7) ipcmode=$line ;; 8) utsmode=$line ;; 9) cgroupns=$line ;; 10) userns=$line ;; 11) capadd=$line ;;
      12) devices=$line ;; 13) secopt=$line ;; 14) readonly=$line ;; 15) user=$line ;; 16) ddra=$line ;;
      17) capdrop=$line ;; 18) role=$line ;;
      *) [ -n "$line" ] && mounts="$mounts$line
" ;;
    esac
  done <<EOF
$out
EOF
  [ "$privileged" = "true" ] && fail "$name" "privileged"
  [ "$netmode" = '"host"' ] && fail "$name" "host network"
  [ "$pidmode" = '"host"' ] && fail "$name" "host PID namespace"
  [ "$ipcmode" = '"host"' ] && fail "$name" "host IPC namespace"
  [ "$utsmode" = '"host"' ] && fail "$name" "host UTS namespace"
  [ "$cgroupns" = '"host"' ] && fail "$name" "host cgroup namespace"
  [ "$userns" = '"host"' ] && fail "$name" "host user namespace"
  case "$capadd" in null | '[]') ;; *) fail "$name" "added capabilities $capadd" ;; esac
  case "$devices" in null | '[]') ;; *) fail "$name" "devices" ;; esac
  case "$secopt" in *unconfined*) fail "$name" "unconfined security option $secopt" ;; esac
  while IFS=' ' read -r mtype mname _rest; do
    [ -n "$mtype" ] || continue
    case "$mtype" in
      '"bind"') fail "$name" "bind mount" ;;
      '"volume"')
        vol=$(printf '%s' "$mname" | tr -d '"')
        info=$(docker volume inspect --format '{{json .Driver}} {{json .Options}}' -- "$vol") ||
          { fail "$name" "volume $vol cannot be inspected"; continue; }
        case "$info" in '"local" '*) ;; *) fail "$name" "volume $vol has a non-local driver" ;; esac
        case "$info" in
          *'"o":"bind'* | *'"o":"'*',bind'* | *'"device":'*) fail "$name" "volume $vol binds a host path" ;;
        esac ;;
      '"tmpfs"') ;;
      *) fail "$name" "mount of type $mtype" ;;
    esac
  done <<EOF
$mounts
EOF
  if [ "$runtime" != "\"$RUNTIME\"" ]; then
    proxy=no
    [ "$role" = '"egress-proxy"' ] && [ "$image" = "\"$PROXY_IMAGE\"" ] && [ "$ddra" = '"1"' ] &&
      [ "$user" = '"10001:10001"' ] && [ "$readonly" = "true" ] && [ "$capdrop" = '["ALL"]' ] &&
      case "$(nnp_last "$secopt")" in
        no-new-privileges | no-new-privileges:true | no-new-privileges=true) true ;;
        *) false ;;
      esac && proxy=yes
    [ "$proxy" = "yes" ] || fail "$name" "runtime $runtime, want $RUNTIME"
  fi
done
[ "$bad" -eq 0 ] && echo "audit: $(echo "$ids" | grep -c . || true) containers, no findings"
exit "$bad"
