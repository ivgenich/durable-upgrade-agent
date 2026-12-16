"""The probe never shares the run's sandbox id: cleaning up by id would delete the run's installed dependencies."""

from ddra.release_notes.sandbox_run import sandbox_id


def test_each_probe_has_its_own_sandbox_id() -> None:
    assert sandbox_id("ddra-run-1", "old") == "ddra-run-1-edge-old"
    assert sandbox_id("ddra-run-1", "new") == "ddra-run-1-edge-new"
    assert len({sandbox_id("r", "old"), sandbox_id("r", "new"), "r"}) == 3
