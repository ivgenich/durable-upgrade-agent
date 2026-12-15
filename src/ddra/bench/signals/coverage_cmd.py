"""The visible-test command with coverage switched on, plus the probe that reads it (`probe_js`).

Coverage comes from tools the case already has, never from a new install:
  jest     the runner's own --coverage (istanbul JSON); jest ships it
  vitest   --coverage with the v8 provider, only when @vitest/coverage-v8 is in the lockfile
  else     Node's built-in NODE_V8_COVERAGE (mocha, node --test, ava, ts-node, vitest without the provider)
NODE_V8_COVERAGE is set in every case, so a file the runner's own report leaves out can still be read from V8.
The test's exit code is printed after the probe's line; the command itself always exits 0.
"""

import base64
import json
import re
import shlex
from dataclasses import dataclass

from ddra.bench.signals.probe_js import COV_DIR, MARKER, PROBE

RC_MARKER = "DDRA-SIGNALS-RC "
_NO_COVERAGE = re.compile(r"\s--no-coverage\b|\s--coverage=false\b")


@dataclass(frozen=True)
class Runner:
    name: str  # "jest", "vitest-v8" or "node-v8"
    via_script: str  # "" (the command runs the tool), "npm" or "yarn" (the tool is behind a package script)


def detect(test_cmd: str, scripts: dict[str, str], lockfile_text: str) -> Runner:
    """Which coverage path a case takes, from its test command, package.json scripts and lockfile text."""
    words = shlex.split(test_cmd.split("&&")[-1])
    tool, via = "", ""
    if "jest" in words:
        tool = "jest"
    elif "vitest" in words:
        tool = "vitest"
    elif words[:2] in (["npm", "test"], ["yarn", "test"]) or (words[:1] == ["yarn"] and len(words) > 1):
        script_name = "test" if words[1] == "test" else words[1]
        first = shlex.split(scripts.get(script_name, "") or "x")[0]
        if first in ("jest", "vitest"):
            tool, via = first, words[0]
    if tool == "vitest":
        has_v8 = "@vitest/coverage-v8" in lockfile_text
        return Runner("vitest-v8" if has_v8 else "node-v8", via if has_v8 else "")
    return Runner(tool or "node-v8", via if tool else "")


def _flags(runner: Runner, files: list[str]) -> list[str]:
    out = f"{COV_DIR}/istanbul"
    if runner.name == "jest":
        return [
            "--coverage", "--coverageReporters=json", f"--coverageDirectory={out}",
            *[f"--collectCoverageFrom=**/{f}" for f in files],
        ]  # fmt: skip
    if runner.name == "vitest-v8":
        return [
            "--coverage.enabled=true", "--coverage.provider=v8", "--coverage.reporter=json",
            f"--coverage.reportsDirectory={out}", *[f"--coverage.include=**/{f}" for f in files],
        ]  # fmt: skip
    return []


def with_coverage(test_cmd: str, runner: Runner, files: list[str]) -> str:
    """The visible-test command with the runner's coverage flags appended."""
    flags = _flags(runner, files)
    if not flags:
        return test_cmd
    cmd = _NO_COVERAGE.sub("", test_cmd)
    sep = " --" if runner.via_script == "npm" else ""
    return f"{cmd}{sep} {shlex.join(flags)}"


def script(
    test_cmd: str, runner: Runner, files: dict[str, list[int]], repo: str = "/sandbox/repo", prefix: str = ""
) -> str:
    """The whole check command: coverage on, the tests, then the probe; prints MARKER and RC_MARKER lines."""
    spec = base64.b64encode(json.dumps({"repo": repo, "files": files}).encode()).decode()
    probe = base64.b64encode(PROBE.encode()).decode()
    run = with_coverage(test_cmd, runner, sorted(f.removeprefix(prefix) for f in files))
    return (
        f"mkdir -p {COV_DIR}/v8 && export NODE_V8_COVERAGE={COV_DIR}/v8 DDRA_SIG_SPEC={spec}; "
        f"( {run} ); rc=$?; unset NODE_V8_COVERAGE; cd {repo}; "
        f"echo {probe} | base64 -d > /tmp/ddra-probe.js && node /tmp/ddra-probe.js {COV_DIR}; "
        f"echo; echo {RC_MARKER.strip()} $rc; exit 0"
    )


def parse(output: str) -> tuple[dict[str, dict[str, object]] | None, int | None]:
    """(probe result, test exit code) from a check's output tail; None where a line is missing."""
    result: dict[str, dict[str, object]] | None = None
    rc: int | None = None
    for line in output.splitlines():
        if line.startswith(MARKER):
            result = json.loads(line[len(MARKER) :])
        elif line.startswith(RC_MARKER):
            rc = int(line[len(RC_MARKER) :].strip())
    return result, rc
