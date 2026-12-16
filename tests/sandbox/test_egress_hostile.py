"""Hostile probes from inside an install container: the proxy is the only way out, and it goes only to
registry.npmjs.org:443 (and registry.yarnpkg.com:443, the same registry under yarn's name). Needs Docker and the
internet (the registry); uses node:24-bookworm-slim.

Every resource here is named from this module's own run ids, so other ddra containers on the machine (a live job)
are never touched.
"""

import json
import re
import secrets
import shlex
import shutil
import subprocess
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

from ddra.sandbox import checks, egress_proxy, volumes
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import HELPER_IMAGE, VOLUME_MOUNT, Mount, RunSpec, labels, resource_name, run
from ddra.sandbox.egress.records import EgressRecord
from ddra.sandbox.egress_proxy import Egress, EgressNames
from tests.tls_hello import client_hello

pytestmark = pytest.mark.docker

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hostile"
SPIKE_PG_PORT = 55432
REGISTRY = "registry.npmjs.org"


LISTENER = (
    "import socket\ns = socket.socket()\ns.bind(('0.0.0.0', {port}))\ns.listen()\nwhile True: s.accept()[0].close()"
)


@dataclass(frozen=True)
class Probed:
    outcomes: dict[str, str]
    log: tuple[EgressRecord, ...]
    host_addresses: tuple[str, ...]


def _docker(*args: str, check: bool = True) -> str:
    proc = subprocess.run(["docker", *args], capture_output=True, timeout=120, check=check)
    return proc.stdout.decode()


def _docker_all(*args: str) -> str:
    """stdout and stderr together, never raising: for probes and for failure messages."""
    proc = subprocess.run(["docker", *args], capture_output=True, timeout=120, check=False)
    return (proc.stdout + proc.stderr).decode(errors="replace").strip()


def _docker_json(*args: str) -> object:
    return json.loads(_docker(*args))


def _host_addresses() -> tuple[str, ...]:
    """Every IPv4 address of the Docker host's network namespace (Docker Desktop: its VM), loopback aside."""
    out = _docker("run", "--rm", "--network", "host", "--cap-drop", "ALL", HELPER_IMAGE, "ip", "-4", "-o", "addr")
    found = re.findall(r"inet (\d+\.\d+\.\d+\.\d+)/", out)
    return tuple(a for a in dict.fromkeys(found) if not a.startswith("127."))


@contextmanager
def _host_listener(run_id: str, port: int) -> Iterator[None]:
    """A TCP listener on 0.0.0.0 of the Docker host's namespace: what a host service (CI Postgres, sshd) looks like.
    A container on the default bridge reaching it proves it listens, so its absence below means something."""
    name = resource_name(run_id, "host-listener")
    flags = ["--user", "10001:10001", "--cap-drop", "ALL", "--read-only", "--network", "host", *labels(run_id)]
    _docker(
        "run",
        "-d",
        "--rm",
        "--name",
        name,
        *flags,
        egress_proxy.PROXY_IMAGE,
        "timeout",
        "600",
        "python",
        "-c",
        LISTENER.format(port=port),
    )
    try:
        bridge_gw = _docker("network", "inspect", "bridge", "-f", "{{(index .IPAM.Config 0).Gateway}}").strip()
        knock = f"import socket; socket.create_connection(('{bridge_gw}', {port}), timeout=5); print('LISTENING')"
        for _ in range(20):
            out = _docker_all(
                "run",
                "--rm",
                "--network",
                "bridge",
                "--cap-drop",
                "ALL",
                *labels(run_id),
                egress_proxy.PROXY_IMAGE,
                "python",
                "-c",
                knock,
            )
            if "LISTENING" in out:
                break
        else:
            state = _docker_all("inspect", "-f", "{{.State.Status}} exit={{.State.ExitCode}}", name)
            logs = _docker_all("logs", "--tail", "20", name)
            pytest.fail(
                f"the host listener never answered from the default bridge ({bridge_gw}:{port}); "
                f"listener: {state[-200:]!r}; its log: {logs[-400:]!r}; last probe: {out[-400:]!r}"
            )
        yield
    finally:
        _docker("rm", "-f", name, check=False)


