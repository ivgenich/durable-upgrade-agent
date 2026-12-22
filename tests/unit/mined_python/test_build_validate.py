"""Building and judging a mined Python case, offline: a local git repository, and scripted check results."""

from pathlib import Path

import pytest

from ddra.bench.python import mined_cli, mined_entry, real_validate, sdist_pins
from ddra.bench.python.mined_entry import MinedEntry
from ddra.bench.real.build import OutOfScopeError
from ddra.bench.real.case import RealCase
from ddra.bench.real.mined.python.build import build
from ddra.bench.real.validate import Step, Validation
from ddra.sandbox import python_images
from ddra.sandbox.canonical_tree import CanonicalTree
from tests.unit.mined_python.repos import lock, make_repo


def entry_in(root: Path, **kwargs: dict[str, str] | dict[str, str | None]) -> MinedEntry:
    c = make_repo(root / "minedpy__o__r__7" / "src", **kwargs)  # type: ignore[arg-type]
    return mined_entry.entry_from(c.model_copy(update={"old_version": "1.0", "new_version": "2.0"}))


def test_build_lays_out_head_base_hidden_and_reference(tmp_path: Path) -> None:
    entry = entry_in(tmp_path)
    case = build(entry, tmp_path)
    assert (case.repo_dir / "uv.lock").read_text() == lock("2.0")
    assert (case.repo_dir / "src" / "app.py").read_text() == "old = 1\n"
    assert (case.root / "base" / "uv.lock").read_text() == lock("1.0")
    assert case.hidden_files == ("tests/test_app.py",)
    assert case.reference == {"src/app.py": "new = 1\n"}
    assert (case.test_cmd, case.image, case.fix_sha) == ("python -m pytest -q", "python:3.12", entry.fix_sha)
    assert sdist_pins.allowed(case, tmp_path / "scratch") == []
    with pytest.raises(OutOfScopeError, match=r"manifest says uv 3\.13"):
        build(entry.model_copy(update={"python": "3.13"}), tmp_path)


def test_build_refuses_a_fix_or_bump_outside_the_rules(tmp_path: Path) -> None:
    with pytest.raises(OutOfScopeError, match="manifest or lockfile"):
        build(entry_in(tmp_path / "a", fix={"src/app.py": "x = 1\n", "uv.lock": lock("2.1")}), tmp_path / "a")
    with pytest.raises(OutOfScopeError, match="besides manifests"):
        build(entry_in(tmp_path / "b", bump_extra={"src/app.py": "x = 1\n"}), tmp_path / "b")


def _judge(case: RealCase, codes: dict[str, list[int]], tmp_path: Path, repeats: int = 1) -> Validation:
    """judge() with the exit codes each check gives, run by run."""
    trees = real_validate._trees(case, CanonicalTree.from_dir(case.repo_dir), tmp_path / "scratch")
    names = {id(t): n for n, t in trees.items()}
    out = Validation(case.case_id, case.image)
    real_validate.judge(out, trees, lambda t: Step(codes[names[id(t)]].pop(0), 0.1), repeats)
    return out


def test_judge(tmp_path: Path) -> None:
    case = build(entry_in(tmp_path), tmp_path)
    good = _judge(case, {"visible": [1, 1], "head": [1, 1], "fixed": [0, 0]}, tmp_path / "1", repeats=2)
    assert (good.ok, good.case_set) == (True, "trigger")
    assert good.reruns == [{"visible": 1, "head": 1, "fixed": 0}]
    silent = _judge(case, {"visible": [0], "head": [1], "fixed": [0]}, tmp_path / "2")
    assert (silent.ok, silent.case_set) == (True, "silent_break")
    assert "breaks nothing" in _judge(case, {"visible": [0], "head": [0], "fixed": []}, tmp_path / "3").problems[0]
    assert "human fix" in _judge(case, {"visible": [1], "head": [1], "fixed": [1]}, tmp_path / "4").problems[0]
    flaky = _judge(case, {"visible": [1, 1], "head": [1, 0], "fixed": [0, 0]}, tmp_path / "5", repeats=2)
    assert flaky.problems == ["flaky: head failed on run 1, not on run 2"]


def test_without_hidden_tests_head_is_the_visible_run(tmp_path: Path) -> None:
    case = build(entry_in(tmp_path, fix={"src/app.py": "new = 1\n"}), tmp_path)
    out = _judge(case, {"visible": [1], "fixed": [0]}, tmp_path / "1")
    assert out.ok
    assert out.head == out.visible


def test_drift_from_the_manifest_is_a_problem(tmp_path: Path) -> None:
    entry = entry_in(tmp_path).model_copy(update={"set": "trigger", "hidden_tests": True})
    result = Validation(entry.task_id, "", visible=Step(0, 0.1))
    assert mined_cli.drift(entry, result, hidden=False) == [
        "set: manifest trigger, this run silent_break",
        "hidden_tests: manifest True, built case False",
    ]


def test_a_skipped_or_npm_candidate_is_no_python_entry(tmp_path: Path) -> None:
    c = make_repo(tmp_path / "r")
    for bad in (c.model_copy(update={"status": "skipped"}), c.model_copy(update={"lockfile": "npm"})):
        with pytest.raises(ValueError, match="not a Python pick"):
            mined_entry.entry_from(bad)


def test_the_suite_dispatch_sends_mined_ids_to_the_mined_validator(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Named mined cases need no DepBench dataset, and the manifest's own platform is used unless one is given."""
    entry = entry_in(tmp_path / "real-python").model_copy(update={"platform": "linux/amd64"})
    seen: list[str] = []

    def validate(case: RealCase, **_: object) -> Validation:
        seen.append(python_images._platform.get())
        return Validation(case.case_id, case.image)

    monkeypatch.setattr(mined_cli, "work_dir", lambda *parts: tmp_path.joinpath(*parts))
    monkeypatch.setattr(real_validate, "validate", validate)
    assert mined_cli.main([entry], [entry.task_id]) == 0
    assert mined_cli.main([entry], [entry.task_id], platform="linux/arm64") == 0
    assert seen == ["linux/amd64", "linux/arm64"]
    assert python_images._platform.get() == ""
    with pytest.raises(SystemExit, match="neither in the manifest nor a pick"):
        mined_cli.main([entry], ["minedpy__x__y__1"])
