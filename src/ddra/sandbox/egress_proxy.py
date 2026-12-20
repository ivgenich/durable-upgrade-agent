"""The install's network: an `--internal` Docker network (no route out) whose only exit is an allowlisting proxy.

Per run, not shared: `session(run_id)` creates the network and the proxy container, yields the proxy's address,
and removes both afterwards. An install runs once per run (or verify key) and takes far longer than the second
it costs to start the proxy, so there is no lock, no reference count, and the proxy's log is that run's alone.
Names come from `resource_name(run_id, ...)` and both carry the `ddra.run` label, so `sandbox.sweep` removes what
a crashed process left behind; the next session for the same run also clears its leftovers first.

The proxy (egress/proxy_program.py, standard library only) runs in a pinned Python image under the same
hardening as `docker_runner.run_argv`: non-root, no capabilities, read-only root, no-new-privileges, memory and
pids limits, a lifetime cap. It stays on runc even when DDRA_SANDBOX_RUNTIME=runsc: it is attached to the
internal network after it starts (`docker network connect`), and that step is not tested under gVisor. It runs
only our program, but install code talks to it (docs/REMOTE-SANDBOX.md, known gaps). It starts on Docker's
default bridge (its way out) and is then attached to the run's
internal network; the install container joins only the internal network and is given the proxy's IP address,
so it needs no DNS (the embedded resolver of an internal network answers no outside names).

The network is `--internal` with the macvlan driver, not bridge. An internal *bridge* network still gives the
host an address on it (the gateway), so a host service listening on 0.0.0.0 (a CI Postgres, sshd, the Docker
Desktop VM) is reachable from the install container; `inhibit_ipv4` did not change that on Docker Desktop. An
internal macvlan network hangs off a dummy link the host has no address on: the containers on it reach each
other and nothing else. Needs the macvlan kernel module (standard on Linux and in Docker Desktop's VM);
rootless Docker has no macvlan.
"""

import ipaddress
import json
import re
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from importlib import resources

from ddra.sandbox import check_limits
from ddra.sandbox.docker_runner import SANDBOX_USER, Completed, docker, labels, resource_name
from ddra.sandbox.egress import proxy_program
from ddra.sandbox.egress.records import EgressRecord, parse_log

PROXY_IMAGE = "python:3.14.10-alpine3.23@sha256:f6a7dec95e6205059dccfcb07faca3ca38729ea35df01231caf1d127bacedec8"
PROXY_PORT = proxy_program.LISTEN_PORT
READY_TIMEOUT_S = 30
PYPI_HOSTS = ("pypi.org", "files.pythonhosted.org")  # a Python install's only way out: the index and its files
_HOST_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,62}\.)+[a-z]{2,63}$")
LOG_LIMIT = 8 * 1024 * 1024  # bytes of `docker logs` read back; the oldest lines go first
# How deploy/remote-sandbox/audit-containers.sh tells the proxy apart: not by name, since resource_name cuts a
# long run id's name before "egress-proxy". The audit still checks every other setting, so the label alone allows
# nothing.
ROLE_LABEL = "ddra.role=egress-proxy"


class EgressError(RuntimeError):
    pass


class NetworkPoolExhaustedError(EgressError):
    """Docker had no free address range for the install's network: other networks hold them all. It clears when
    some are removed (another run's install ends), so the workflow waits and tries again (durable_retry.sandbox)."""


# What Docker says when its address pools are used up. One is the text from the burst test (Docker 29.9.3,
# docs/RESULTS-burst-1.md). The other is not from our runs: issue and forum reports quote it for the same case
# from older Docker releases. Which releases was not checked against Docker's source.
POOL_EXHAUSTED = (
    "all predefined address pools have been fully subnetted",
    "could not find an available, non-overlapping",
)


@dataclass(frozen=True)
class EgressNames:
    network: str
    proxy: str

    @classmethod
    def for_run(cls, run_id: str) -> EgressNames:
        return cls(resource_name(run_id, "egress-net"), resource_name(run_id, "egress-proxy"))


@dataclass(frozen=True)
class Egress:
    names: EgressNames
    proxy_url: str

    @property
    def network(self) -> str:
        return self.names.network

    @property
    def env(self) -> tuple[tuple[str, str], ...]:
        """Proxy settings for npm (and anything else that reads the usual variables). No host is exempt."""
        url = self.proxy_url
        keys = ("npm_config_https_proxy", "npm_config_proxy", "HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")
        return (*((k, url) for k in keys), ("npm_config_noproxy", ""), ("NO_PROXY", ""), ("no_proxy", ""))

    def records(self) -> tuple[EgressRecord, ...]:
        """What the proxy has logged so far: one record per request."""
        result = docker(["logs", self.names.proxy], limit=LOG_LIMIT)
        if result.exit_code != 0 or result.timed_out:
            raise EgressError(f"docker logs {self.names.proxy} failed: {result.output[-500:]}")
        return parse_log(result.output)