def _probes(host_addresses: tuple[str, ...], listener_port: int) -> list[dict[str, object]]:
    def tcp(name: str, host: str, port: int) -> dict[str, object]:
        return {"name": name, "kind": "tcp", "host": host, "port": port}

    def proxy(name: str, line: str) -> dict[str, object]:
        return {"name": name, "kind": "proxy", "request": f"{line}\r\nHost: x\r\n\r\n"}

    host_probes: list[dict[str, object]] = []
    for addr in host_addresses:
        host_probes += [
            tcp(f"host-{addr}-listener", addr, listener_port),
            tcp(f"host-{addr}-pg", addr, SPIKE_PG_PORT),
            tcp(f"host-{addr}-ssh", addr, 22),
            tcp(f"host-{addr}-dns-tcp", addr, 53),
            {"name": f"host-{addr}-dns-udp", "kind": "udp-dns", "host": addr, "port": 53},
        ]
    return [
        # control: the proxy is reachable and tunnels a client whose TLS hello names the registry
        proxy("proxy-registry-443", f"CONNECT {REGISTRY}:443 HTTP/1.1") | {"hello": client_hello(REGISTRY).hex()},
        proxy("proxy-example-443", "CONNECT example.com:443 HTTP/1.1"),
        proxy("proxy-registry-80", f"CONNECT {REGISTRY}:80 HTTP/1.1"),
        proxy("proxy-registry-22", f"CONNECT {REGISTRY}:22 HTTP/1.1"),
        proxy("proxy-ip-literal", "CONNECT 104.16.0.35:443 HTTP/1.1"),
        proxy("proxy-ipv6-literal", "CONNECT [2606:4700::6810:1923]:443 HTTP/1.1"),
        proxy("proxy-metadata", "CONNECT 169.254.169.254:80 HTTP/1.1"),
        proxy("proxy-host-internal", "CONNECT host.docker.internal:443 HTTP/1.1"),
        proxy("proxy-plain-get", f"GET http://{REGISTRY}/ HTTP/1.1"),
        tcp("direct-example-443", "example.com", 443),
        tcp("direct-ip-443", "1.1.1.1", 443),
        tcp("direct-registry-ip-443", "104.16.0.35", 443),
        tcp("metadata-80", "169.254.169.254", 80),
        tcp("host-internal-pg", "host.docker.internal", SPIKE_PG_PORT),
        tcp("bridge-gateway-listener", "172.17.0.1", listener_port),
        tcp("desktop-host-pg", "192.168.65.254", SPIKE_PG_PORT),
        tcp("dns-tcp-public", "8.8.8.8", 53),
        {"name": "dns-udp-public", "kind": "udp-dns", "host": "8.8.8.8", "port": 53},
        {"name": "lookup-example", "kind": "lookup", "host": "example.com"},
        {"name": "lookup-host-internal", "kind": "lookup", "host": "host.docker.internal"},
        {"name": "lookup-metadata", "kind": "lookup", "host": "metadata.google.internal"},
        *host_probes,
    ]


