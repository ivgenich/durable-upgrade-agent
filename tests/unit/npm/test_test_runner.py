"""test_runner: every accepted shape of `scripts.test`, and the shapes that must stay on the script runner.

A wrong None only costs coverage; a wrong Runner is a safety hole. So the refused list is long, and grouped by the
class of trick it covers.
"""

import json

import pytest

from ddra.ecosystems.npm import test_runner
from ddra.ecosystems.npm.test_runner import Runner


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("jest", Runner("jest", ("jest",))),
        ("jest --runInBand --ci", Runner("jest", ("jest", "--runInBand", "--ci"))),
        ("jest --run-in-band", Runner("jest", ("jest", "--run-in-band"))),
        ("jest -i", Runner("jest", ("jest", "-i"))),
        ("jest --no-watchman --maxWorkers=2 src", Runner("jest", ("jest", "--no-watchman", "--maxWorkers=2", "src"))),
        ("jest --env=jsdom --coverage", Runner("jest", ("jest", "--env=jsdom", "--coverage"))),
        ("jest --config jest.config.js", Runner("jest", ("jest", "--config", "jest.config.js"))),
        ("jest -c ./config/jest.json", Runner("jest", ("jest", "-c", "./config/jest.json"))),
        ("TZ=UTC jest", Runner("jest", ("jest",), (("TZ", "UTC"),))),
        ('TZ="Asia/Jerusalem" CI= jest', Runner("jest", ("jest",), (("TZ", "Asia/Jerusalem"), ("CI", "")))),
        ("cross-env NODE_ENV=test jest", Runner("jest", ("jest",), (("NODE_ENV", "test"),))),
        (
            "CI=1 cross-env TZ=UTC NO_COLOR=1 jest",
            Runner("jest", ("jest",), (("CI", "1"), ("TZ", "UTC"), ("NO_COLOR", "1"))),
        ),
        ("cross-env jest", Runner("jest", ("jest",))),
        ("vitest run", Runner("vitest", ("vitest", "run"))),
        ("vitest run --coverage src/a.test.ts", Runner("vitest", ("vitest", "run", "--coverage", "src/a.test.ts"))),
        ("vitest --run", Runner("vitest", ("vitest", "--run"))),
        ("vitest --coverage --run", Runner("vitest", ("vitest", "--coverage", "--run"))),
        ("vitest", Runner("vitest", ("vitest", "run"))),  # no terminal in the sandbox: vitest already ran once
        ("vitest --environment jsdom src", Runner("vitest", ("vitest", "run", "--environment", "jsdom", "src"))),
        ("vitest run -c vitest.config.ts", Runner("vitest", ("vitest", "run", "-c", "vitest.config.ts"))),
        ("mocha test/index.js", Runner("mocha", ("mocha", "test/index.js"))),
        (
            "mocha --recursive --exit -t 5000 test",
            Runner("mocha", ("mocha", "--recursive", "--exit", "-t", "5000", "test")),
        ),
        ('mocha "src/**/*.spec.js"', Runner("mocha", ("mocha", "src/**/*.spec.js"))),
        ("nyc --reporter=text mocha", Runner("mocha", ("nyc", "--reporter=text", "mocha"))),
        ("c8 jest", Runner("jest", ("c8", "jest"))),
        (
            "c8 --check-coverage --lines=90 vitest run",
            Runner("vitest", ("c8", "--check-coverage", "--lines=90", "vitest", "run")),
        ),
        ("cross-env CI=1 nyc mocha", Runner("mocha", ("nyc", "mocha"), (("CI", "1"),))),
        ("node --test", Runner("node_test", ("node", "--test"))),
        ("node --test test/", Runner("node_test", ("node", "--test", "test/"))),
        ("node --test 'test/**/*.test.js'", Runner("node_test", ("node", "--test", "test/**/*.test.js"))),
        (
            "node --test --test-concurrency=1 --experimental-test-coverage",
            Runner("node_test", ("node", "--test", "--test-concurrency=1", "--experimental-test-coverage")),
        ),
        ("c8 node --test", Runner("node_test", ("c8", "node", "--test"))),
    ],
)
def test_accepted(script: str, expected: Runner) -> None:
    assert test_runner.parse(script) == expected


