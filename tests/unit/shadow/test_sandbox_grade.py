import hashlib
import json
from pathlib import Path

import pytest

from ddra.bench.fingerprint import unified
from ddra.bench.real.mined import node_image
from ddra.bench.real.validate import Step, Validation
from ddra.shadow import sandbox_grade
from ddra.shadow.sandbox_grade import NotGradeableError
from tests.unit.shadow.fakes import FIX, FakeSandbox, case_record


def test_task_id_and_entry() -> None:
    c = case_record()
    assert sandbox_grade.task_id(c["case_id"]) == "shadow__octo__widget__7__bbbbbbbbbbbb"
    e = sandbox_grade.entry_for(c, FIX)
    assert (e.source, e.parent_sha, e.bump_sha, e.fix_sha, e.package_manager) == (
        "mined",
        c["base_sha"],
        c["head_sha"],
        FIX,
        "npm",
    )
    assert sandbox_grade.entry_for(case_record(ecosystem="yarn"), FIX).package_manager == "yarn"


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "a.js").write_text("one\ntwo\nthree\n")
    return repo


def test_load_patch_from_json_and_from_a_unified_diff(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    as_json = tmp_path / "p.json"
    as_json.write_text(json.dumps({"src/a.js": "one\n2\nthree\n"}))
    assert sandbox_grade.load_patch(as_json, None, repo) == {"src/a.js": "one\n2\nthree\n"}
    diff = unified({"src/a.js": b"one\ntwo\nthree\n"}, {"src/a.js": b"one\n2\nthree\n", "src/b.js": b"new\n"})
    as_diff = tmp_path / "p.diff"
    as_diff.write_text("diff --git a/src/a.js b/src/a.js\nindex 1..2 100644\n" + diff)
    sha = hashlib.sha256(as_diff.read_bytes()).hexdigest()
    assert sandbox_grade.load_patch(as_diff, sha, repo) == {"src/a.js": "one\n2\nthree\n", "src/b.js": "new\n"}
    with pytest.raises(NotGradeableError, match="sha256"):
        sandbox_grade.load_patch(as_diff, "0" * 64, repo)


def test_load_patch_refuses_unsafe_paths(tmp_path: Path) -> None:
    bad = tmp_path / "p.json"
    bad.write_text(json.dumps({"../escape.js": "x"}))
    with pytest.raises(NotGradeableError, match="unsafe"):
        sandbox_grade.load_patch(bad, None, _repo(tmp_path))


def test_patch_file_must_sit_under_the_patches_folder(tmp_path: Path) -> None:
    (tmp_path / "results/shadow/patches").mkdir(parents=True)
    (tmp_path / "results/shadow/patches/x.diff").write_text("")
    (tmp_path / "secret").write_text("")
    assert sandbox_grade.patch_file(tmp_path, "results/shadow/patches/x.diff").name == "x.diff"
    assert sandbox_grade.patch_file(tmp_path, "x.diff").name == "x.diff"
    with pytest.raises(NotGradeableError):
        sandbox_grade.patch_file(tmp_path, "../../secret")


def test_choose_image_follows_the_miner_rule(tmp_path: Path) -> None:
    case = FakeSandbox(tmp_path).build(case_record(), FIX)
    src = tmp_path / "src"
    (src / ".github" / "workflows").mkdir(parents=True)
    (src / ".github" / "workflows" / "ci.yml").write_text("node-version: [18.x, 22.x]\n")
    assert sandbox_grade.choose_image(case, src) == node_image.PINNED[22]
    (case.repo_dir / ".nvmrc").write_text("v16.20.0\n")
    assert sandbox_grade.choose_image(case, src) == node_image.PINNED[16]
    (case.repo_dir / ".nvmrc").write_text("99\n")
    with pytest.raises(NotGradeableError, match="no pinned image"):
        sandbox_grade.choose_image(case, src)


def test_step_passed_counts_a_flaky_patch_as_a_fail() -> None:
    v = Validation("c", "img", fixed=Step(0, 1.0))
    assert sandbox_grade.step_passed(v) is True
    v.problems.append("flaky: fixed passed on run 1, not on run 2")
    assert sandbox_grade.step_passed(v) is False
    assert sandbox_grade.step_passed(Validation("c", "img")) is None
