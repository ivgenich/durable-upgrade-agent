"""Run records for real cases name upstream files by hash; our own cases keep their patch. No Docker."""

import hashlib
import subprocess
from pathlib import Path

from ddra.bench import fingerprint
from ddra.bench.case_load import Case
from ddra.bench.real.case import RealCase
from ddra.bench.run import _patch_fields

BASE = {"src/a.js": b"one\ntwo\nthree\n", "src/b.js": b"keep\n"}
PATCH = {"src/a.js": b"one\nTWO\nthree\n", "src/new.js": b"fresh"}


def _real(tmp_path: Path) -> RealCase:
    return RealCase(
        case_id="o__r__1", kind="repair", expected="patch", package="p", old_version="1", new_version="2",
        description="", trap="", root=tmp_path, reference={}, shallow=None, image="i", test_cmd="t",
        repo_url="https://github.com/o/r", base_sha="c" * 40, project_dir="", license="MIT",
        fix_patch_sha256="f" * 64,
    )  # fmt: skip


def test_a_real_case_from_a_model_keeps_hashes_and_a_diff_never_the_files(tmp_path: Path) -> None:
    fields = _patch_fields(_real(tmp_path), "anthropic", BASE, PATCH)
    assert "patch_b64" not in fields
    tp = fields["third_party"]
    assert (tp.repo, tp.commit, tp.license, tp.fix_patch_sha256) == ("https://github.com/o/r", "c" * 40, "MIT", None)
    assert [(f.path, f.sha256, f.size) for f in tp.files] == [
        (p, hashlib.sha256(d).hexdigest(), len(d)) for p, d in sorted(PATCH.items())
    ]
    assert "-two\n+TWO\n" in fields["patch_diff"]


def test_a_real_case_from_the_human_fix_keeps_only_hashes(tmp_path: Path) -> None:
    fields = _patch_fields(_real(tmp_path), "mock", BASE, PATCH)
    assert fields["patch_diff"] is None
    assert fields["third_party"].fix_patch_sha256 == "f" * 64


def test_our_own_cases_keep_the_patch(tmp_path: Path) -> None:
    case = Case("s", "repair", "patch", "p", "1", "2", "", "", tmp_path, {}, None)
    assert set(_patch_fields(case, "anthropic", BASE, PATCH)) == {"patch_b64"}


def test_the_diff_rebuilds_the_patched_files(tmp_path: Path) -> None:
    for path, data in BASE.items():
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / path).write_bytes(data)
    (tmp_path / "p.diff").write_text(fingerprint.unified(BASE, PATCH))
    subprocess.run(["git", "apply", "p.diff"], cwd=tmp_path, check=True)
    for path, data in PATCH.items():
        assert (tmp_path / path).read_bytes() == data


def test_a_diff_carrying_much_upstream_text_is_not_kept() -> None:
    from ddra.bench.fingerprint import MAX_UPSTREAM_DIFF_CHARS, keepable, unified

    upstream = b"".join(b"const upstreamValue%03d = compute(%d);\n" % (i, i) for i in range(120))
    small = unified({"a.js": upstream}, {"a.js": upstream.replace(b"compute(5);", b"compute(6);")})
    assert keepable(small) == small  # a few context lines
    rewrite = unified({"a.js": upstream}, {"a.js": b"// rewritten\n"})  # every upstream line as a removed line
    assert len(rewrite) < 8 * 1024
    assert keepable(rewrite) is None
    assert MAX_UPSTREAM_DIFF_CHARS == 2 * 1024
