import inspect
from pathlib import Path
from typing import cast

import pytest

from ddra.app import drainer, main, run_cleanup
from ddra.app.engine import Engine
from ddra.core.config import Settings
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


def test_a_later_generation_of_the_same_head_keeps_its_folders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`<id>:g2` (storage/runs.run_id_for) has folders that start with `<id>`'s prefix: reaping `<id>` spares them."""
    monkeypatch.setattr(checks, "cleanup", lambda _: None)
    base = "ddra_v1_acme_widget_7_" + "a" * 40
    verify = tmp_path / "verify"
    for name in (f"{base}_base", f"{base}_g2_base", f"{base}_g12_patched"):
        (verify / name).mkdir(parents=True)
    (tmp_path / f"{base}_g2").mkdir()
    run_cleanup.remove_run_leftovers("ddra:v1:acme/widget:7:" + "a" * 40, tmp_path)
    assert sorted(p.name for p in verify.iterdir()) == [f"{base}_g12_patched", f"{base}_g2_base"]
    assert (tmp_path / f"{base}_g2").exists()


@pytest.mark.parametrize("run_id", ["", ".", ".."])
def test_a_run_id_that_names_no_folder_deletes_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, run_id: str
) -> None:
    monkeypatch.setattr(checks, "cleanup", lambda _: None)
    root = tmp_path / "work" / "runs"
    (root / "other").mkdir(parents=True)
    with pytest.raises(ValueError, match="no folder of its own"):
        run_cleanup.remove_run_leftovers(run_id, root)
    assert (root / "other").exists()


def test_a_run_id_with_a_path_in_it_stays_in_the_runs_folder(tmp_path: Path) -> None:
    assert run_cleanup.run_folder(tmp_path, "../../etc").parent == tmp_path


def test_a_link_in_the_runs_folder_is_not_followed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "cleanup", lambda _: None)
    root, outside = tmp_path / "runs", tmp_path / "outside"
    (outside / "r1_base").mkdir(parents=True)
    root.mkdir()
    (root / "r1").symlink_to(outside)
    (root / "verify").symlink_to(outside)
    run_cleanup.remove_run_leftovers("r1", root)
    assert (outside / "r1_base").exists()


def test_the_service_reaps_the_work_folder_its_settings_name(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """DDRA_WORK_DIR in an env file is not in the process environment."""
    monkeypatch.delenv("DDRA_WORK_DIR", raising=False)
    monkeypatch.setattr(checks, "cleanup", lambda _: None)
    env = tmp_path / "ddra.env"
    env.write_text(f"DDRA_WORK_DIR={tmp_path / 'work'}\n")
    cfg = Settings(_env_file=env, webhook_catch_up_s=0)  # type: ignore[call-arg]
    folder = cfg.runs_dir / "r1"
    folder.mkdir(parents=True)
    app = main.create_app(cfg, engine=cast(Engine, object()))
    app.state.drainer._cleanup("r1")
    assert folder.parent == tmp_path / "work" / "runs"
    assert not folder.exists()