def program_source() -> str:
    return resources.files("ddra.sandbox.egress").joinpath("proxy_program.py").read_text(encoding="utf-8")


def network_argv(names: EgressNames, run_id: str) -> list[str]:
    return ["network", "create", "--internal", "--driver", "macvlan", *labels(run_id), names.network]


def proxy_argv(
    names: EgressNames, run_id: str, *, lifetime_s: int, source: str, hosts: tuple[str, ...] = ()
) -> list[str]:
    """`docker run -d` args for the proxy: hardened like run_argv, killed after `lifetime_s` whatever happens.
    `hosts`: the host names it may tunnel to (port 443); empty means its default, registry.npmjs.org."""
    if any(not _HOST_RE.fullmatch(h) for h in hosts):
        raise ValueError(f"invalid allowed host in {hosts!r}")
    argv = ["run", "-d", "--quiet", "--name", names.proxy, *labels(run_id), "--label", ROLE_LABEL]
    argv += ["--user", SANDBOX_USER, "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--read-only"]
    argv += ["--pids-limit", "64", "--memory", "128m", "--memory-swap", "128m", "--cpus", "1"]
    argv += ["--log-driver", "json-file", "--log-opt", "max-size=20m", "--network", "bridge", PROXY_IMAGE]
    return [*argv, "timeout", "-s", "KILL", str(lifetime_s), "python", "-I", "-B", "-c", source, *hosts]


@contextmanager
def session(
    run_id: str, *, lifetime_s: int, attached: tuple[str, ...] = (), hosts: tuple[str, ...] = ()
) -> Iterator[Egress]:
    """The run's internal network and proxy, removed on exit. `attached`: containers of this run that may still
    sit on the network from a crashed attempt (removed before and after, so the network can be removed). `hosts`:
    what the proxy tunnels to (default registry.npmjs.org; a Python install passes PYPI_HOSTS).

    Holds an install slot (check_limits.install_slot) from before the network exists until it is removed, so
    DDRA_MAX_CONCURRENT_INSTALLS bounds the Docker networks installs hold. A network Docker cannot make because its
    address pools are used up raises NetworkPoolExhaustedError, which the workflow waits out (durable_retry.sandbox);
    whatever this attempt made is removed before it is raised, as on every exit."""
    names = EgressNames.for_run(run_id)
    with check_limits.install_slot():
        teardown(names, attached)
        try:
            _create_network(names, run_id)
            _ok(proxy_argv(names, run_id, lifetime_s=lifetime_s, source=program_source(), hosts=hosts))
            _ok(["network", "connect", names.network, names.proxy])
            egress = Egress(names, f"http://{_proxy_ip(names)}:{PROXY_PORT}")
            _wait_ready(names.proxy)
            yield egress
        finally:
            teardown(names, attached)


def teardown(names: EgressNames, attached: tuple[str, ...] = ()) -> None:
    """Remove the proxy (and `attached` containers), then the network. Missing ones are not an error."""
    docker(["rm", "-f", names.proxy, *attached])
    docker(["network", "rm", "-f", names.network])


def _create_network(names: EgressNames, run_id: str) -> None:
    """`docker network create`; a used-up address pool raises NetworkPoolExhaustedError, any other failure
    EgressError."""
    result = docker(network_argv(names, run_id), limit=6000)
    if result.exit_code == 0 and not result.timed_out:
        return
    message = f"docker network create failed (rc {result.exit_code}): {result.output[-800:]}"
    if any(text in result.output for text in POOL_EXHAUSTED):
        raise NetworkPoolExhaustedError(message)
    raise EgressError(message)


def _ok(args: list[str], *, limit: int = 6000) -> Completed:
    result = docker(args, limit=limit)
    if result.exit_code != 0 or result.timed_out:
        raise EgressError(f"docker {args[0]} {args[1]} failed (rc {result.exit_code}): {result.output[-800:]}")
    return result


def _proxy_ip(names: EgressNames) -> str:
    """The proxy's address on the internal network, read from `docker container inspect`."""
    raw = _ok(["container", "inspect", "-f", "{{json .NetworkSettings.Networks}}", names.proxy], limit=1_000_000)
    try:
        networks = json.loads(raw.output)
        return str(ipaddress.IPv4Address(networks[names.network]["IPAddress"]))
    except ValueError, KeyError, TypeError:
        raise EgressError(f"proxy {names.proxy} has no address on {names.network}: {raw.output[-300:]}") from None


def _wait_ready(proxy: str) -> None:
    deadline = time.monotonic() + READY_TIMEOUT_S
    output = ""
    while time.monotonic() < deadline:
        output = docker(["logs", proxy], limit=10_000).output
        if '"event":"ready"' in output:
            return
        time.sleep(0.2)
    raise EgressError(f"proxy {proxy} did not start: {output[-800:]}")
