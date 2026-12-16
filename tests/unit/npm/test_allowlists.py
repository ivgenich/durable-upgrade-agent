"""The allowlists, pinned: a flag or env name added to them must be added here too, on purpose."""

import pytest

from ddra.ecosystems.npm import flags, runner_args, test_runner
from ddra.ecosystems.npm.flags import FlagSpec

ON_OFF = None
VALUE = "value"


def shape(table: dict[str, flags.Check | None]) -> dict[str, str | None]:
    return {name: ON_OFF if check is None else VALUE for name, check in table.items()}


@pytest.mark.parametrize(
    ("spec", "long", "short"),
    [
        (
            runner_args.JEST,
            {
                **dict.fromkeys(
                    [
                        "ci",
                        "runinband",
                        "coverage",
                        "colors",
                        "verbose",
                        "silent",
                        "bail",
                        "forceexit",
                        "detectopenhandles",
                        "nocache",
                        "passwithnotests",
                        "nowatchman",
                        "logheapusage",
                        "errorondeprecated",
                    ],
                    ON_OFF,
                ),
                **dict.fromkeys(
                    [
                        "maxworkers",
                        "testtimeout",
                        "env",
                        "testenvironment",
                        "coverageprovider",
                        "coveragereporters",
                        "testpathignorepatterns",
                        "config",
                    ],
                    VALUE,
                ),
            },
            {"i": ON_OFF, "b": ON_OFF, "c": VALUE},
        ),
        (
            runner_args.VITEST,
            {
                **dict.fromkeys(
                    ["run", "coverage", "globals", "passwithnotests", "silent", "nofileparallelism"], ON_OFF
                ),
                **dict.fromkeys(
                    ["testtimeout", "hooktimeout", "maxworkers", "bail", "environment", "pool", "config"], VALUE
                ),
            },
            {"c": VALUE},
        ),
        (
            runner_args.MOCHA,
            {
                **dict.fromkeys(
                    [
                        "recursive",
                        "exit",
                        "colors",
                        "bail",
                        "checkleaks",
                        "fulltrace",
                        "forbidonly",
                        "forbidpending",
                        "parallel",
                        "sort",
                        "asynconly",
                        "inlinediffs",
                    ],
                    ON_OFF,
                ),
                **dict.fromkeys(["timeout", "slow", "jobs", "extension", "spec", "ignore", "config"], VALUE),
            },
            {**dict.fromkeys("bcCpSA", ON_OFF), **dict.fromkeys("tsj", VALUE)},
        ),
        (
            runner_args.NODE_TEST,
            {
                "testconcurrency": VALUE,
                "testtimeout": VALUE,
                "testforceexit": ON_OFF,
                "experimentaltestcoverage": ON_OFF,
            },
            {},
        ),
        (
            runner_args.WRAPPER,
            {
                **dict.fromkeys(
                    [
                        "checkcoverage",
                        "perfile",
                        "skipfull",
                        "skipempty",
                        "clean",
                        "noclean",
                        "cache",
                        "nocache",
                        "silent",
                    ],
                    ON_OFF,
                ),
                **dict.fromkeys(["reporter", "lines", "branches", "functions", "statements"], VALUE),
            },
            {},
        ),
    ],
    ids=["jest", "vitest", "mocha", "node_test", "nyc/c8"],
)
def test_flag_tables(spec: FlagSpec, long: dict[str, str | None], short: dict[str, str | None]) -> None:
    assert shape(dict(spec.long)) == long
    assert shape(dict(spec.short)) == short


def test_env_names() -> None:
    assert frozenset({"CI", "TZ", "NODE_ENV", "FORCE_COLOR", "NO_COLOR", "LANG", "LC_ALL"}) == test_runner.ENV_NAMES


def test_vitest_subcommands() -> None:
    assert {"run", "watch", "dev", "related", "bench", "init", "list", "typecheck"} == runner_args.VITEST_SUBCOMMANDS


@pytest.mark.parametrize(
    ("name", "expected"),
    [("watchAll", "watchall"), ("watch-all", "watchall"), ("watch_all", "watchall"), ("no-watchman", "nowatchman")],
)
def test_norm(name: str, expected: str) -> None:
    assert flags.norm(name) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("jest.config.js", True),
        ("./jest.config.ts", True),
        ("config/jest.json", True),
        (".mocharc.json", True),
        ("vitest.config.mts", True),
        ("src/cfg.js", False),  # the agent may write it
        ("test/helpers.ts", False),
        ("../jest.config.js", False),
        ("/etc/jest.json", False),
        ('{"watchAll":true}', False),
        ("", False),
        (".", False),
    ],
)
def test_config_path(value: str, expected: bool) -> None:
    assert flags.config_path(value) is expected
