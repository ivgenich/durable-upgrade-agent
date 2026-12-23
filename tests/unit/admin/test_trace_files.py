"""Which files admin/trace_files.py deletes: regular files of the given runs, in the folder itself, never a link."""

from pathlib import Path

import pytest

from ddra.admin.trace_files import folders, opened
from ddra.core.config import Settings
from ddra.core.tracing import span_file

RUN = "ddra:v1:acme/widget:7:" + "a" * 40


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    out = tmp_path / "traces"
    out.mkdir()
    return out


def _go(folder: Path, *run_ids: str, apply: bool = True) -> tuple[int, int, list[str]]:
    with opened([folder]) as files:
        files.remove(run_ids, apply=apply)
        return files.found, files.failed, files.lines("deleted" if apply else "would delete")


def test_only_the_files_of_the_given_runs_go(folder: Path) -> None:
    mine, other = span_file(folder, RUN), span_file(folder, RUN + ":g1")
    for f in (mine, other, folder / "notes.txt"):
        f.write_text("x")
    assert _go(folder, RUN, apply=False)[0] == 1
    assert mine.exists()
    assert _go(folder, RUN)[0] == 1
    assert sorted(p.name for p in folder.iterdir()) == sorted([other.name, "notes.txt"])


def test_a_link_or_a_folder_with_a_runs_name_stays(folder: Path, tmp_path: Path) -> None:
    target = tmp_path / "target"
    target.write_text("keep")
    span_file(folder, "a").symlink_to(target)
    span_file(folder, "b").mkdir()
    found, failed, lines = _go(folder, "a", "b")
    assert (found, failed) == (0, 0)
    assert "left alone, a link or a folder with the name of a trace file: 2" in lines
    assert target.read_text() == "keep"
    assert len(list(folder.iterdir())) == 2


def test_a_trace_folder_that_is_a_link_is_left_alone(folder: Path, tmp_path: Path) -> None:
    span_file(folder, RUN).write_text("x")
    link = tmp_path / "link"
    link.symlink_to(folder)
    found, _, lines = _go(link, RUN)
    assert found == 0
    assert lines[1] == f"no trace files read in: {link} (a link, never followed)"
    assert span_file(folder, RUN).exists()


def test_a_run_id_cannot_leave_the_folder(folder: Path, tmp_path: Path) -> None:
    outside = tmp_path / "x.spans.jsonl"
    outside.write_text("keep")
    assert _go(folder, "../x")[0] == 0
    assert outside.exists()


def test_a_file_that_cannot_be_deleted_is_counted_and_said(folder: Path) -> None:
    span_file(folder, RUN).write_text("x")
    folder.chmod(0o500)
    try:
        found, failed, lines = _go(folder, RUN)
    finally:
        folder.chmod(0o700)
    assert (found, failed) == (0, 1)
    assert lines[-1].startswith("trace files that could not be deleted: 1.")


def test_the_folders_are_the_services_and_ddra_lives(tmp_path: Path) -> None:
    cfg = Settings(_env_file=None, work_dir=tmp_path)  # type: ignore[call-arg]
    assert folders(cfg) == (tmp_path / "runs" / "traces", tmp_path / "live" / "traces")
