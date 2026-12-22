"""scripts/release_preflight.py, and that image.yml runs it before anything is built or pushed."""

import ast
import json
import re
from pathlib import Path

import pytest

from scripts import release_preflight as rp

ROOT = Path(__file__).resolve().parents[2]
IMAGE_YML = (ROOT / ".github/workflows/image.yml").read_text(encoding="utf-8")
SHA = "a" * 40
GOOD = {
    "name": "check",
    "head_sha": SHA,
    "status": "completed",
    "conclusion": "success",
    "app": {"slug": "github-actions"},
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "docs/release-notes").mkdir(parents=True)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.2.3"\n')
    (tmp_path / "docs/release-notes/v1.2.3.md").write_text("Notes.\n")
    return tmp_path


def _run(repo: Path, checks: str, tag: str = "v1.2.3", main: str | None = f"{'c' * 40}\n{SHA}\n") -> int:
    answer, line = repo / "checks.json", repo / "main.txt"
    answer.write_text(checks)
    if main is not None:
        line.write_text(main)
    return rp.main(["--tag", tag, "--sha", SHA, "--checks", str(answer), "--main", str(line)], root=repo)


def test_a_good_tag_passes(repo: Path) -> None:
    assert _run(repo, json.dumps({"total_count": 1, "check_runs": [GOOD]})) == 0


@pytest.mark.parametrize("tag", ["v1.2.4", "1.2.3", "v1.2.3-rc1", "v../../x"])
def test_a_tag_that_is_not_the_version_fails(repo: Path, tag: str) -> None:
    assert "pyproject.toml at this commit says version '1.2.3'" in rp.tag_problems(tag, repo)[0]


def test_missing_or_draft_notes_fail(repo: Path) -> None:
    notes = repo / "docs/release-notes/v1.2.3.md"
    notes.write_text("<!-- draft -->\nNotes.\n")
    assert "draft note" in rp.tag_problems("v1.2.3", repo)[0]
    notes.unlink()
    assert "does not exist" in rp.tag_problems("v1.2.3", repo)[0]


@pytest.mark.parametrize(
    ("change", "says"),
    [
        ({"conclusion": "failure"}, "ended 'failure'"),
        ({"conclusion": "skipped"}, "ended 'skipped'"),
        ({"conclusion": "neutral"}, "ended 'neutral'"),
        ({"status": "in_progress", "conclusion": None}, "has not finished"),
        ({"name": "check-2"}, "no check run"),
        ({"head_sha": "b" * 40}, "no check run"),
        ({"app": {"slug": "another-app"}}, "no check run"),
        ({"app": None}, "no check run"),
    ],
)
def test_only_a_successful_check_of_actions_on_the_commit_passes(change: dict[str, object], says: str) -> None:
    assert says in rp.check_problems({"check_runs": [GOOD | change]}, SHA)[0]


def test_one_failed_run_beside_a_good_one_fails() -> None:
    assert rp.check_problems({"check_runs": [GOOD, GOOD | {"conclusion": "cancelled"}]}, SHA)


@pytest.mark.parametrize("answer", ["", "not json", "[]", "null", '{"message": "Not Found"}', '{"check_runs": [1]}'])
def test_an_answer_it_cannot_read_fails(repo: Path, answer: str) -> None:
    assert _run(repo, answer) == 1


@pytest.mark.parametrize("main", [None, "", "c" * 40 + "\n", SHA[:12] + "\n"])
def test_a_commit_not_on_mains_own_line_fails(repo: Path, main: str | None) -> None:
    """A pull request's head is an ancestor of main and has a green `check` of its own; it is not in this list."""
    assert _run(repo, json.dumps({"check_runs": [GOOD]}), main=main) == 1


def test_the_script_parses_on_the_runners_python() -> None:
    source = (ROOT / "scripts/release_preflight.py").read_text(encoding="utf-8")
    ast.parse(source, feature_version=(3, 12))
    # The parser accepts this newer form whatever feature_version says, so look for it: `except A, B:`.
    assert not re.search(r"^\s*except [^(\n]*,", source, re.MULTILINE)


def test_the_image_job_waits_for_the_preflight() -> None:
    preflight, image = IMAGE_YML[IMAGE_YML.index("\n  preflight:\n") :].split("\n  image:\n")
    assert "\n    needs: preflight\n" in image
    assert "\n    if:" not in image  # `always()` or the like would build after a failed preflight
    assert "\n    permissions:\n      contents: read\n      checks: read\n    steps:\n" in preflight
    assert "continue-on-error" not in IMAGE_YML
    assert "scripts.release_preflight" in preflight
    assert "\n          fetch-depth: 0 " in preflight  # without it origin/main is not there
    assert 'git rev-list --first-parent origin/main > "$RUNNER_TEMP/main.txt"' in preflight


def test_no_expression_is_pasted_into_a_shell_script() -> None:
    """`${{ }}` in a `run:` block is replaced before the shell reads it, so a tag name there could run code."""
    blocks = re.findall(r"^( *)(?:- )?run: (.*(?:\n\1 +.*|\n(?=\n))*)", IMAGE_YML, re.MULTILINE)
    assert len(blocks) == IMAGE_YML.count("run: ")
    assert [b for _, b in blocks if "${{" in b] == []