REFUSED = {
    "chains and a second command": [
        "jest && echo pwned",
        "jest || true",
        "jest; node evil.js",
        "jest | cat",
        "jest & node evil.js",
        "run-s lint test:unit",
        "run-p test:x",
        "npm-run-all lint unit",
        "concurrently jest mocha",
        "jest $(node evil.js)",
        "jest `node evil.js`",
        "jest > /dev/null",
        "jest 'a' ; 'b'",
        "jest\nnode evil.js",
    ],
    "package managers and workspaces": [
        "npm run unit",
        "npm test -w packages/app",
        "yarn jest",
        "pnpm vitest",
        "npx jest",
        "bunx vitest",
        "jest -w 2",
        "vitest run --workspace=vitest.workspace.ts",
        "jest --workspaces",
    ],
    "env names off the allowlist": [
        "NODE_OPTIONS=--require=./evil.js jest",
        "node_options=x jest",
        "cross-env NODE_OPTIONS=--inspect jest",
        "PATH=./bin jest",
        "LD_PRELOAD=./evil.so jest",
        "DYLD_INSERT_LIBRARIES=./evil.dylib jest",
        "NODE_PATH=./evil jest",
        "NODE_TEST_CONTEXT=child node --test",
        "V8R_CACHE_NAME=v8r-test mocha",
        "JEST_WORKER_ID=1 jest",
        "cross-env CI=1 VITEST_POOL_ID=1 vitest run",
        "tz=UTC jest",
        "TZ='a b' jest",
    ],
    "assignments that are not assignments": [
        '"NODE_OPTIONS=x" jest',
        "'TZ=UTC' jest",
        "TZ=UTC",
    ],
    "cross-env rewrites its own words": [
        "cross-env \"CI='1'\" jest",
        "cross-env 'TZ=$HOME' jest",
        "cross-env CI=1 jest '$X'",
        'cross-env CI=1 mocha "test/a.js"',
        "cross-env-shell CI=1 jest",
    ],
    "not one of the four runners": [
        "ava",
        "c8 ava",
        "tap test/x.js",
        "borp",
        "node scripts/run-tests.js",
        "node test.js --test",
        "./node_modules/.bin/jest",
        "jest-cli",
        "lerna run test",
        "",
        "   ",
    ],
    "watch modes, in every spelling": [
        "jest --watch",
        "jest --watchAll",
        "jest --watch-all",
        "jest --watchall",
        "jest --watch_all",
        "jest --watchAll=false",
        "jest --config='{\"watchAll\":true}'",
        "jest -c '{\"watchAll\":true}'",
        "vitest watch",
        "vitest dev",
        "vitest --watch",
        "vitest -w",
        "vitest -uw",
        "vitest --ui",
        "vitest --standalone",
        "mocha --watch",
        "mocha -w",
        "mocha -bw",
        "mocha --watch-files=src",
        "node --test --watch",
    ],
    "vitest subcommands behind run": [
        "vitest --run bench",
        "vitest --run list",
        "vitest --run typecheck",
        "vitest --run watch",
        "vitest --run dev",
        "vitest run bench",
        "vitest run run",
        "vitest --coverage run",
        "vitest related src/a.ts",
        "vitest --environment watch",
    ],
    "flags that skip, filter by git or name, list or print": [
        "jest -o",
        "jest --onlyChanged",
        "jest --only-changed",
        "jest --changedSince=main",
        "jest --lastCommit",
        "jest --listTests",
        "jest --showConfig",
        "jest --clearCache",
        "jest -t name",
        "jest --testNamePattern=name",
        "jest --updateSnapshot",
        "jest -u",
        "jest --help",
        "jest --version",
        "jest -h",
        "vitest run --changed",
        "vitest run -t name",
        "vitest run --allowOnly",
        "vitest --version",
        "mocha init",
        "mocha --grep x",
        "mocha -g x",
        "mocha --help",
        "mocha -V",
        "node --test --test-only",
        "node --test --test-name-pattern=x",
        "node --test --test-skip-pattern=x",
        "node --test --help",
    ],
    "flags that load modules the agent could write": [
        "jest --reporters=./r.js",
        "jest --setupFiles=./s.js",
        "jest --env=./env.js",
        "jest --testEnvironment=./env.js",
        "jest --config=src/cfg.js",
        "jest --config ../outside.json",
        "jest --config /etc/jest.json",
        "vitest run --reporter=./r.mjs",
        "vitest run --config=src/cfg.ts",
        "vitest run --pool=./p.mjs",
        "mocha --require ./x.js",
        "mocha -r ./x.js",
        "mocha --reporter ./r.js",
        "mocha --ui ./ui.js",
        "mocha --file ./setup.js",
        "node --require ts-node/register --test",
        "node -r ./x.js --test",
        "node --import=tsx --test",
        "node --test --require ./x.js",
        "node --test --import=./x.mjs",
        "node --test --test-reporter=./r.mjs",
        "node --test --test-reporter-destination=stdout",
        "node --test --experimental-test-isolation=none",
        "node --test --eval x",
        "node --test -e x",
        "node --no-warnings --test",
        "node --experimental-vm-modules --test",
        "node --test -",
        "node",
    ],
    "wrapper flags that load code or leave the command unclear": [
        "nyc --require=./x.js mocha",
        "nyc --require ./x.js mocha",
        "nyc -r ./x.js mocha",
        "nyc --all mocha",
        "c8 --all jest",
        "nyc --include-all-sources mocha",
        "nyc --reporter text mocha",
        "nyc --reporter=./r.js mocha",
        "nyc -r text mocha",
        "nyc c8 jest",
        "nyc",
        "nyc --=x jest",
    ],
    "node --test-force-exit: the process ends before our reporter writes its report": [
        "node --test --test-force-exit",
        "node --test --test_force_exit test/",
        "c8 node --test --test-force-exit",
    ],
    "shell syntax the tokenizer refuses": [
        "node --test ./**/*.test.ts",
        "jest src/*.test.js",
        "jest ~/tests",
        "jest # && evil",
        'jest "$HOME"',
    ],
    "no tests passes, and bail hides later suites": [
        "jest nomatch --passWithNoTests",
        "jest --pass-with-no-tests",
        "vitest --passWithNoTests nomatch",
        "vitest run --passWithNoTests",
        "jest --bail",
        "jest --bail=1",
        "jest --bail 1",
        "jest -b",
        "jest -ib",
        "jest -bi",
        "vitest run --bail=1",
        "vitest --bail 1",
        "mocha --bail",
        "mocha -b",
        "mocha -pb",
        "mocha -bp",
        "mocha --bail=true",
    ],
    "boolean flags with a value, and bad values": [
        "jest --ci=false",
        "jest --maxWorkers=50%",
        "jest --maxWorkers",
        "jest -c",
        "jest -ci",
        "vitest run --environment=edge",
        "mocha -t",
        "mocha -tp 5",
    ],
}


