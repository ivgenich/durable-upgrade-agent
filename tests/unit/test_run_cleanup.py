import inspect
from pathlib import Path

import pytest

from ddra.app import drainer, run_cleanup
from ddra.sandbox import checks
from ddra.workflows import run_steps


def test_a_reaped_run_loses_its_volume_and_its_work_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dropped: list[str] = []
    monkeypatch.setattr(checks, "cleanup", dropped.append)
    run_id = "ddra:v1:acme/widget:7:" + "a" * 40
    folder = tmp_path / ("ddra_v1_acme_widget_7_" + "a" * 40)
    (folder / "deps" / "node_modules").mkdir(parents=True)
    (folder / "edge" / "x").mkdir(parents=True)  # the release-notes gate's snapshots
    verify = tmp_path / "verify"
    for name in ("ddra_v1_acme_widget_7_" + "a" * 40 + "_patched", "ddra_v1_acme_widget_7_" + "b" * 40 + "_base"):
        (verify / name).mkdir(parents=True)
    run_cleanup.remove_run_leftovers(run_id, tmp_path)
    assert dropped == [run_id, f"{run_id}:edge-old", f"{run_id}:edge-new"]
    assert not folder.exists()
    assert [p.name for p in verify.iterdir()] == ["ddra_v1_acme_widget_7_" + "b" * 40 + "_base"]  # another run's


def test_the_workflows_ending_removes_the_same(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dropped: list[str] = []
    monkeypatch.setattr(checks, "cleanup", dropped.append)
    run_id = "ddra:v1:acme/widget:7:" + "a" * 40
    folder = tmp_path / ("ddra_v1_acme_widget_7_" + "a" * 40)
    (folder / "edge").mkdir(parents=True)
    (tmp_path / "verify" / f"{folder.name}_head").mkdir(parents=True)
    inspect.unwrap(run_steps.cleanup_step)(run_id, str(folder))
    assert dropped == [run_id, f"{run_id}:edge-old", f"{run_id}:edge-new"]
    assert not folder.exists()
    assert not list((tmp_path / "verify").iterdir())


def test_the_drainer_reaps_with_the_full_cleanup() -> None:
    default = inspect.signature(drainer.Drainer.__init__).parameters["cleanup"].default
    assert default is run_cleanup.remove_run_leftovers
