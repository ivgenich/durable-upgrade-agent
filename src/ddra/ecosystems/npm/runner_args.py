"""Per-runner allowlists for the words after the runner's name, and how vitest is normalised.

Each function takes the words after the runner's name and returns the runner's argv (name included), or None.
Only the flags listed here are accepted (see flags.py for spellings and values). Left out on purpose:
- watch modes and UIs (a run that waits for changes never ends);
- flags that run fewer tests based on git or a name (`--onlyChanged`, `--changedSince`, `--changed`,
  `--testNamePattern`, `--grep`, `--test-only`, `--test-name-pattern`);
- flags that print instead of testing (`--listTests`, `--showConfig`, `--help`, `--version`, `mocha init`);
- flags that load a module the agent could have written: reporters, `--require`, `--import`, `--file`, `--ui`,
  `--test-reporter`, environments other than the built-in names, and `--experimental-test-isolation`, which
  would run the tests in node's own process;
- flags that write files the tests compare against (`--updateSnapshot`);
- `--passWithNoTests`: a run that finds no tests must not count as passing;
- node's `--test-force-exit`: it ends the process before our reporter reads the last events, so no report is
  written (node 20.19.4 and 22.23.1, even with one test). jest `--forceExit` and mocha `--exit` keep the report:
  both exit only after the reporter's run-end hook has written it;
- bail (`--bail`, mocha `-b`): on a base that already fails it stops later suites, so their tests are never seen
  as passed on base and escape the comparison; with workers the stopped set can differ from run to run.
A `--config`/`-c` file is accepted only if the agent cannot write it (path_policy protects it), so it is base
code like package.json itself. Inline JSON is refused.

Plain `vitest` (no `run`, no `--run`): vitest picks run mode by itself when stdout is not a terminal or CI is set,
and the sandbox has no terminal, so `npm test` already ran it once there. We write that down as `vitest run ...`,
so the argv we run does not depend on how vitest detects a terminal. cac reads the next word that is not a flag
as a subcommand, so no word other than a leading `run` may be a vitest subcommand name.

node:test: only `node --test [flags] [paths]`. Preloads (`--require`, `--import`) are refused: they load repo code
in the test process before our guard. No real, injection or synthetic case needs them.
"""

from ddra.ecosystems.npm.flags import FlagSpec, allowed, anything, choice, config_path, number

COVERAGE_REPORTERS = ("text", "text-summary", "lcov", "lcovonly", "html", "json", "json-summary", "cobertura",
                      "clover", "none", "teamcity", "text-lcov")  # fmt: skip
VITEST_SUBCOMMANDS = frozenset({"run", "watch", "dev", "related", "bench", "init", "list", "typecheck"})

JEST = FlagSpec(
    long={
        "ci": None,
        "runinband": None,
        "coverage": None,
        "colors": None,
        "verbose": None,
        "silent": None,
        "forceexit": None,
        "detectopenhandles": None,
        "nocache": None,
        "nowatchman": None,
        "logheapusage": None,
        "errorondeprecated": None,
        "maxworkers": number,
        "testtimeout": number,
        "env": choice("node", "jsdom"),
        "testenvironment": choice("node", "jsdom"),
        "coverageprovider": choice("babel", "v8"),
        "coveragereporters": choice(*COVERAGE_REPORTERS),
        "testpathignorepatterns": anything,
        "config": config_path,
    },
    short={"i": None, "c": config_path},
    positional=anything,
)

VITEST = FlagSpec(
    long={
        "run": None,
        "coverage": None,
        "globals": None,
        "silent": None,
        "nofileparallelism": None,
        "testtimeout": number,
        "hooktimeout": number,
        "maxworkers": number,
        "environment": choice("node", "jsdom", "happy-dom", "edge-runtime"),
        "pool": choice("threads", "forks", "vmThreads", "vmForks"),
        "config": config_path,
    },
    short={"c": config_path},
    positional=lambda word: anything(word) and word not in VITEST_SUBCOMMANDS,
)

MOCHA = FlagSpec(
    long={
        "recursive": None,
        "exit": None,
        "colors": None,
        "checkleaks": None,
        "fulltrace": None,
        "forbidonly": None,
        "forbidpending": None,
        "parallel": None,
        "sort": None,
        "asynconly": None,
        "inlinediffs": None,
        "timeout": number,
        "slow": number,
        "jobs": number,
        "extension": anything,
        "spec": anything,
        "ignore": anything,
        "config": config_path,
    },
    short={"c": None, "C": None, "p": None, "S": None, "A": None, "t": number, "s": number, "j": number},
    positional=lambda word: anything(word) and word != "init",
)

NODE_TEST = FlagSpec(
    long={
        "testconcurrency": number,
        "testtimeout": number,
        "experimentaltestcoverage": None,
    },
    short={},
    positional=anything,
)

WRAPPER = FlagSpec(
    long={
        "checkcoverage": None,
        "perfile": None,
        "skipfull": None,
        "skipempty": None,
        "clean": None,
        "noclean": None,
        "cache": None,
        "nocache": None,
        "silent": None,
        "reporter": choice(*COVERAGE_REPORTERS),
        "lines": number,
        "branches": number,
        "functions": number,
        "statements": number,
    },
    short={},
    positional=lambda _: False,
)


def jest(args: tuple[str, ...]) -> tuple[str, ...] | None:
    return ("jest", *args) if allowed(args, JEST) else None


def mocha(args: tuple[str, ...]) -> tuple[str, ...] | None:
    return ("mocha", *args) if allowed(args, MOCHA) else None


def vitest(args: tuple[str, ...]) -> tuple[str, ...] | None:
    leading_run = args[:1] == ("run",)
    if not allowed(args[1:] if leading_run else args, VITEST):
        return None
    if leading_run or "--run" in args:
        return ("vitest", *args)
    return ("vitest", "run", *args)


def node_test(args: tuple[str, ...]) -> tuple[str, ...] | None:
    if args[:1] != ("--test",) or not allowed(args[1:], NODE_TEST):
        return None
    return ("node", *args)


def wrapper_flags(flags: tuple[str, ...]) -> bool:
    """nyc/c8 flags: each must be `--name=value` or an on/off flag, so the command word is never a guess."""
    return all(f.startswith("--") and allowed((f,), WRAPPER) for f in flags)
