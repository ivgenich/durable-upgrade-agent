"""Lead 2: the check work tmpfs is sized by setting (default 2 GiB) and checks run one at a time by default."""

import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.core.config import Settings
from ddra.sandbox import check_limits, checks
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.docker_runner import Completed, RunSpec


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    yield
    check_limits.configure()


def _tree() -> CanonicalTree:
    tree = CanonicalTree({"a.js": BaseFile(b"1", sha256(b"1"), False)}, {})
    tree.deps_snapshot = Path("/nowhere")
    return tree


def test_defaults_are_two_gib_and_one_check_at_a_time() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.check_work_bytes == check_limits.DEFAULT_WORK_BYTES == 2 * 1024**3
    assert settings.max_concurrent_checks == check_limits.DEFAULT_MAX_CONCURRENT == 1


def test_run_check_uses_the_configured_work_area(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[RunSpec] = []

    def fake_run(spec: RunSpec) -> Completed:
        seen.append(spec)
        return Completed(0, "", 0.0, False)

    monkeypatch.setattr(checks, "run", fake_run)
    checks.run_check(_tree(), run_id="r", check_no=1, image="node:24", command="true")
    check_limits.configure(work_bytes=512 * 1024**2)
    checks.run_check(_tree(), run_id="r", check_no=2, image="node:24", command="true")
    assert [s.work_tmpfs_bytes for s in seen] == [2 * 1024**3, 512 * 1024**2]


@pytest.mark.parametrize("allowed", [1, 2])
def test_checks_never_run_more_at_once_than_configured(monkeypatch: pytest.MonkeyPatch, allowed: int) -> None:
    check_limits.configure(max_concurrent=allowed)
    running, peak, lock = [0], [0], threading.Lock()

    def slow_run(spec: RunSpec) -> Completed:
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        return Completed(0, "", 0.05, False)

    monkeypatch.setattr(checks, "run", slow_run)
    threads = [
        threading.Thread(target=checks.run_check, args=(_tree(),), kwargs={"run_id": f"r{i}", "check_no": 1,
                                                                            "image": "node:24", "command": "true"})
        for i in range(4)
    ]  # fmt: skip
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert peak[0] == allowed


def test_a_work_area_too_small_for_anything_is_refused() -> None:
    with pytest.raises(ValueError, match="work_bytes"):
        check_limits.configure(work_bytes=1024)
