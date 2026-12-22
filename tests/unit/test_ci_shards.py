"""scripts/ci_shards.py and the `check` job of ci.yml: no test in no shard, and only success passes."""

import json
import re
import shutil
import subprocess
from collections import Counter

import pytest

from scripts import ci_shards

WORKFLOW = ci_shards.WORKFLOW.read_text(encoding="utf-8")
A, B = "tests/unit/test_a.py::test_a", "tests/app/test_b.py::test_b[x y]"


def test_the_shards_come_from_the_workflow_and_are_what_it_runs() -> None:
    found = ci_shards.shards(WORKFLOW)
    assert "tests/unit" in found["unit-app"]


def test_nothing_in_the_workflow_can_drop_a_test_unseen() -> None:
    """The guards read the shard paths only, so an extra option, condition or ignored failure must fail here."""
    step = WORKFLOW[WORKFLOW.index("\n      - name: Tests\n") : WORKFLOW.index("\n      # The optional LangGraph loop")]
    assert re.findall(r"^        run: (.*)$", step, re.MULTILINE) == [
        'uv run pytest -q ${{ matrix.paths }} --junitxml="$RUNNER_TEMP/tests.xml"',
        'uv run python -m scripts.ci_skips "$RUNNER_TEMP/tests.xml"',
    ]
    assert "\n        if:" not in step
    assert "\n        run: uv run python -m scripts.ci_shards\n" in WORKFLOW
    assert "PYTEST_ADDOPTS" not in WORKFLOW
    assert "continue-on-error" not in WORKFLOW


def test_the_upgrade_shard_gets_the_release_tags() -> None:
    assert ci_shards.shards(WORKFLOW)["upgrade"] == ["tests/upgrade"]
    tests_job = WORKFLOW[WORKFLOW.index("\n  tests:\n") : WORKFLOW.index("\n  check:\n")]
    # The quotes matter: a bare 0 is false in an expression, so the checkout would be shallow and without tags.
    assert "\n          fetch-depth: ${{ matrix.shard == 'upgrade' && '0' || '1' }}\n" in tests_job


def test_a_shard_without_paths_or_named_twice_is_an_error() -> None:
    one = "          - shard: unit\n            paths: tests/unit\n"
    assert ci_shards.shards(one) == {"unit": ["tests/unit"]}
    for bad in ("", one + one, one + "          - shard: app\n            other: tests/app\n"):
        with pytest.raises(ValueError, match="shard"):
            ci_shards.shards(bad)


def test_ids_are_read_with_the_modules_skipped_at_import() -> None:
    out = f"{A}\n{B}\n\n=== short test summary info ===\nSKIPPED [1] tests/unit/test_c.py:10: no langgraph\n2 tests\n"
    assert ci_shards.ids_in(out) == Counter([A, B, "SKIPPED tests/unit/test_c.py:10"])


def test_a_missing_and_a_doubled_test_are_problems() -> None:
    suite = Counter([A, B])
    assert ci_shards.problems(suite, {"unit": Counter([A]), "app": Counter([B])}) == []
    assert ci_shards.problems(suite, {"unit": Counter([A])}) == [f"{B}: 1 in the suite, 0 in shards (none)"]
    twice = ci_shards.problems(suite, {"unit": Counter([A]), "app": Counter([A, B])})
    assert twice == [f"{A}: 1 in the suite, 2 in shards (unit, app)"]


def _check_job() -> str:
    return WORKFLOW[WORKFLOW.index("\n  check:\n") :]


def test_the_check_job_always_runs_and_needs_every_other_job() -> None:
    jobs = re.findall(r"^  ([\w-]+):(?: *#.*)?$", WORKFLOW[WORKFLOW.index("\njobs:\n") :], re.MULTILINE)
    needs = re.search(r"^    needs: \[(.*)\]$", _check_job(), re.MULTILINE)
    assert needs is not None
    # upgrade-notes is a required check of its own, and it is skipped on main.
    assert set(needs[1].split(", ")) == set(jobs) - {"check", "upgrade-notes"}
    assert "\n    if: always()\n" in _check_job()
    assert "\n    name:" not in _check_job()  # a name would replace `check`, the context main requires


@pytest.mark.skipif(shutil.which("jq") is None, reason="needs jq")
@pytest.mark.parametrize("static", ["success", "failure", "cancelled", "skipped"])
@pytest.mark.parametrize("tests", ["success", "failure", "cancelled", "skipped"])
def test_the_check_job_passes_only_when_every_job_succeeded(static: str, tests: str) -> None:
    script = "\n".join(line.strip() for line in _check_job().split("run: |\n")[1].splitlines())
    needs = json.dumps({"static": {"result": static, "outputs": {}}, "tests": {"result": tests, "outputs": {}}})
    done = subprocess.run(["bash", "-e", "-c", script], env={"NEEDS": needs, "PATH": "/usr/bin:/bin"}, check=False)
    assert (done.returncode == 0) == (static == tests == "success")
