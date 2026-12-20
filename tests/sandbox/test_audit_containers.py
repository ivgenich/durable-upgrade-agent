"""deploy/remote-sandbox/audit-containers.sh against a real Docker daemon, on containers this test creates.

The audit lists every container on the engine, so other containers (a live run, a Postgres) may have findings
too; only the lines about this test's containers are checked. The containers are created, never started: the
audit reads stopped ones as well. RUNTIME=runsc while the engine runs runc, so every container here is off the
wanted runtime, and only a container that matches all of the proxy's settings may pass.
"""

import os
import subprocess
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from ddra.sandbox import egress_proxy
from ddra.sandbox.egress_proxy import EgressNames

pytestmark = [pytest.mark.docker, pytest.mark.integration]

AUDIT = Path(__file__).parents[2] / "deploy" / "remote-sandbox" / "audit-containers.sh"


@pytest.fixture
def created() -> Iterator[list[str]]:
    names: list[str] = []
    yield names
    if names:
        subprocess.run(["docker", "rm", "-f", *names], capture_output=True, timeout=60, check=False)


def _create(argv: list[str], names: list[str]) -> str:
    """`docker create` with the args of a `docker run -d` argv; returns the container name."""
    assert argv[:2] == ["run", "-d"]
    name = argv[argv.index("--name") + 1]
    names.append(name)
    proc = subprocess.run(["docker", "create", *argv[2:]], capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr[-500:]
    return name


def _findings(name: str) -> list[str]:
    env = {**os.environ, "RUNTIME": "runsc"}
    proc = subprocess.run(["sh", str(AUDIT)], capture_output=True, text=True, timeout=300, check=False, env=env)
    assert proc.returncode in (0, 1), f"audit could not run (rc {proc.returncode}): {proc.stderr[-500:]}"
    return [line for line in proc.stdout.splitlines() if line.startswith(f"FAIL /{name}:")]


def _proxy_argv(run_id: str) -> list[str]:
    return egress_proxy.proxy_argv(EgressNames.for_run(run_id), run_id, lifetime_s=60, source="print(1)")


def test_proxy_of_a_long_run_id_passes(created: list[str]) -> None:
    run_id = f"ddra:v1:acme/widget:7:{uuid.uuid4().hex}{uuid.uuid4().hex[:8]}:g1"  # a real id's shape
    name = _create(_proxy_argv(run_id), created)
    assert "egress-proxy" not in name  # resource_name cut it off: the audit must not need it
    assert _findings(name) == []


def test_role_label_with_root_user_is_flagged(created: list[str]) -> None:
    argv = _proxy_argv(f"audit-test-{uuid.uuid4().hex[:8]}")
    argv[argv.index("--user") + 1] = "0:0"
    name = _create(argv, created)
    assert egress_proxy.ROLE_LABEL in argv  # the label is there; the root user must still fail it
    assert any("runtime" in line for line in _findings(name))


def test_role_label_without_read_only_root_is_flagged(created: list[str]) -> None:
    argv = _proxy_argv(f"audit-test-{uuid.uuid4().hex[:8]}")
    argv.remove("--read-only")
    name = _create(argv, created)
    assert any("runtime" in line for line in _findings(name))


def test_proxy_settings_with_a_near_miss_role_label_are_flagged(created: list[str]) -> None:
    argv = _proxy_argv(f"audit-test-{uuid.uuid4().hex[:8]}")
    argv[argv.index(egress_proxy.ROLE_LABEL)] = "ddra.role=egress-proxy|x"  # the value must match whole
    name = _create(argv, created)
    assert any("runtime" in line for line in _findings(name))


def _image_id() -> str:
    proc = subprocess.run(
        ["docker", "image", "inspect", "--format", "{{.Id}}", egress_proxy.PROXY_IMAGE],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr[-500:]
    return proc.stdout.strip()


def _unpinned(argv: list[str]) -> None:  # the same image, named by its ID: not the pinned reference
    argv[argv.index(egress_proxy.PROXY_IMAGE)] = _image_id()


def _other_ddra_label(argv: list[str]) -> None:
    argv[argv.index("ddra=1")] = "ddra=2"


def _one_cap_dropped(argv: list[str]) -> None:
    argv[argv.index("--cap-drop") + 1] = "NET_RAW"


def _no_nnp(argv: list[str]) -> None:
    i = argv.index("no-new-privileges")
    del argv[i - 1 : i + 1]


@pytest.mark.parametrize("change", [_unpinned, _other_ddra_label, _one_cap_dropped, _no_nnp])
def test_role_label_with_one_proxy_setting_wrong_is_flagged(
    change: Callable[[list[str]], None], created: list[str]
) -> None:
    argv = _proxy_argv(f"audit-test-{uuid.uuid4().hex[:8]}")
    change(argv)
    name = _create(argv, created)
    assert any("runtime" in line for line in _findings(name))


@pytest.mark.parametrize(
    ("extra", "finding"), [(["--privileged"], "privileged"), (["-v", f"{Path(__file__).parent}:/h:ro"], "bind mount")]
)
def test_general_checks_still_apply_to_the_proxy_shape(extra: list[str], finding: str, created: list[str]) -> None:
    argv = _proxy_argv(f"audit-test-{uuid.uuid4().hex[:8]}")
    i = argv.index(egress_proxy.PROXY_IMAGE)
    argv[i:i] = extra
    name = _create(argv, created)
    assert any(line.endswith(f": {finding}") for line in _findings(name))
