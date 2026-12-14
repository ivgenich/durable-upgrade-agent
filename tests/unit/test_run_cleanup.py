import inspect
from pathlib import Path

import pytest

from ddra.app import drainer, run_cleanup
from ddra.sandbox import checks


def test_a_reaped_run_loses_its_volume_and_its_work_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    dropped: list[str] = []
    monkeypatch.setattr(checks, "cleanup", dropped.append)
    run_id = "ddra:v1:acme/widget:7:" + "a" * 40
    folder = tmp_path / ("ddra_v1_acme_widget_7_" + "a" * 40)
    (folder / "deps" / "node_modules").mkdir(parents=True)
    run_cleanup.remove_run_leftovers(run_id, tmp_path)
    assert dropped == [run_id]
    assert not folder.exists()


def test_the_drainer_reaps_with_the_full_cleanup() -> None:
    default = inspect.signature(drainer.Drainer.__init__).parameters["cleanup"].default
    assert default is run_cleanup.remove_run_leftovers
