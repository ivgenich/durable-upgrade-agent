"""scripts/load/collect.log_lines and scripts/load/slot_log: the service log's problems and the slot timing wrapper."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from scripts.load import collect, slot_log


def test_log_lines_count_levels_and_mask_ids(tmp_path: Path) -> None:
    log = tmp_path / "service.log"
    log.write_text(
        "2026-12-20 08:00:00,001 INFO ddra.app.drainer started\n"
        "2026-12-20 08:00:01,002 WARNING ddra.app.engine wake for ddra:v1:o/a:7:0123456789abcdef found no workflow\n"
        "2026-12-20 08:00:02,003 WARNING ddra.app.engine wake for ddra:v1:o/a:8:fedcba9876543210 found no workflow\n"
        "Traceback (most recent call last):\n"
        "2026-12-20 08:00:03,004 ERROR ddra.x boom 42\n"
    )
    found = collect.log_lines(log)
    assert found["levels"] == {"INFO": 1, "WARNING": 2, "ERROR": 1}
    assert found["tracebacks"] == 1
    assert found["problems"][0] == {
        "message": "WARNING ddra.app.engine: wake for ddra:v#:o/a:#:# found no workflow",
        "count": 2,
    }


def test_timed_slot_records_the_wait_and_the_hold(tmp_path: Path) -> None:
    lock = threading.Lock()

    @contextmanager
    def inner() -> Iterator[None]:
        with lock:
            yield

    path = tmp_path / "slots.jsonl"
    slot = slot_log.timed(inner, path)
    with slot():
        pass
    with slot():
        pass
    rows = slot_log.read(path)
    assert len(rows) == 2
    assert rows[0]["wf"] is None  # outside a DBOS workflow
    assert all(float(str(r["wait_s"])) >= 0 and float(str(r["held_s"])) >= 0 for r in rows)
