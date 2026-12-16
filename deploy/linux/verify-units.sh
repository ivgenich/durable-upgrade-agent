#!/bin/sh
# Check the unit files with systemd-analyze verify, in a throwaway Ubuntu 24.04 container. Needs Docker; changes
# nothing on the host. Usage: deploy/linux/verify-units.sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
docker run --rm -v "$here/systemd:/units:ro" ubuntu:24.04 sh -euc '
  apt-get update -qq >/dev/null && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq systemd >/dev/null
  # The units name a user, a group and files that exist only on a set-up host: make stand-ins.
  useradd --system ddra && groupadd --system docker
  mkdir -p /opt/ddra/.venv/bin /etc/ddra/credentials /etc/systemd/system
  for b in ddra-serve ddra-mac; do printf "#!/bin/sh\n" > /opt/ddra/.venv/bin/$b; chmod +x /opt/ddra/.venv/bin/$b; done
  touch /etc/ddra/ddra.env /etc/ddra/db.env /etc/ddra/secrets.env /etc/ddra/credentials/github-app.pem
  printf "[Unit]\nDescription=stand-in\n[Service]\nExecStart=/bin/true\n" > /etc/systemd/system/docker.service
  cp /units/* /etc/systemd/system/
  cd /etc/systemd/system
  systemd-analyze --version | head -1
  systemd-analyze verify ddra-serve.service ddra-backup.service ddra-backup.timer ddra-report.service ddra-report.timer
  echo "verify: ok"
'