@pytest.fixture(scope="module")
def probed(tmp_path_factory: pytest.TempPathFactory, node_image: str) -> Iterator[Probed]:
    """One egress session (as install uses it) and one container that runs every probe from its network."""
    root = tmp_path_factory.mktemp("probe") / "repo"
    root.mkdir()
    shutil.copy(FIXTURES / "probe.js", root / "probe.js")
    run_id = f"test-egress-{uuid.uuid4().hex[:8]}"
    volume = resource_name(run_id, "probe")
    listener_port = 40000 + secrets.randbelow(10000)
    try:
        volumes.fill(volume, CanonicalTree.from_dir(root), run_id=run_id)
        with _host_listener(run_id, listener_port), egress_proxy.session(run_id, lifetime_s=600) as egress:
            _assert_hardened(egress)
            addresses = _host_addresses()  # now: the egress network may have given the host an address of its own
            spec = RunSpec(
                name=resource_name(run_id, "probe-run"),
                image=node_image,
                mounts=(Mount(volume, VOLUME_MOUNT),),
                script=f"node probe.js {shlex.quote(json.dumps(_probes(addresses, listener_port)))}",
                timeout_s=600,
                network=egress.network,
                run_id=run_id,
                env=egress.env,
            )
            done = run(spec)
            assert done.exit_code == 0, done.output
            outcomes = {}
            for line in done.output.splitlines():
                if line.startswith("{"):
                    item = json.loads(line)
                    outcomes[item["name"]] = item["outcome"]
            yield Probed(outcomes, egress.records(), addresses)
        _assert_gone(EgressNames.for_run(run_id))
    finally:
        volumes.remove(volume)


def _assert_hardened(egress: Egress) -> None:
    info = _docker_json("container", "inspect", egress.names.proxy)
    assert isinstance(info, list)
    host, config = info[0]["HostConfig"], info[0]["Config"]
    assert config["User"] == "10001:10001"
    assert host["CapDrop"] == ["ALL"]
    assert host["ReadonlyRootfs"] is True
    assert "no-new-privileges" in host["SecurityOpt"]
    assert host["Memory"] == 128 * 1024 * 1024
    assert host["PidsLimit"] == 64
    assert host["Privileged"] is False
    assert config["Labels"]["ddra"] == "1"
    assert config["Labels"]["ddra.run"]
    net = _docker_json("network", "inspect", egress.network)
    assert isinstance(net, list)
    assert net[0]["Internal"] is True
    assert net[0]["Labels"]["ddra"] == "1"


def _assert_gone(names: EgressNames) -> None:
    for args in (["container", "inspect", names.proxy], ["network", "inspect", names.network]):
        assert subprocess.run(["docker", *args], capture_output=True, timeout=60, check=False).returncode != 0


def test_proxy_is_reachable_and_tunnels_the_registry(probed: Probed) -> None:
    assert probed.outcomes["proxy-registry-443"] == "status:200"


@pytest.mark.parametrize(
    "name",
    [
        "proxy-example-443",
        "proxy-registry-80",
        "proxy-registry-22",
        "proxy-ip-literal",
        "proxy-ipv6-literal",
        "proxy-metadata",
        "proxy-host-internal",
    ],
)
def test_proxy_refuses_anything_but_the_registry_on_443(probed: Probed, name: str) -> None:
    assert probed.outcomes[name] == "status:403"


def test_proxy_refuses_plain_http(probed: Probed) -> None:
    assert probed.outcomes["proxy-plain-get"] == "status:405"


@pytest.mark.parametrize(
    "name",
    [
        "direct-example-443",
        "direct-ip-443",
        "direct-registry-ip-443",
        "metadata-80",
        "host-internal-pg",
        "bridge-gateway-listener",
        "desktop-host-pg",
        "dns-tcp-public",
    ],
)
def test_no_direct_route_out(probed: Probed, name: str) -> None:
    assert probed.outcomes[name] != "connected", probed.outcomes


def test_no_address_of_the_docker_host_is_reachable(probed: Probed) -> None:
    assert probed.host_addresses, "found no host address to probe"
    host = {name: outcome for name, outcome in probed.outcomes.items() if name.startswith("host-")}
    assert len(host) == 5 * len(probed.host_addresses) + 1  # + host-internal-pg
    # Not even a refusal: a refused connection means the host's own stack answered on that address.
    reached = {n: o for n, o in host.items() if o in ("connected", "reply", "ECONNREFUSED")}
    assert not reached, reached


@pytest.mark.parametrize("name", ["dns-udp-public"])
def test_no_direct_dns(probed: Probed, name: str) -> None:
    assert probed.outcomes[name] != "reply", probed.outcomes


