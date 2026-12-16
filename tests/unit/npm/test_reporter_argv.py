"""How our reporter is attached to each runner's argv (ecosystems.npm.reporter_argv). Pure: no node needed."""

import json
from pathlib import Path

import pytest

from ddra.ecosystems.npm import reporter_argv, test_runner
from ddra.ecosystems.npm.reporter_argv import instrument, reporter_words
from ddra.ecosystems.npm.test_runner import Runner

ROOT = Path(__file__).resolve().parents[3]
REAL_CASES = json.loads((ROOT / "tests" / "fixtures" / "npm_scripts" / "real_cases.json").read_text())["cases"]


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("jest", ("jest", "--testLocationInResults", "--reporters=default", "--reporters=/ddra/jest.cjs")),
        (
            "jest --ci -i src",
            ("jest", "--ci", "-i", "src", "--testLocationInResults", "--reporters=default",
             "--reporters=/ddra/jest.cjs"),
        ),
        ("vitest", ("vitest", "run", "--reporter=default", "--reporter=/ddra/vitest.mjs")),
        ("mocha --exit test/", ("mocha", "--exit", "test/", "--reporter=/ddra/mocha.cjs")),
        (
            "nyc --reporter=lcov mocha",
            ("nyc", "--reporter=lcov", "mocha", "--reporter=/ddra/mocha.cjs"),
        ),
        (
            "node --test",
            ("node", "--test", "--test-reporter=spec", "--test-reporter-destination=stdout",
             "--test-reporter=/ddra/node_test.mjs", "--test-reporter-destination=stdout"),
        ),
        (
            "c8 --check-coverage node --test --test-concurrency=1 test/",
            ("c8", "--check-coverage", "node", "--test", "--test-reporter=spec", "--test-reporter-destination=stdout",
             "--test-reporter=/ddra/node_test.mjs", "--test-reporter-destination=stdout", "--test-concurrency=1",
             "test/"),
        ),
    ],
)  # fmt: skip
def test_instrument(script: str, expected: tuple[str, ...]) -> None:
    found = test_runner.parse(script)
    assert found is not None
    assert instrument(found) == expected


def test_env_is_not_touched() -> None:
    found = test_runner.parse("CI=1 TZ=UTC jest")
    assert found is not None
    assert instrument(found)[:1] == ("jest",)
    assert found.env == (("CI", "1"), ("TZ", "UTC"))


def test_reporter_dir_is_a_parameter() -> None:
    assert reporter_words("mocha", "/x/") == ("--reporter=/x/mocha.cjs",)


def _without(argv: tuple[str, ...], words: tuple[str, ...]) -> tuple[str, ...]:
    rest = list(argv)
    for word in words:
        rest.remove(word)
    return tuple(rest)


def test_only_reporter_words_are_added_on_every_real_case() -> None:
    """On each real case step 1 accepts, the instrumented argv is the case's argv plus our words and nothing else,
    in the same order, so the same tests run."""
    checked = 0
    for case in REAL_CASES.values():
        found = test_runner.from_scripts(case["scripts"])
        if found is None:
            continue
        argv = instrument(found)
        assert _without(argv, reporter_words(found.kind)) == found.argv
        checked += 1
    assert checked == 16  # 15 real cases and one outside the manifest


def test_every_reporter_file_is_in_the_repo() -> None:
    names = {p.name for p in reporter_argv.SOURCE_DIR.iterdir()}
    assert {*reporter_argv.FILES.values(), "report.cjs"} <= names


def test_a_node_argv_without_test_is_refused() -> None:
    with pytest.raises(ValueError, match="node:test"):
        instrument(Runner("node_test", ("node", "x.js")))
