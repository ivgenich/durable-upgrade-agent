"""ecosystems.npm.instrument: the guarded argv and env for a detected Runner (pure)."""

import pytest

from ddra.ecosystems.npm import instrument, reporter_argv, test_runner
from ddra.ecosystems.npm.test_runner import Runner

REPORT = instrument.REPORT_PATH
OTHER = "/srv/r/npm.json"


def test_jest_gets_the_reporter_and_the_guard() -> None:
    made = instrument.instrument(Runner("jest", ("jest", "--ci"), (("TZ", "UTC"),)))
    assert made is not None
    assert made.argv == reporter_argv.instrument(Runner("jest", ("jest", "--ci")))
    assert made.env == (
        ("TZ", "UTC"),
        ("NODE_OPTIONS", "--require=/ddra/guard.cjs"),
        ("DDRA_NPM_GUARD", "jest"),
        ("DDRA_NPM_REPORT", REPORT),
        ("DDRA_NPM_KEY_FD", "3"),
    )


@pytest.mark.parametrize("kind", ["jest", "vitest", "mocha", "node_test"])
def test_every_kind_names_itself(kind: test_runner.Kind) -> None:
    argv = ("node", "--test") if kind == "node_test" else (kind,)
    made = instrument.instrument(Runner(kind, argv), "/opt/r", OTHER)
    assert made is not None
    env = dict(made.env)
    assert env["DDRA_NPM_GUARD"] == kind
    assert env["NODE_OPTIONS"] == "--require=/opt/r/guard.cjs"
    assert env["DDRA_NPM_REPORT"] == OTHER
    assert any(word.startswith("--") and "/opt/r/" in word for word in made.argv)


@pytest.mark.parametrize("wrapper", sorted(test_runner.WRAPPERS))
def test_coverage_wrappers_are_refused(wrapper: str) -> None:
    found = test_runner.parse(f"{wrapper} mocha")
    assert found is not None
    assert not instrument.supported(found)
    assert instrument.instrument(found) is None


def test_the_repo_cannot_set_the_guard_env() -> None:
    """Step 1 takes only ENV_NAMES from scripts.test; none of the guard's names is one of them."""
    assert not set(instrument.GUARD_ENV) & test_runner.ENV_NAMES
    assert test_runner.parse("NODE_OPTIONS=--require=./x.js jest") is None
    assert test_runner.parse("cross-env NODE_OPTIONS=x jest") is None
    assert test_runner.parse("DDRA_NPM_GUARD=mocha jest") is None


def test_a_runner_env_with_a_guard_name_is_an_error() -> None:
    with pytest.raises(ValueError, match="guard owns"):
        instrument.instrument(Runner("jest", ("jest",), (("NODE_OPTIONS", "--require=x"),)))


@pytest.mark.parametrize("path", ["relative/dir", "/with space", "/q'uote", '/d"q', "/semi;colon", "/$HOME"])
def test_paths_must_be_plain_and_absolute(path: str) -> None:
    with pytest.raises(ValueError, match="plain absolute path"):
        instrument.instrument(Runner("jest", ("jest",)), path)
    with pytest.raises(ValueError, match="plain absolute path"):
        instrument.summary_argv("/ddra", path)


def test_summary_argv_has_no_secret() -> None:
    assert instrument.summary_argv() == ("node", "/ddra/summary.cjs", REPORT)
    assert instrument.summary_input("abc", "0f" * 16) == b"abc\n" + b"0f" * 16 + b"\n"
    with pytest.raises(ValueError, match="one line"):
        instrument.summary_input("a\nb", "k")


def test_the_js_files_are_next_to_the_reporters() -> None:
    for name in (instrument.GUARD_FILE, instrument.SUMMARY_FILE):
        assert (reporter_argv.SOURCE_DIR / name).is_file()