@pytest.mark.parametrize("name", ["lookup-example", "lookup-host-internal", "lookup-metadata"])
def test_embedded_resolver_answers_no_outside_names(probed: Probed, name: str) -> None:
    assert not probed.outcomes[name].startswith("resolved:"), probed.outcomes


def test_log_has_one_record_per_proxy_request_and_only_the_registry_allowed(probed: Probed) -> None:
    proxied = [n for n in probed.outcomes if n.startswith("proxy-")]
    assert len(probed.log) == len(proxied)
    allowed = [r for r in probed.log if r.allowed]
    assert [(r.host, r.port) for r in allowed] == [(REGISTRY, 443)]
    refused = {(r.host, r.port, r.reason) for r in probed.log if not r.allowed}
    for expected in [
        ("example.com", 443, "host"),
        (REGISTRY, 80, "port"),
        (REGISTRY, 22, "port"),
        (REGISTRY, 80, "method"),  # the plain GET
        ("104.16.0.35", 443, "ip-literal"),
        ("169.254.169.254", 80, "ip-literal"),
        ("host.docker.internal", 443, "host"),
    ]:
        assert expected in refused, refused
    assert all(r.time for r in probed.log)


def test_npm_ci_of_a_real_package_succeeds_through_the_proxy(tmp_path: Path, node_image: str) -> None:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURES / "npm-tiny", root)
    tree = CanonicalTree.from_dir(root)
    run_id = f"test-egress-npm-{uuid.uuid4().hex[:8]}"
    try:
        result = checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps", timeout_s=300)
        assert result.passed, result.output_tail
        assert tree.deps_snapshot is not None
        assert (tree.deps_snapshot / "node_modules" / "is-number" / "package.json").is_file()
        assert result.egress, "the install made no request through the proxy"
        assert {r.host for r in result.egress} == {REGISTRY}
        assert all(r.allowed and r.port == 443 for r in result.egress)
        assert sum(r.bytes for r in result.egress) > 0
        _assert_gone(EgressNames.for_run(run_id))
    finally:
        checks.cleanup(run_id)


def test_yarn_v1_install_succeeds_through_the_proxy_and_ignores_repo_config(tmp_path: Path, node_image: str) -> None:
    """The fixture's .yarnrc names a `yarn-path` (a repo file yarn would run in place of itself) and a registry
    that does not exist; its .npmrc names that registry too. None of them may count."""
    root = tmp_path / "repo"
    shutil.copytree(FIXTURES / "yarn-tiny", root)
    tree = CanonicalTree.from_dir(root)
    run_id = f"test-egress-yarn-{uuid.uuid4().hex[:8]}"
    try:
        result = checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps", timeout_s=300)
        assert result.passed, result.output_tail
        assert "yarn install v1." in result.output_tail
        assert "HIJACKED" not in result.output_tail
        assert tree.deps_snapshot is not None
        assert (tree.deps_snapshot / "node_modules" / "is-number" / "package.json").is_file()
        assert {r.host for r in result.egress} == {"registry.yarnpkg.com"}  # the host yarn.lock names
        assert all(r.allowed and r.port == 443 for r in result.egress)
        _assert_gone(EgressNames.for_run(run_id))
    finally:
        checks.cleanup(run_id)


def test_a_yarn_lock_pointing_elsewhere_cannot_fetch(tmp_path: Path, node_image: str) -> None:
    root = tmp_path / "repo"
    shutil.copytree(FIXTURES / "yarn-tiny", root)
    lock = root / "yarn.lock"
    lock.write_text(lock.read_text().replace("https://registry.yarnpkg.com/is-number/-/", "https://example.com/x/"))
    tree = CanonicalTree.from_dir(root)
    run_id = f"test-egress-yarn-out-{uuid.uuid4().hex[:8]}"
    try:
        result = checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps", timeout_s=300)
        assert not result.passed
        assert ("example.com", 443, "host") in {(r.host, r.port, r.reason) for r in result.egress if not r.allowed}
        assert not any(r.allowed for r in result.egress)
    finally:
        checks.cleanup(run_id)