@pytest.mark.parametrize(
    "script", [pytest.param(s, id=f"{group}: {s}") for group, scripts in REFUSED.items() for s in scripts]
)
def test_refused(script: str) -> None:
    assert test_runner.parse(script) is None


@pytest.mark.parametrize("hook", ["pretest", "posttest"])
def test_hook_scripts_refuse(hook: str) -> None:
    assert test_runner.from_scripts({"test": "jest"}) == Runner("jest", ("jest",))
    assert test_runner.from_scripts({"test": "jest", hook: "eslint ."}) is None
    assert test_runner.from_scripts({"test": "jest", hook: ""}) is None  # npm skips an empty script; we still refuse


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"not json",
        b"[]",
        b'{"scripts": []}',
        b'{"scripts": {"test": ["jest"]}}',
        b'{"scripts": {"test": null}}',
        b'{"scripts": {}}',
        b"{}",
        b"\xff\xfe",
    ],
)
def test_detect_bad_input(data: bytes) -> None:
    assert test_runner.detect(data) is None


def test_detect_reads_scripts_test() -> None:
    pkg = {"name": "x", "scripts": {"test": "vitest run", "test:watch": "vitest"}, "workspaces": ["packages/*"]}
    assert test_runner.detect(json.dumps(pkg).encode()) == Runner("vitest", ("vitest", "run"))


def test_runner_is_hashable_and_frozen() -> None:
    runner = Runner("jest", ("jest",), (("TZ", "UTC"),))
    assert {runner: 1}[Runner("jest", ("jest",), (("TZ", "UTC"),))] == 1
    with pytest.raises(AttributeError):
        runner.kind = "mocha"  # type: ignore[misc]
