"""$0 end to end: discovery over recorded GitHub answers -> ledger -> repair with the scripted mock model through the
real bench path (bench.run.run_case, the agent loop, the gates), with the sandbox's Docker calls replaced by a fake
that runs no code. No network, no Docker, no paid call."""

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from ddra.agent.mock_provider import MockProvider, final_turn, tool_turn
from ddra.bench import agents
from ddra.bench.real.case import RealCase
from ddra.pricing import load_prices
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.check_result import CheckResult
from ddra.shadow import build, discover, ledger, repair, sandbox_grade
from ddra.shadow.caps import Caps
from ddra.shadow.ledger import CaseRecord
from tests.unit.shadow.conftest import RecordedGh

NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)


def _project(root: Path) -> Path:
    repo = root / "case" / "repo"
    repo.mkdir(parents=True)
    (repo / "package.json").write_text(json.dumps({"name": "x", "version": "1.0.0", "scripts": {"test": "node t.js"},
                                                   "dependencies": {"ky": "^2.0.0"}}))  # fmt: skip
    (repo / "package-lock.json").write_text(json.dumps({"name": "x", "lockfileVersion": 3, "requires": True,
                                                        "packages": {"": {"name": "x"}}}))  # fmt: skip
    (repo / "index.js").write_text("module.exports = () => 'broken';\n")
    (root / "case" / "hidden").mkdir()
    return root / "case"


def _check(tree: CanonicalTree, **_kw: object) -> CheckResult:
    edits = tree.patch().files
    ok = b"fixed" in edits.get("index.js", b"")
    return CheckResult(0 if ok else 1, "ok" if ok else "AssertionError: broken", 0.1, False)


@pytest.fixture
def no_docker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(checks, "install_run", lambda tree, **_kw: CheckResult(0, "installed", 0.1, False))
    monkeypatch.setattr(checks, "run_check", _check)
    monkeypatch.setattr(checks, "cleanup", lambda _run_id: None)


@pytest.mark.usefixtures("no_docker")
def test_discover_register_repair_with_the_mock_model(recorded_gh: RecordedGh, tmp_path: Path,
                                                      monkeypatch: pytest.MonkeyPatch) -> None:  # fmt: skip
    path = tmp_path / "results" / "shadow" / "ledger.jsonl"
    found, _stats = discover.discover(recorded_gh, now=NOW, log=lambda _l: None)
    ledger.append(path, found)
    registered = path.read_text()

    def built(record: CaseRecord, *, root: Path | None = None) -> RealCase:
        del root
        return RealCase(case_id=build.folder_name(record), kind="repair", expected="patch", package=record.package,
                        old_version=record.from_version, new_version=record.to_version, description="dry run",
                        trap="", root=_project(tmp_path / "work"), reference={}, shallow=None, image="node:20",
                        test_cmd="npm test", repo_url=f"https://github.com/{record.repo}", base_sha=record.head_sha,
                        project_dir="", license="MIT", fix_sha=record.head_sha)  # fmt: skip

    monkeypatch.setattr(build, "build", built)
    monkeypatch.setenv("DDRA_WORK_DIR", str(tmp_path / "cache"))
    mock = MockProvider([
        tool_turn(("edit_file", {"path": "index.js", "old_string": "broken", "new_string": "fixed"})),
        tool_turn(("run_tests", {})),
        final_turn("Renamed the value."),
    ])  # fmt: skip

    def agent(case, tree, check, failure):  # type: ignore[no-untyped-def]
        return agents.real(case, tree, check, failure, client=None, provider=mock, model="mock", effort="none",
                           prices=load_prices(), max_usd=0.5)  # fmt: skip

    attempt = repair.sandbox_attempt(agent, provider="mock", model="mock", effort="none", pricing_version="none")
    done = repair.repair_all(path, attempt, patches=tmp_path / "patches", model="mock", caps=Caps(),
                             now=lambda: NOW, log=lambda _l: None)  # fmt: skip

    assert len(done) == 1
    result = done[0]
    assert result.end_state == "PATCH_PROPOSED"
    assert result.gates["all"] == "passed"
    assert result.cost_usd == 0.0
    assert result.patch_path is not None
    diff = (tmp_path / "patches" / Path(result.patch_path).name).read_text()
    assert "-module.exports = () => 'broken';" in diff
    assert "+module.exports = () => 'fixed';" in diff
    # The grader reads the stored patch back onto the frozen head as the same files the agent wrote.
    stored = tmp_path / "patches" / Path(result.patch_path).name
    files = sandbox_grade.load_patch(stored, result.patch_sha256, tmp_path / "work" / "case" / "repo")
    assert files == {"index.js": "module.exports = () => 'fixed';\n"}
    text = path.read_text()
    assert text.startswith(registered)  # the registration lines were not touched
    ledger.check_append_only(registered, text)
    # nothing repairs it again
    again = repair.repair_all(path, attempt, patches=tmp_path / "patches", model="mock", caps=Caps(),
                              now=lambda: NOW, log=lambda _l: None)  # fmt: skip
    assert again == []
    assert len(mock.calls) == 3
