"""The sweep against a real Docker daemon and Postgres, confined to volumes this test creates.

Other ddra=1 resources on the machine (a live run, say) are hidden from the sweep by the wrapper below,
and any attempt to remove something else fails the test before Docker is called.
"""

import uuid
from datetime import timedelta

import pytest

from ddra.publish.ledger import Conn
from ddra.sandbox import volumes
from ddra.sandbox.docker_runner import Completed, resource_name
from ddra.sandbox.resources import DockerFn, real_docker
from ddra.sandbox.sweep import sweep
from ddra.storage import runs
from ddra.workflows.states import State

pytestmark = [pytest.mark.docker, pytest.mark.integration]


def _confined(own: set[str]) -> DockerFn:
    def docker_fn(args: list[str]) -> Completed:
        if args[:2] in (["rm", "-f"], ["volume", "rm"], ["network", "rm"]):
            assert set(args[2:]) - {"-f"} <= own, f"sweep tried to remove a foreign resource: {args}"
        result = real_docker(args)
        if args[0] == "ps" or args[:2] in (["volume", "ls"], ["network", "ls"]):
            kept = [n for n in result.output.split() if n in own]
            return Completed(result.exit_code, "\n".join(kept), result.duration_s, result.timed_out)
        return result

    return docker_fn


def test_sweep_removes_only_the_terminal_runs_volume(conn: Conn) -> None:
    tag = uuid.uuid4().hex[:8]
    active = runs.create(conn, repo=f"acme/sweep-{tag}", pr_number=1, head_sha="a" * 40, base_sha="0" * 40)
    done = runs.create(conn, repo=f"acme/sweep-{tag}", pr_number=2, head_sha="b" * 40, base_sha="0" * 40)
    assert active is not None
    assert done is not None
    runs.transition(conn, done.run_id, State.FAILED, reason="test")
    bench = f"bench-sweep-{tag}"
    names = {key: resource_name(key, "deps") for key in (active.run_id, done.run_id, bench)}
    try:
        for key, name in names.items():
            volumes.recreate(name, run_id=key)
        fn = _confined(set(names.values()))
        result = sweep(conn, grace=timedelta(hours=1), docker_fn=fn)
        assert result.removed == (names[done.run_id],)
        assert set(result.spared) == {names[active.run_id], names[bench]}
        assert real_docker(["volume", "inspect", names[done.run_id]]).exit_code != 0
        assert real_docker(["volume", "inspect", names[active.run_id]]).exit_code == 0
    finally:
        volumes.remove(*names.values())
