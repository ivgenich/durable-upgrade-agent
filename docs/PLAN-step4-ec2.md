# Plan: the remote sandbox on two EC2 VMs (ROADMAP step 4)

**Status: run on 20 December 2026, with the owner's approval.** All five checks passed; the audit's proxy rule
was wrong and is fixed (PR #63). The run also did one real repair through the stack. Record:
[ec2-two-host-2026-12-20.json](../results/live/ec2-two-host-2026-12-20.json).
Differences from the commands below: certificates made with `DAYS=10` (to fire the expiry alert),
`shutdown -h +300`, and a real App and model for the repair. Written 17 December 2026.

## What it checks

The step 4 setup on two real hosts instead of one Mac:

1. The compose `remote` profile on a service host, with the sandbox on a second host over mutual TLS, comes up
   healthy, with `sandbox_runtime` `ok` under `DDRA_REQUIRE_SANDBOX_RUNTIME=runsc` (the check asks the remote
   engine).
2. `tests/e2e/test_pr_flow.py` and `tests/sandbox` pass with the service host's `docker` CLI pointed at the
   sandbox host, under gVisor. The service host's own Docker shows no `ddra=1` resource during those runs.
3. Every container on the sandbox host but the egress proxy runs under `runsc`, the helpers included
   (`deploy/remote-sandbox/audit-containers.sh` during the tests, and `docker inspect`).
4. The sandbox host cannot open a connection to the service host (ports 22, 8000, 5432).
5. The alert timer sends through a stub command when the service is stopped.

Stand-in App values only (a generated key, a fake API key), webhook mode with the catch-up off: no GitHub or
model call. The tests use a fake GitHub and a scripted model ($0).

## The machines

| Role | Type | vCPU / memory | Why |
|---|---|---|---|
| service host | `t4g.medium` | 2 / 4 GiB | the service and Postgres in compose; no repo code runs here |
| sandbox host | `t4g.large` | 2 / 8 GiB | one check holds up to 3 GB plus its 2 GB work area ([LINUX.md](LINUX.md#1-the-vm)) |

Both: region `eu-central-1` (Frankfurt, as the 16 December single-host run), the Ubuntu 24.04 arm64 image from
Canonical, 30 GB gp3, the default VPC, no instance role. The instance metadata service (IMDS) takes IMDSv2 only,
with a hop limit of 1, so a container cannot get a token. Once the sandbox host is set up, its metadata endpoint
is turned off (below): nothing on it needs it after boot. Each one powers itself off after 4 hours and is then
terminated (`shutdown -h +240` with `instance-initiated-shutdown-behavior terminate`), in case the teardown is
missed.

**The default VPC.** The plan uses the region's default VPC: its subnets are public and give each instance a
public IPv4 address, which the SSH steps use. An account may have no default VPC (deleted, or never made in older
accounts). Then `VPC` below is `None`: create one with `aws ec2 create-default-vpc`, or pass your own VPC and a
public subnet (`--subnet-id`) to `run-instances`. Do not run this in a VPC that holds other workloads: the
security groups below are the only fence between these hosts and them.

## Cost

On-demand Linux prices in EU (Frankfurt), from AWS's public price file behind the EC2 on-demand pricing page
(`https://b0.p.awsstatic.com/pricing/2.0/meteredUnitMaps/ec2/USD/current/ec2-ondemand-without-sec-sel/EU%20(Frankfurt)/Linux/index.json`,
published 2026-12-17T00:26:33Z, read 17 December 2026):

| Item | Rate | Hours | Cost |
|---|---|---|---|
| `t4g.medium` | $0.0384 per hour | 4 | $0.1536 |
| `t4g.large` | $0.0768 per hour | 4 | $0.3072 |
| **Instances, at most** | | | **$0.4608** |

Four hours is the self-termination limit, so the instance cost cannot pass this. Not in the table: two 30 GB gp3
volumes and two public IPv4 addresses for the same hours, and data transfer (image pulls and npm downloads come
in, which AWS does not charge; little goes out). Their rates were not read from a source here: check
aws.amazon.com/ebs/pricing and aws.amazon.com/vpc/pricing ("Public IPv4 address") before approving.

## Commands

On the owner's machine, with AWS CLI credentials for the account. `$ME` is the owner's address.

```sh
export AWS_REGION=eu-central-1
ME=$(curl -s https://checkip.amazonaws.com)/32
AMI=$(aws ssm get-parameters --names /aws/service/canonical/ubuntu/server/24.04/stable/current/arm64/hvm/ebs-gp3/ami-id \
  --query 'Parameters[0].Value' --output text)
VPC=$(aws ec2 describe-vpcs --filters Name=isDefault,Values=true --query 'Vpcs[0].VpcId' --output text)

SG_SVC=$(aws ec2 create-security-group --group-name ddra-step4-service --description "ddra step 4 service host" \
  --vpc-id "$VPC" --query GroupId --output text)
SG_SBX=$(aws ec2 create-security-group --group-name ddra-step4-sandbox --description "ddra step 4 sandbox host" \
  --vpc-id "$VPC" --query GroupId --output text)
aws ec2 authorize-security-group-ingress --group-id "$SG_SVC" --protocol tcp --port 22 --cidr "$ME"
aws ec2 authorize-security-group-ingress --group-id "$SG_SBX" --protocol tcp --port 22 --cidr "$ME"
aws ec2 authorize-security-group-ingress --group-id "$SG_SBX" --protocol tcp --port 2376 --source-group "$SG_SVC"
# Nothing allows the sandbox host into the service host.

aws ec2 create-key-pair --key-name ddra-step4 --key-type ed25519 --query KeyMaterial --output text > ddra-step4.pem
chmod 600 ddra-step4.pem

launch() {  # name type security-group
  aws ec2 run-instances --image-id "$AMI" --instance-type "$2" --key-name ddra-step4 --security-group-ids "$3" \
    --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=30,VolumeType=gp3,DeleteOnTermination=true}' \
    --metadata-options HttpTokens=required,HttpPutResponseHopLimit=1 --instance-initiated-shutdown-behavior terminate \
    --user-data '#!/bin/sh
shutdown -h +240' \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=$1},{Key=ddra-step4,Value=1}]" \
    --query 'Instances[0].InstanceId' --output text
}
SVC=$(launch ddra-step4-service t4g.medium "$SG_SVC")
SBX=$(launch ddra-step4-sandbox t4g.large "$SG_SBX")
aws ec2 wait instance-running --instance-ids "$SVC" "$SBX"
aws ec2 describe-instances --instance-ids "$SVC" "$SBX" \
  --query 'Reservations[].Instances[].[Tags[?Key==`Name`]|[0].Value,PublicIpAddress,PrivateIpAddress,PrivateDnsName]' --output table
```

**Certificates**, on the owner's machine, for the sandbox host's private name and address:

```sh
deploy/remote-sandbox/make-certs.sh ./step4-tls DNS:<sandbox private DNS> IP:<sandbox private IP>
scp -i ddra-step4.pem step4-tls/server/* ubuntu@<sandbox public IP>:
scp -i ddra-step4.pem step4-tls/client/* ubuntu@<service public IP>:
```

**Sandbox host** (`ssh -i ddra-step4.pem ubuntu@<sandbox public IP>`): [LINUX.md](LINUX.md) step 2 (Docker and
gVisor), then [REMOTE-SANDBOX.md](REMOTE-SANDBOX.md#set-it-up) step 2 with the files from the home folder and
`deploy/remote-sandbox/` from a clone at the commit under test: `daemon.json` with the private address, and the
`ufw` rules (SSH from `$ME`, 2376 from the service host's private address). The security groups and `ufw` both
apply; the run checks the pair, not each alone. Then, on the owner's machine, turn the sandbox host's metadata
endpoint off:

```sh
SBX=$(aws ec2 describe-instances --filters Name=tag:Name,Values=ddra-step4-sandbox Name=instance-state-name,Values=running \
  --query 'Reservations[].Instances[].InstanceId' --output text)
aws ec2 modify-instance-metadata-options --instance-id "$SBX" --http-endpoint disabled
```

**Service host** (`ssh -i ddra-step4.pem ubuntu@<service public IP>`):

```sh
# Docker Engine as in LINUX.md step 2, without runsc. uv (the version the image uses) for the tests:
curl -LsSf https://astral.sh/uv/0.13.17/install.sh | sh && . ~/.local/bin/env
# The service's checkout, root-owned, for the image and the compose file.
sudo git clone https://github.com/ivgenich/durable-upgrade-agent /opt/ddra && cd /opt/ddra
sudo git checkout <commit under test>
sudo docker build -f deploy/image/Dockerfile -t ddra:local .
# The client files: a copy for the service, root-owned; the originals stay in ~/tls-test for the tests.
mkdir -m 0700 ~/tls-test && mv ~/ca.pem ~/cert.pem ~/key.pem ~/tls-test/
sudo install -d -m 0755 /etc/ddra/docker-tls
sudo install -o root -g 10100 -m 0640 ~/tls-test/ca.pem ~/tls-test/cert.pem ~/tls-test/key.pem /etc/ddra/docker-tls/
# /etc/ddra files as in deploy/compose/README.md "Files", with stand-in App values, DDRA_INGEST=webhook,
# DDRA_WEBHOOK_CATCH_UP_S=0, DDRA_SANDBOX_RUNTIME=runsc, DDRA_REQUIRE_SANDBOX_RUNTIME=runsc,
# DDRA_PROFILE=remote, DDRA_SANDBOX_DOCKER_HOST=tcp://<sandbox private DNS>:2376, and a stub alert command:
#   DDRA_ALERT_COMMAND=sh -c 'cat >> /var/lib/ddra/alert-out.txt'
c="sudo docker compose --env-file /etc/ddra/compose.env -f /opt/ddra/deploy/compose/compose.yaml --profile remote"
$c up -d --wait
curl -s http://127.0.0.1:8000/healthz                       # 1: 200, sandbox_runtime ok

# 2: the tests, from a checkout of your own (the venv must be yours), against the sandbox engine, with a
# throwaway Postgres for the tests.
git clone https://github.com/ivgenich/durable-upgrade-agent ~/ddra && cd ~/ddra && git checkout <commit under test>
uv sync --locked
sudo docker run -d --name ddra-test-pg -e POSTGRES_PASSWORD=ddra -p 127.0.0.1:55432:5432 \
  mirror.gcr.io/library/postgres:19@sha256:4ea94de574c17f0372722806c949757050fbb1cd7648410fe45d6bba275cc00e
sudo docker events --filter label=ddra=1 > ~/local-events.txt &   # this host's own engine: must stay empty
EVENTS=$!
export DOCKER_HOST=tcp://<sandbox private DNS>:2376 DOCKER_TLS_VERIFY=1 DOCKER_CERT_PATH=$HOME/tls-test
export DDRA_TEST_DATABASE_URL=postgresql://postgres:ddra@127.0.0.1:55432/postgres DDRA_REQUIRE_DOCKER=1
export DDRA_SANDBOX_RUNTIME=runsc
uv run pytest tests/e2e/test_pr_flow.py tests/sandbox -q
sudo kill "$EVENTS"; wc -l ~/local-events.txt                     # 0 lines
unset DOCKER_HOST DOCKER_TLS_VERIFY DOCKER_CERT_PATH
sudo docker rm -f ddra-test-pg
```

On the sandbox host during the tests, several times: `sudo /opt/ddra/deploy/remote-sandbox/audit-containers.sh`
(3: no findings; every container but the egress proxy on `runsc`). From
the sandbox host: `nc -zvw3 <service private IP> 22`, `8000` and `5432` must all time out (4). On the service
host: install `deploy/compose/systemd/ddra-compose-alert.*`, enable the timer, stop `ddra-remote`, wait 5 minutes,
and read `/var/lib/ddra/alert-out.txt` in the `ddra-state` volume (5).

## Teardown

Everything is found again by its tag or name, not by shell variables from the launch, so this works from a new
shell too.

```sh
export AWS_REGION=eu-central-1
IDS=$(aws ec2 describe-instances --filters Name=tag:ddra-step4,Values=1 \
  Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text)
[ -z "$IDS" ] || { aws ec2 terminate-instances --instance-ids $IDS && aws ec2 wait instance-terminated --instance-ids $IDS; }
sg() { aws ec2 describe-security-groups --filters Name=group-name,Values="$1" --query 'SecurityGroups[0].GroupId' --output text; }
aws ec2 delete-security-group --group-id "$(sg ddra-step4-sandbox)"   # before the service group, which it refers to
aws ec2 delete-security-group --group-id "$(sg ddra-step4-service)"
aws ec2 delete-key-pair --key-name ddra-step4 && rm -f ddra-step4.pem
rm -r step4-tls                                       # the CA key too: these certificates were for this run only
# All three must print nothing:
aws ec2 describe-instances --filters Name=tag:ddra-step4,Values=1 \
  Name=instance-state-name,Values=pending,running,stopping,stopped --query 'Reservations[].Instances[].InstanceId' --output text
aws ec2 describe-security-groups --filters Name=group-name,Values=ddra-step4-service,ddra-step4-sandbox \
  --query 'SecurityGroups[].GroupId' --output text
aws ec2 describe-key-pairs --filters Name=key-name,Values=ddra-step4 --query 'KeyPairs[].KeyName' --output text
```

The volumes go with the instances (`DeleteOnTermination=true`). The results go into
[REMOTE-SANDBOX.md](REMOTE-SANDBOX.md#what-was-tested) and the ROADMAP step 4 bullet.
