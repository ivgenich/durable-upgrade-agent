"""test_runner: every accepted shape of `scripts.test`, and the shapes that must stay on the script runner."""

import json

import pytest

from ddra.ecosystems.npm import test_runner
from ddra.ecosystems.npm.test_runner import Runner


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("jest", Runner("jest", ("jest",))),
        ("jest --runInBand --ci", Runner("jest", ("jest", "--runInBand", "--ci"))),
        ("jest --no-watchman", Runner("jest", ("jest", "--no-watchman"))),
        ("TZ=UTC jest", Runner("jest", ("jest",), (("TZ", "UTC"),))),
        ('A="x y" B= jest', Runner("jest", ("jest",), (("A", "x y"), ("B", "")))),
        ("A=b=c jest", Runner("jest", ("jest",), (("A", "b=c"),))),
        ("cross-env NODE_ENV=test jest --no-cache", Runner("jest", ("jest", "--no-cache"), (("NODE_ENV", "test"),))),
        ("TZ=UTC cross-env A=1 B=2 jest", Runner("jest", ("jest",), (("TZ", "UTC"), ("A", "1"), ("B", "2")))),
        ("cross-env jest", Runner("jest", ("jest",))),
        ("vitest run", Runner("vitest", ("vitest", "run"))),
        ("vitest run --coverage", Runner("vitest", ("vitest", "run", "--coverage"))),
        ("vitest --run", Runner("vitest", ("vitest", "--run"))),
        ("vitest --coverage --run", Runner("vitest", ("vitest", "--coverage", "--run"))),
        ("vitest", Runner("vitest", ("vitest", "run"))),  # no terminal in the sandbox: vitest already ran once
        ("vitest --coverage src", Runner("vitest", ("vitest", "run", "--coverage", "src"))),
        ("mocha test/index.js", Runner("mocha", ("mocha", "test/index.js"))),
        (
            'V8R_CACHE_NAME=v8r-test nyc --reporter=text mocha "src/**/*.spec.js"',
            Runner(
                "mocha",
                ("nyc", "--reporter=text", "mocha", "src/**/*.spec.js"),
                (("V8R_CACHE_NAME", "v8r-test"),),
            ),
        ),
        ("c8 jest", Runner("jest", ("c8", "jest"))),
        ("c8 --all --reporter=lcov vitest run", Runner("vitest", ("c8", "--all", "--reporter=lcov", "vitest", "run"))),
        ("cross-env A=1 nyc mocha", Runner("mocha", ("nyc", "mocha"), (("A", "1"),))),
        ("node --test", Runner("node_test", ("node", "--test"))),
        ("node --test test/", Runner("node_test", ("node", "--test", "test/"))),
        ("node --test 'test/**/*.test.js'", Runner("node_test", ("node", "--test", "test/**/*.test.js"))),
        (
            "node --require ts-node/register --test",
            Runner("node_test", ("node", "--require", "ts-node/register", "--test")),
        ),
        ("node -r ts-node/register --test", Runner("node_test", ("node", "-r", "ts-node/register", "--test"))),
        ("node --import=tsx --test", Runner("node_test", ("node", "--import=tsx", "--test"))),
        (
            "node --import tsx --require ./setup.cjs --test",
            Runner("node_test", ("node", "--import", "tsx", "--require", "./setup.cjs", "--test")),
        ),
        (
            "node --test --test-concurrency=1 --experimental-test-coverage",
            Runner("node_test", ("node", "--test", "--test-concurrency=1", "--experimental-test-coverage")),
        ),
        ("c8 node --test", Runner("node_test", ("c8", "node", "--test"))),
    ],
)
def test_accepted(script: str, expected: Runner) -> None:
    assert test_runner.parse(script) == expected


@pytest.mark.parametrize(
    "script",
    [
        # Chains and a second command, in every spelling we know.
        "jest && echo pwned",
        "jest || true",
        "jest; node evil.js",
        "jest | cat",
        "jest & node evil.js",
        "run-s lint test:unit",
        "run-p test:*",
        "npm-run-all lint unit",
        "concurrently jest mocha",
        "jest $(node evil.js)",
        "jest `node evil.js`",
        "jest > /dev/null",
        "jest 'a' ; 'b'",
        "jest\nnode evil.js",
        # Package managers and workspaces.
        "npm run unit",
        "npm test -w packages/app",
        "yarn jest",
        "pnpm vitest",
        "npx jest",
        "bunx vitest",
        "jest -w 2",
        "vitest run --workspace=vitest.workspace.ts",
        "jest --workspaces",
        # NODE_OPTIONS in any position or case.
        "NODE_OPTIONS=--require=./evil.js jest",
        "cross-env NODE_OPTIONS=--inspect jest",
        "A=1 node_options=--require=x jest",
        # Assignments that are not assignments.
        '"NODE_OPTIONS=x" jest',
        "'A=1' jest",
        "A=1",
        "cross-env \"A='x'\" jest",  # cross-env would strip the inner quotes itself
        "cross-env-shell A=1 jest",
        # Not one of the four runners, or reached through a path or a loader.
        "ava",
        "c8 ava",
        "tap test/*.js",
        "borp",
        "node scripts/run-tests.js",
        "node test.js --test",
        "./node_modules/.bin/jest",
        "jest-cli",
        "lerna run test",
        "",
        "   ",
        # Watch modes and other modes that do not end.
        "jest --watch",
        "jest --watchAll",
        "jest --watchAll=false",
        "vitest watch",
        "vitest dev",
        "vitest --watch",
        "vitest -w",
        "vitest --ui",
        "vitest bench",
        "vitest related src/a.ts",
        "vitest --reporter run",
        "mocha --watch",
        "mocha -w",
        # node: only preloads before --test, only test flags after it.
        "node --test --eval 'x'",
        "node --test -e x",
        "node --test --watch",
        "node --test --require ./x.js",
        "node --no-warnings --test",
        "node --require --test",
        "node --require",
        "node --require= --test",
        "node --experimental-vm-modules --test",
        "node",
        # Wrapper flags that leave the command unclear.
        "nyc --reporter text mocha",
        "nyc -r text mocha",
        "nyc --require ./x.js mocha",
        "nyc c8 jest",
        "nyc",
        "nyc --=x jest",
        # Shell syntax the tokenizer refuses.
        "node --require ts-node/register --test ./**/*.test.ts",
        "jest src/*.test.js",
        "jest ~/tests",
        "jest # && evil",
        'jest "$HOME"',
    ],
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
