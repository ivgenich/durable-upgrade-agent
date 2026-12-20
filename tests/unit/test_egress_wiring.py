"""How the install is wired to its proxy, without Docker: argv, names, labels, env, teardown, and the sweep."""

import itertools
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from ddra.sandbox import checks, docker_runner, egress_proxy, volumes
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.docker_runner import Completed, RunSpec, resource_name, run_argv
from ddra.sandbox.egress.records import EgressRecord
from ddra.sandbox.egress_proxy import Egress, EgressNames
from ddra.sandbox.sweep import sweep
from tests.fakes.docker_sweep import FakeDocker, FakeRuns

RUN = "ddra:v1:acme/widget:7:" + "a" * 40


def _pairs(argv: list[str]) -> list[tuple[str, str]]:
    return list(itertools.pairwise(argv))


def test_names_are_deterministic_per_run() -> None:
    names = EgressNames.for_run(RUN)
    assert names == EgressNames(resource_name(RUN, "egress-net"), resource_name(RUN, "egress-proxy"))
    assert names.network != EgressNames.for_run(RUN + "x").network


def test_network_is_internal_and_labelled() -> None:
    argv = egress_proxy.network_argv(EgressNames.for_run(RUN), RUN)
    assert argv[:3] == ["network", "create", "--internal"]
    assert ("--driver", "macvlan") in _pairs(argv)  # an internal bridge would give the host an address on it
    assert ("--label", "ddra=1") in _pairs(argv)
    assert ("--label", f"ddra.run={RUN}") in _pairs(argv)


def test_proxy_container_is_hardened_and_pinned() -> None:
    names = EgressNames.for_run(RUN)
    argv = egress_proxy.proxy_argv(names, RUN, lifetime_s=700, source="print(1)")
    pairs = _pairs(argv)
    for pair in [
        ("--name", names.proxy),
        ("--label", "ddra=1"),
        ("--label", f"ddra.run={RUN}"),
        ("--label", "ddra.role=egress-proxy"),  # the audit script finds the proxy by this label, not its name
        ("--user", "10001:10001"),
        ("--cap-drop", "ALL"),
        ("--security-opt", "no-new-privileges"),
        ("--pids-limit", "64"),
        ("--memory", "128m"),
        ("--memory-swap", "128m"),
        ("--network", "bridge"),
    ]:
        assert pair in pairs
    assert "--read-only" in argv
    assert "--privileged" not in argv
    assert not any("docker.sock" in a for a in argv)
    assert "-e" not in argv  # no environment
    assert "-v" not in argv  # no mounts: the program travels in argv
    assert "@sha256:" in egress_proxy.PROXY_IMAGE
    image_at = argv.index(egress_proxy.PROXY_IMAGE)
    assert argv[image_at + 1 :] == ["timeout", "-s", "KILL", "700", "python", "-I", "-B", "-c", "print(1)"]


def test_program_source_is_the_shipped_module() -> None:
    source = egress_proxy.program_source()
    assert 'ALLOWED_HOSTS = ("registry.npmjs.org", "registry.yarnpkg.com")' in source
    compile(source, "proxy_program", "exec")


def test_proxy_env_leaves_no_host_unproxied() -> None:
    env = dict(Egress(EgressNames.for_run(RUN), "http://172.30.0.2:3128").env)
    for key in ("npm_config_https_proxy", "npm_config_proxy", "HTTPS_PROXY", "https_proxy"):
        assert env[key] == "http://172.30.0.2:3128"
    assert env["npm_config_noproxy"] == env["NO_PROXY"] == env["no_proxy"] == ""


def test_run_argv_accepts_only_known_networks() -> None:
    spec = RunSpec("ddra-x", "node:24", (), "true", 10, network=EgressNames.for_run(RUN).network)
    assert ("--network", spec.network) in _pairs(run_argv(spec))
    for bad in ("host", "container:abc", "other-net", "ddra-Bad Name"):
        with pytest.raises(ValueError, match="network"):
            run_argv(RunSpec("ddra-x", "node:24", (), "true", 10, network=bad))


def test_install_runs_on_the_egress_network_through_the_proxy(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    seen: dict[str, object] = {}
    record = EgressRecord("t", "registry.npmjs.org", 443, True, 100)

    @contextmanager
    def fake_session(run_id: str, *, lifetime_s: int, attached: tuple[str, ...] = ()) -> Iterator[Egress]:
        seen["session"] = (run_id, lifetime_s, attached)
        yield Egress(EgressNames.for_run(run_id), "http://172.30.0.2:3128")
        seen["closed"] = True

    def fake_run(spec: RunSpec) -> Completed:
        seen["argv"] = run_argv(spec)
        return Completed(1, "fail", 0.1, False)

    monkeypatch.setattr(volumes, "fill", lambda *a, **k: None)
    monkeypatch.setattr(checks, "run", fake_run)
    monkeypatch.setattr(egress_proxy, "session", fake_session)
    monkeypatch.setattr(Egress, "records", lambda self: (record,))
    tree = CanonicalTree({"package.json": BaseFile(b"{}", sha256(b"{}"), False)}, {})
    result = checks.install(tree, run_id=RUN, image="node:24", snapshot_dir=tmp_path, timeout_s=100)
    assert seen["session"] == (RUN, 100 + 2 * docker_runner.HOST_GRACE_S, (resource_name(RUN, "install"),))
    assert seen["closed"] is True
    pairs = _pairs(seen["argv"])  # type: ignore[arg-type]
    assert ("--network", EgressNames.for_run(RUN).network) in pairs
    assert ("--network", "bridge") not in pairs
    assert ("-e", "npm_config_https_proxy=http://172.30.0.2:3128") in pairs
    assert ("-e", "npm_config_userconfig=/ddra-none/user-npmrc") in pairs
    assert result.egress == (record,)
    assert not result.passed


def test_session_tears_down_even_when_startup_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake_docker(args: list[str], **_: object) -> Completed:
        calls.append(args)
        return Completed(1, "boom", 0.0, False) if args[:2] == ["run", "-d"] else Completed(0, "", 0.0, False)

    monkeypatch.setattr(egress_proxy, "docker", fake_docker)
    names = EgressNames.for_run(RUN)
    with pytest.raises(egress_proxy.EgressError), egress_proxy.session(RUN, lifetime_s=10, attached=("ddra-i",)):
        pytest.fail("session must not start")
    teardown = [["rm", "-f", names.proxy, "ddra-i"], ["network", "rm", "-f", names.network]]
    assert calls[:2] == teardown  # leftovers of a crashed attempt go first
    assert calls[-2:] == teardown


def test_sweep_removes_a_dead_runs_network_after_its_containers() -> None:
    docker = FakeDocker()
    names = EgressNames.for_run(RUN)
    old = (datetime(2026, 12, 13, tzinfo=UTC) - timedelta(days=1)).isoformat()
    docker.add_network("n1", names.network, old, run_key=RUN)
    docker.add_container("c1", names.proxy, old, run_key=RUN)
    sweep(FakeRuns({RUN: True}).as_conn(), docker_fn=docker, now=datetime(2026, 12, 13, tzinfo=UTC))
    assert docker.removed == [names.proxy, names.network]


def test_sweep_spares_an_active_runs_network() -> None:
    docker = FakeDocker()
    docker.add_network("n1", EgressNames.for_run(RUN).network, "2026-12-01T00:00:00Z", run_key=RUN)
    sweep(FakeRuns({RUN: False}).as_conn(), docker_fn=docker, now=datetime(2026, 12, 13, tzinfo=UTC))
    assert docker.removed == []
