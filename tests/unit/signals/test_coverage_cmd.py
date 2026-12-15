from ddra.bench.signals.coverage_cmd import RC_MARKER, Runner, detect, parse, script, with_coverage
from ddra.bench.signals.probe_js import MARKER


def test_jest_in_the_command_is_found_directly() -> None:
    assert detect("TZ=UTC npx jest src/a.spec.ts --no-coverage", {}, "") == Runner("jest", "")


def test_jest_behind_npm_test_uses_the_script_separator() -> None:
    runner = detect("npm test", {"test": "jest --forceExit"}, "")
    assert runner == Runner("jest", "npm")
    cmd = with_coverage("npm test", runner, ["src/a.ts"])
    assert cmd.startswith("npm test -- --coverage ")
    assert "'--collectCoverageFrom=**/src/a.ts'" in cmd


def test_yarn_script_and_no_coverage_flag_removed() -> None:
    runner = detect("yarn test src/x.spec.js --runInBand", {"test": "jest"}, "")
    assert runner == Runner("jest", "yarn")
    assert "--no-coverage" not in with_coverage("yarn test x --no-coverage", runner, ["a.js"])


def test_vitest_uses_its_v8_provider_only_when_installed() -> None:
    assert detect("npm test", {"test": "vitest run"}, "node_modules/@vitest/coverage-v8").name == "vitest-v8"
    assert detect("npm test", {"test": "vitest run"}, "node_modules/vitest") == Runner("node-v8", "")


def test_other_runners_get_node_v8_coverage_only() -> None:
    runner = detect("npx mocha test/index.js", {}, "")
    assert runner == Runner("node-v8", "")
    assert with_coverage("npx mocha test/index.js", runner, ["a.js"]) == "npx mocha test/index.js"


def test_script_sets_coverage_and_always_exits_zero() -> None:
    s = script("npx mocha", Runner("node-v8", ""), {"a.js": [1]})
    assert "NODE_V8_COVERAGE=/tmp/ddra-cov/v8" in s
    assert s.endswith("exit 0")


def test_parse_reads_the_probe_and_exit_code_lines() -> None:
    out = f'noise\n{MARKER}{{"a.js": {{"covered": [1]}}}}\n\n{RC_MARKER}3\n'
    probe, rc = parse(out)
    assert probe == {"a.js": {"covered": [1]}}
    assert rc == 3
    assert parse("nothing") == (None, None)
