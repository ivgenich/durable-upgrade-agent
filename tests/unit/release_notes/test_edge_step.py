"""The release-notes gate as the workflow's step (workflows/edge_steps.py), with the sandbox probe stubbed (no Docker,
no DBOS, no database): where the notes come from, which names count as used, and that no error ends the run."""

import base64
import inspect
import shutil
from pathlib import Path
from typing import Any

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.pricing import load_prices
from ddra.release_notes import package_notes, sandbox_run, used
from ddra.release_notes.classify import Observation
from ddra.sandbox.docker_host import DockerUnavailableError
from ddra.sandbox.docker_runner import SandboxInfraError
from ddra.sandbox.egress_proxy import NetworkPoolExhaustedError
from ddra.workflows import edge_steps, runtime

NOTES = b"# Changelog\n\n## 3.0.0\n- `slugify('A B')` stays the same.\n\n## 2.4.0\n- `slugify('old')`\n"
BUMP = ["slugkit", "2.4.0", "3.0.0"]
SOURCE = b"const { slugify } = require('slugkit');\n"
PATCHED = SOURCE + b"module.exports = (t) => slugify(t);\n"


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


@pytest.fixture
def dirs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    runtime.configure(runtime.Runtime(MockProvider([]), load_prices(), "postgresql://unused", work_dir=tmp_path))
    head = tmp_path / "head"
    head.mkdir()
    (head / "index.js").write_bytes(SOURCE)
    pkg = tmp_path / "deps" / "node_modules" / "slugkit"
    pkg.mkdir(parents=True)
    (pkg / "CHANGELOG.md").write_bytes(NOTES)
    monkeypatch.setattr(edge_steps, "_tree", lambda repo_dir, patch: (repo_dir, sorted(patch)))
    seen: list[tuple[str, Any]] = []
    out: dict[str, Any] = {"seen": seen, "old": {0: _v('"a-b"')}, "new": {0: _v('"a-b"')}}

    def observe(tree: Any, spec: dict[str, Any], *, run_id: str, which: str, image: str, work: Path) -> Any:
        seen.append((which, tree))
        out["work"] = work
        if isinstance(out[which], Exception):
            raise out[which]
        return out[which]

    monkeypatch.setattr(sandbox_run, "observe", observe)
    out.update(head=str(head), run=str(tmp_path), base=str(tmp_path / "base"))
    return out


def _v(json: str) -> Observation:
    return {"kind": "value", "json": json}


def _gate(
    d: dict[str, Any],
    *,
    ecosystem: str = "npm",
    patch: bytes = PATCHED,
    run: str | None = None,
    to_person: bool = False,
) -> Any:
    return edge_steps.edge_inputs(
        "run-1", d["base"], d["head"], run or d["run"], {"index.js": _b64(patch)}, BUMP, ecosystem, to_person
    )


def test_a_matching_call_passes_and_the_new_version_runs_with_the_patch(dirs: dict[str, Any]) -> None:
    got = _gate(dirs)
    assert (got["state"], got["reason"]) == ("PASSED", "1 edge inputs")
    assert [c["source"]["call"] for c in got["cases"]] == ["slugify('A B')"]  # 2.4.0 is not in the bumped range
    assert dirs["seen"] == [("old", (dirs["base"], [])), ("new", (dirs["head"], ["index.js"]))]
    assert dirs["work"] == Path(dirs["run"]) / "edge"  # inside the run's folder, removed with it


def test_a_different_result_fails(dirs: dict[str, Any]) -> None:
    dirs["new"] = {0: _v('"a_b"')}
    assert _gate(dirs)["state"] == "FAILED"


def test_a_probe_that_gives_nothing_is_inconclusive(dirs: dict[str, Any]) -> None:
    dirs["new"] = {}
    got = _gate(dirs)
    assert got["state"] == "INCONCLUSIVE"
    assert got["cases"][0]["reason"] == "new version gave no comparable result (not run)"


def test_a_sandbox_error_is_inconclusive_and_never_raises(dirs: dict[str, Any]) -> None:
    dirs["new"] = SandboxInfraError("docker went away")
    got = _gate(dirs)
    assert (got["state"], got["reason"]) == ("INCONCLUSIVE", "the gate stopped with an error (SandboxInfraError)")
    assert got["cases"] == []


def test_a_name_the_patch_does_not_add_is_not_probed(dirs: dict[str, Any]) -> None:
    got = _gate(dirs, patch=SOURCE + b"module.exports = 1;\n")  # slugify is only on an unchanged line
    assert got["state"] == "NOT RUN"
    assert dirs["seen"] == []


