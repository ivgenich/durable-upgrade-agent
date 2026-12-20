import itertools

import pytest

from ddra.sandbox import docker_runner
from ddra.sandbox.docker_runner import Completed, Mount, RunSpec, resource_name, run_argv


def _spec(**overrides: object) -> RunSpec:
    fields: dict[str, object] = {
        "name": "ddra-run-1-check",
        "image": "node:24-bookworm-slim",
        "mounts": (Mount("ddra-vol", "/sandbox"), Mount("ddra-deps", "/deps", read_only=True)),
        "script": "npm test; echo $HOME",
        "timeout_s": 30,
    }
    fields.update(overrides)
    return RunSpec(**fields)  # type: ignore[arg-type]


def _pairs(argv: list[str]) -> list[tuple[str, str]]:
    return list(itertools.pairwise(argv))


def test_hardening_flags_present() -> None:
    argv = run_argv(_spec())
    pairs = _pairs(argv)
    for pair in [
        ("--user", "10001:10001"),
        ("--cap-drop", "ALL"),
        ("--security-opt", "no-new-privileges"),
        ("--tmpfs", "/tmp:rw,size=768m,mode=1777"),  # noqa: S108
        ("--pids-limit", "512"),
        ("--memory", str(3 * 1024**3)),
        ("--cpus", "2"),
        ("--network", "none"),
        ("--label", "ddra=1"),
        ("-e", "HOME=/tmp"),
        ("-e", "npm_config_cache=/tmp/.npm"),
        ("-e", "CI=1"),
        ("-v", "ddra-vol:/sandbox"),
        ("-v", "ddra-deps:/deps:ro"),
        ("-w", "/sandbox/repo"),
    ]:
        assert pair in pairs
    assert "--read-only" in argv
    assert "--privileged" not in argv
    assert not any("docker.sock" in a for a in argv)


def test_only_fixed_env_is_passed() -> None:
    argv = run_argv(_spec())
    env = [b for a, b in _pairs(argv) if a == "-e"]
    assert env == ["HOME=/tmp", "npm_config_cache=/tmp/.npm", "CI=1"]
    assert "--env-file" not in argv


def test_command_is_wrapped_in_in_container_timeout() -> None:
    argv = run_argv(_spec())
    image_at = argv.index("node:24-bookworm-slim")
    assert argv[image_at + 1 :] == ["timeout", "-s", "KILL", "30", "sh", "-c", "npm test; echo $HOME"]


def test_install_network_is_explicit() -> None:
    assert ("--network", "bridge") in _pairs(run_argv(_spec(network="bridge")))
    with pytest.raises(ValueError, match="network"):
        run_argv(_spec(network="host"))


@pytest.mark.parametrize("name", ["", "Bad Name", "-x", "a;rm -rf /", "x" * 200])
def test_invalid_names_rejected(name: str) -> None:
    with pytest.raises(ValueError, match="name"):
        run_argv(_spec(name=name))
    with pytest.raises(ValueError, match="name"):
        run_argv(_spec(mounts=(Mount(name, "/sandbox"),)))


def test_bad_timeout_rejected() -> None:
    with pytest.raises(ValueError, match="timeout"):
        run_argv(_spec(timeout_s=0))


def test_resource_names_are_deterministic_and_valid() -> None:
    a = resource_name("Run/ABC 42", "check-1")
    assert a == resource_name("Run/ABC 42", "check-1")
    assert a != resource_name("Run/ABC 42", "check-2")
    assert run_argv(_spec(name=a))
    assert len(resource_name("x" * 500, "y" * 500)) <= 128


def test_run_removes_old_container_first_and_flags_timeouts(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def fake(args: list[str], **_: object) -> Completed:
        calls.append(args)
        return Completed(137, "Killed", 30.2, timed_out=False) if args[0] == "run" else Completed(0, "", 0, False)

    monkeypatch.setattr(docker_runner, "docker", fake)
    result = docker_runner.run(_spec())
    assert calls[0] == ["rm", "-f", "ddra-run-1-check"]
    assert calls[1][0] == "run"
    assert result.timed_out


def test_run_label_is_added_only_when_the_run_is_known() -> None:
    assert ("--label", "ddra.run=ddra:v1:acme/w:1:abc") in _pairs(run_argv(_spec(run_id="ddra:v1:acme/w:1:abc")))
    assert not any(a.startswith("ddra.run=") for a in run_argv(_spec()))


def test_run_keeps_no_daemon_side_log() -> None:
    # R2-01: with Linux's default json-file driver the daemon would store every byte a check prints on its disk.
    assert ("--log-driver", "none") in _pairs(run_argv(_spec()))


def test_run_prints_no_pull_progress() -> None:
    # Shadow basalt#38 (18 Dec 2026): `docker run` pulled the image and its progress on stderr became the tail of
    # the failed install, hiding npm's own error.
    argv = run_argv(_spec())
    assert "--quiet" in argv
    assert argv.index("--quiet") < argv.index(_spec().image)
