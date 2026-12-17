"""admin/audit_export.py: the file prune appends audit rows to before it deletes them."""

import json
import os
from pathlib import Path

import pytest

from ddra.admin.audit_export import AuditExport, ExportFileError, ExportWriteError

LS = chr(0x2028)  # a line break that jsonb leaves unescaped


def _records(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text().split("\n")[:-1]]


def test_a_new_file_is_created_0600_and_holds_one_record_per_line(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    export = AuditExport(path)
    export("audit_events", ['{"id": 1, "kind": "a\\nb"}', '{"id": 2, "note": "x' + LS + 'y"}'])
    export.close()
    assert path.stat().st_mode & 0o777 == 0o600
    assert [r["row"] for r in _records(path)] == [{"id": 1, "kind": "a\nb"}, {"id": 2, "note": "x" + LS + "y"}]


def test_a_write_that_fails_part_way_leaves_no_half_line(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "audit.jsonl"
    export = AuditExport(path)
    export("audit_events", ['{"id": 1}'])
    real_write = os.write
    calls = {"n": 0}

    def short_then_full(fd: int, data: bytes | memoryview) -> int:
        calls["n"] += 1
        if calls["n"] == 1:
            return real_write(fd, bytes(data)[:7])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "write", short_then_full)
    with pytest.raises(ExportWriteError, match="No space left"):
        export("evidence", ['{"id": 2}', '{"id": 3}'])
    monkeypatch.setattr(os, "write", real_write)
    export("audit_events", ['{"id": 4}'])
    export.close()
    assert [(r["table"], r["row"]) for r in _records(path)] == [
        ("audit_events", {"id": 1}),
        ("audit_events", {"id": 4}),
    ]


def test_a_file_cut_short_by_something_else_gets_its_line_ended(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    path.write_text('{"table":"audit_events","row":{"id":1}}\n{"table":"evid')
    path.chmod(0o600)
    export = AuditExport(path)
    export("audit_events", ['{"id": 2}'])
    export.close()
    assert path.read_text().split("\n")[-2] == '{"table":"audit_events","row":{"id": 2}}'


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o606])
def test_a_file_others_can_read_or_write_is_refused(tmp_path: Path, mode: int) -> None:
    path = tmp_path / "audit.jsonl"
    path.write_text("")
    path.chmod(mode)
    with pytest.raises(ExportFileError, match="read or written by others"):
        AuditExport(path)


def test_a_symlink_a_directory_and_a_fifo_are_refused(tmp_path: Path) -> None:
    target = tmp_path / "real.jsonl"
    target.write_text("")
    target.chmod(0o600)
    link = tmp_path / "link.jsonl"
    link.symlink_to(target)
    with pytest.raises(ExportFileError, match="symlink"):
        AuditExport(link)
    with pytest.raises(ExportFileError, match="directory"):
        AuditExport(tmp_path)
    fifo = tmp_path / "fifo"
    os.mkfifo(fifo, 0o600)
    with pytest.raises(ExportFileError):
        AuditExport(fifo)  # refused at once, not a hang waiting for a reader


def test_only_audit_tables_are_written(tmp_path: Path) -> None:
    export = AuditExport(tmp_path / "audit.jsonl")
    with pytest.raises(ValueError, match="not an audit table"):
        export("repair_runs", ['{"id": 1}'])
    export.close()


def test_a_second_prune_on_the_same_file_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    held = AuditExport(path)
    with pytest.raises(ExportFileError, match="in use by another prune"):
        AuditExport(path)
    held.close()
    AuditExport(path).close()  # free again once the holder closes


def test_dbos_workflows_are_written_with_the_same_checks(tmp_path: Path) -> None:
    path = tmp_path / "audit.jsonl"
    export = AuditExport(path)
    export("dbos_workflows", ['{"workflow_id": "run-1", "steps": []}'])
    export.close()
    assert [(r["table"], r["row"]) for r in _records(path)] == [
        ("dbos_workflows", {"workflow_id": "run-1", "steps": []})
    ]