@pytest.mark.parametrize(
    ("ecosystem", "to_person", "reason"),
    [
        ("uv", False, "edge inputs are run for npm and yarn only, not uv"),
        ("npm", True, edge_steps.TO_PERSON),
    ],
)
def test_not_run_without_running_anything(dirs: dict[str, Any], ecosystem: str, to_person: bool, reason: str) -> None:
    got = _gate(dirs, ecosystem=ecosystem, to_person=to_person)
    assert (got["state"], got["reason"]) == ("NOT RUN", reason)
    assert dirs["seen"] == []


def test_a_package_with_no_notes_is_not_run(dirs: dict[str, Any]) -> None:
    (Path(dirs["run"]) / "deps" / "node_modules" / "slugkit" / "CHANGELOG.md").unlink()
    got = _gate(dirs)
    assert (got["state"], got["reason"]) == ("NOT RUN", "the package ships no release notes")


def test_a_lost_snapshot_is_inconclusive_and_runs_nothing(dirs: dict[str, Any], tmp_path: Path) -> None:
    got = _gate(dirs, run=str(tmp_path / "gone"))
    assert (got["state"], got["reason"]) == (
        "INCONCLUSIVE", "the round's dependency snapshot is gone, so the notes were not read")  # fmt: skip
    shutil.rmtree(Path(dirs["run"]) / "deps" / "node_modules" / "slugkit")
    got = _gate(dirs)
    assert (got["state"], got["reason"]) == ("INCONCLUSIVE", "the package is not in the round's dependency snapshot")
    assert dirs["seen"] == []


def test_docker_down_is_raised_for_the_durable_wait(dirs: dict[str, Any]) -> None:
    dirs["old"] = DockerUnavailableError("docker is not up")
    with pytest.raises(DockerUnavailableError):
        _gate(dirs)


def test_a_used_up_network_pool_is_raised_for_the_durable_wait(dirs: dict[str, Any]) -> None:
    dirs["old"] = NetworkPoolExhaustedError("all predefined address pools have been fully subnetted")
    with pytest.raises(NetworkPoolExhaustedError):
        _gate(dirs)


def test_the_step_records_the_whole_result_and_an_evidence_row_without_notes_text(
    dirs: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    rows: list[tuple[str, str, str, dict[str, Any]]] = []
    monkeypatch.setattr(edge_steps, "record_evidence", lambda *a: rows.append(a))
    step = inspect.unwrap(edge_steps.edge_inputs_step)
    got = step("run-1", dirs["base"], dirs["head"], dirs["run"], {"index.js": _b64(PATCHED)}, BUMP, "npm")
    assert got["cases"][0]["source"]["call"] == "slugify('A B')"  # the step output keeps the case whole
    [(run_id, kind, label, content)] = rows
    assert (run_id, kind, label, content["state"]) == ("run-1", "edge_inputs", "release_notes", "PASSED")
    assert "slugify" not in repr(content)
    assert set(content["cases"][0]) == {"version", "line", "breaking", "call_sha256", "classification", "reason"}


def test_notes_are_read_only_from_the_package_folder(tmp_path: Path) -> None:
    modules = tmp_path / "node_modules"
    (modules / "@scope" / "pkg").mkdir(parents=True)
    (modules / "@scope" / "pkg" / "HISTORY.md").write_bytes(b"x")
    (modules / "@scope" / "pkg" / "changelog.js").write_bytes(b"code")
    assert package_notes.read(tmp_path, "@scope/pkg").notes == b"x"
    assert package_notes.read(tmp_path, "../etc").notes is None
    assert package_notes.read(tmp_path, "missing").why == "the package is not in the round's dependency snapshot"
    (modules / "plain").mkdir()
    (modules / "plain" / "index.js").write_bytes(b"code")
    assert package_notes.read(tmp_path, "plain").why == "the package ships no release notes"
    (modules / "linked").symlink_to(modules / "@scope" / "pkg")
    assert package_notes.read(tmp_path, "linked").notes is None
    (modules / "plain" / "CHANGELOG.md").symlink_to(tmp_path / "outside.md")
    (tmp_path / "outside.md").write_bytes(b"secret")
    assert package_notes.read(tmp_path, "plain").notes is None


def test_a_symlinked_node_modules_is_refused(tmp_path: Path) -> None:
    real = tmp_path / "elsewhere" / "node_modules" / "pkg"
    real.mkdir(parents=True)
    (real / "CHANGELOG.md").write_bytes(b"x")
    snap = tmp_path / "snap"
    snap.mkdir()
    (snap / "node_modules").symlink_to(tmp_path / "elsewhere" / "node_modules")
    found = package_notes.read(snap, "pkg")
    assert (found.notes, found.lost) == (None, True)


def test_used_names_are_the_identifiers_on_added_lines_only() -> None:
    before = {"a.js": b"keep(1);\ndrop(2);\n"}
    after = {"a.js": b"keep(1);\nadded(3, $x);\n", "new.js": b"fresh()\n"}
    assert used.added_names(before, after) == {"added", "$x", "fresh"}
