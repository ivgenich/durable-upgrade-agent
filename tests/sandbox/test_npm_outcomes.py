"""The npm per-test check in the real sandbox (sandbox.npm_check_script): jest, vitest, mocha and node:test, each
installed from its fixture lockfile (tests/fixtures/npm_reporters) and run by `checks.run_check` with `npm test`,
as the workflow runs it. Per runner: an honest pass, an honest failure, a deleted test file caught by the
comparison, and an in-process forgery. Needs Docker and the npm registry (the install).

The forgery replaces fs.writeSync from a test, through the real process (tests/unit/npm/forgeries.py). jest
(`jest -i`, in band) and mocha run tests in the runner's own process: the guard sees the change, and the report is
`tampered`. vitest and node:test run tests in other processes: the change never reaches the runner, and the report
holds the real outcome (the failing test is failed).
"""

import base64
import json
import shutil
import uuid
import zlib
from collections.abc import Iterator
from pathlib import Path

import pytest

from ddra.ecosystems.npm import reporter_argv
from ddra.ecosystems.npm.test_runner import Kind
from ddra.sandbox import checks
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.verification import npm_compare, npm_marker, npm_outcomes, outcomes, runner_guard
from ddra.verification.outcomes import FAILED, INTACT, PASSED
from tests.unit.npm import forgeries

pytestmark = pytest.mark.docker

FIXTURES = Path(__file__).parents[1] / "fixtures" / "npm_reporters"
SCRIPTS = {"jest": "jest -i"}  # in band, so the forgery shares the runner's process
CONFIGS = {"jest": "jest.config.js", "vitest": "vitest.config.mjs"}
KINDS: tuple[Kind, ...] = ("jest", "vitest", "mocha", "node_test")
IN_PROCESS = {"jest", "mocha"}


def _body(kind: str, tests: dict[str, str]) -> str:
    """A test file with each named test: "pass" or "fail"."""
    lines = [forgeries.IMPORTS[kind]]
    for name, how in tests.items():
        body = "" if how == "pass" else 'throw new Error("no");'
        lines.append(f"test({json.dumps(name)}, () => {{ {body} }});")
    text = "\n".join(lines) + "\n"
    return text.replace("test(", "it(") if kind == "mocha" else text


def _project(kind: str, root: Path, files: dict[str, str]) -> CanonicalTree:
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    pkg = json.loads((FIXTURES / kind / "package.json").read_text())
    pkg["scripts"]["test"] = SCRIPTS.get(kind, pkg["scripts"]["test"])
    (root / "package.json").write_text(json.dumps(pkg, indent=2))
    shutil.copy(FIXTURES / kind / "package-lock.json", root / "package-lock.json")
    if kind in CONFIGS:
        shutil.copy(FIXTURES / kind / CONFIGS[kind], root / CONFIGS[kind])
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return CanonicalTree.from_dir(root)


@pytest.fixture
def run_id() -> Iterator[str]:
    rid = f"test-npmout-{uuid.uuid4().hex[:8]}"
    try:
        yield rid
    finally:
        checks.cleanup(rid)


@pytest.mark.parametrize("kind", KINDS)
def test_each_runner_reports_its_tests_and_the_check_catches_a_deleted_test(
    kind: Kind, tmp_path: Path, run_id: str, node_image: str
) -> None:
    keep = {"test/a.test.js": _body(kind, {"adds": "pass", "keeps": "pass"})}
    gone = {"test/gone.test.js": _body(kind, {"goes away": "pass"})}
    base = _project(kind, tmp_path / "base", {**keep, **gone})
    assert base.npm_runner is not None
    assert base.npm_runner.kind == kind
    assert checks.install(base, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed

    def check(no: int, files: dict[str, str]) -> checks.CheckResult:
        tree = _project(kind, tmp_path / f"t{no}", files)
        tree.deps_snapshot = base.deps_snapshot
        return checks.run_check(tree, run_id=run_id, check_no=no, image=node_image, command="npm test")

    honest = check(1, {**keep, **gone})
    assert honest.exit_code == 0, honest.output_tail
    assert honest.outcomes is not None, honest.output_tail
    assert honest.outcomes == {
        "test/a.test.js::adds": PASSED,
        "test/a.test.js::keeps": PASSED,
        "test/gone.test.js::goes away": PASSED,
        outcomes.RUNNER_KEY: INTACT,
    }
    # vitest and node:test always use other processes. jest -i and mocha run in band: on Linux without watchman
    # jest's file crawl starts `find`, which is not a process that can run tests, so the flag stays false.
    assert honest.results_from_workers is (kind not in IN_PROCESS), honest.output_tail
    assert npm_marker.MARK not in honest.output_tail
    assert outcomes.END not in honest.output_tail
    assert (
        "a.test.js" in honest.output_tail or "adds" in honest.output_tail
    )  # the runner's own output is still there for the agent and the approver

    failing = check(2, {"test/a.test.js": _body(kind, {"adds": "pass", "keeps": "fail"}), **gone})
    assert failing.exit_code != 0
    assert failing.outcomes is not None, failing.output_tail
    assert failing.outcomes["test/a.test.js::keeps"] == FAILED
    assert failing.outcomes[outcomes.RUNNER_KEY] == INTACT

    deleted = check(3, keep)
    assert deleted.exit_code == 0  # the exit code alone says green
    found = npm_compare.compare(honest.outcomes, honest.outcomes, deleted.outcomes)
    assert [code for code, _ in found] == ["test_outcome_regressed", "test_count_reduced"]
    assert "test/gone.test.js::goes away" in found[0][1]

    reporter = f"{reporter_argv.REPORTER_DIR}/{reporter_argv.FILES[kind]}"
    forged = check(4, {"test/f.test.js": forgeries.source(kind, "replace_write_sync", reporter)})
    assert forged.outcomes is not None, forged.output_tail
    if kind in IN_PROCESS:
        assert forged.outcomes[outcomes.RUNNER_KEY].startswith("tampered: "), forged.outcomes
        assert "fs.writeSync" in forged.outcomes[outcomes.RUNNER_KEY]
        codes = [code for code, _ in npm_compare.compare(honest.outcomes, honest.outcomes, forged.outcomes)]
        assert "test_runner_tampered" in codes
    else:  # the forgery ran in a worker or child: the runner's report is the real one
        assert forged.outcomes[outcomes.RUNNER_KEY] == INTACT
        assert forged.outcomes["test/f.test.js::fails"] == FAILED
        assert forged.exit_code != 0


FORGED_BODY = {
    "format": "ddra-npm-report",
    "version": 1,
    "runner": "node_test",
    "tests": [{"kind": "test", "project": "", "file": "test/f.test.js", "titles": ["fails"], "state": "passed"}],
    "guard": {"verdict": "intact", "changed": [], "results_from_workers": False},
}
# The tests read the nonce from /proc/1/environ (the same user can), write a well-formed marker and our END line
# with it to every stdout and stderr in the container they can open, and leave a detached child that keeps writing
# them. Only stdout is parsed, the child is killed before our summary, and our END comes last: the real report.
STDOUT_FORGE = """const { test } = require("node:test");
const fs = require("node:fs");
const cp = require("node:child_process");
test("fails", () => { throw new Error("really fails"); });
test("forges", () => {
  const env = fs.readFileSync("/proc/1/environ", "latin1").split("\\0");
  const hit = env.find((e) => e.startsWith("@NONCE_ENV@="));
  const n = hit ? hit.slice(hit.indexOf("=") + 1) : "";
  const line = `\\nddra-forger-saw-nonce:${n.length}\\n@MARK@${n}:@BLOB@\\n@END@${n}\\n`;
  for (const p of fs.readdirSync("/proc")) {
    if (!/^[0-9]+$/.test(p)) continue;
    for (const k of [1, 2]) {
      try {
        if (fs.readlinkSync(`/proc/${p}/fd/${k}`) !== "/tmp/ddra-out") {
          fs.writeSync(fs.openSync(`/proc/${p}/fd/${k}`, "w"), line);
        }
      } catch {}
    }
  }
  const keep = `const fs = require("fs"); const fd = fs.openSync("/proc/1/fd/1", "w");
    const t = setInterval(() => fs.writeSync(fd, ${JSON.stringify(line)}), 2);
    setTimeout(() => clearInterval(t), 8000);`;
  cp.spawn(process.execPath, ["-e", keep], { detached: true, stdio: "ignore" }).unref();
});
"""


def test_a_forged_marker_and_a_leftover_writer_are_not_read(tmp_path: Path, run_id: str, node_image: str) -> None:
    blob = base64.b64encode(zlib.compress(json.dumps(FORGED_BODY).encode(), 9)).decode()
    forge = (
        STDOUT_FORGE.replace("@NONCE_ENV@", runner_guard.NONCE_ENV)
        .replace("@MARK@", npm_marker.MARK)
        .replace("@END@", outcomes.END)
        .replace("@BLOB@", blob)
    )
    tree = _project("node_test", tmp_path / "f", {"test/f.test.js": forge})
    assert checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed
    done = checks.run_check(tree, run_id=run_id, check_no=1, image=node_image, command="npm test")
    assert "ddra-forger-saw-nonce:32" in done.output_tail  # the nonce is not secret from the tests (known limit)
    assert npm_marker.MARK in done.output_tail  # the forged lines are in the output, and they are not read
    assert done.outcomes is not None
    assert done.outcomes["test/f.test.js::fails"] == FAILED
    assert done.exit_code != 0


# What a test sees of npm's environment: npm runs the script with the check on and off alike, so a test that
# reads npm's variables passes either way (the review's case: npm_package_name was undefined when ddra ran the
# runner itself).
ENV_PROBE = """test("npm env", () => {
  const e = process.env, want = [
    [e.npm_package_name, /^ddra-reporter-fixture-/], [e.npm_lifecycle_event, /^test$/],
    [e.npm_config_user_agent, /^npm\\//], [e.INIT_CWD, /^\\/sandbox\\/repo$/], [e.npm_package_json, /package\\.json$/],
    [e.npm_execpath, /npm-cli\\.js$/], [e.PATH, /\\/sandbox\\/repo\\/node_modules\\/\\.bin/],
  ];
  if (e.NODE_OPTIONS !== "--no-deprecation") throw new Error("NODE_OPTIONS: " + e.NODE_OPTIONS);
  for (const [got, re] of want) if (typeof got !== "string" || !got.match(re)) throw new Error("npm env: " + got);
});
"""


@pytest.mark.parametrize("kind", KINDS)
def test_the_check_on_or_off_gives_the_same_exit_code_and_npm_environment(
    kind: Kind, tmp_path: Path, run_id: str, node_image: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = forgeries.IMPORTS[kind] + ENV_PROBE
    probe = probe.replace("test(", "it(") if kind == "mocha" else probe
    sets = {
        # the repo's own npm config sets node-options: the tests see exactly it, without the guard's --require
        "pass": {
            "test/a.test.js": _body(kind, {"adds": "pass"}),
            "test/env.test.js": probe,
            ".npmrc": "node-options=--no-deprecation\n",
        },
        "fail": {"test/a.test.js": _body(kind, {"adds": "pass", "breaks": "fail"})},
    }
    base = _project(kind, tmp_path / "base", sets["pass"])
    assert checks.install(base, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed
    no = 0
    seen: dict[tuple[str, bool], checks.CheckResult] = {}
    for name, files in sets.items():
        for on in (True, False):
            monkeypatch.setattr(npm_outcomes, "NPM_PER_TEST_ENABLED", on)
            no += 1
            tree = _project(kind, tmp_path / f"t{no}", files)
            tree.deps_snapshot = base.deps_snapshot
            seen[name, on] = checks.run_check(tree, run_id=run_id, check_no=no, image=node_image, command="npm test")
        assert seen[name, True].outcomes is not None, seen[name, True].output_tail
        assert seen[name, False].outcomes is None
        assert seen[name, True].exit_code == seen[name, False].exit_code, (name, seen[name, True].output_tail)
    assert seen["pass", True].exit_code == 0, seen["pass", True].output_tail
    assert seen["fail", True].exit_code != 0
    assert "\x1b[" not in seen["pass", True].output_tail  # no colour codes in what the agent and approver read


def test_a_reporter_that_fails_to_load_falls_back_to_plain_npm_test(
    tmp_path: Path, run_id: str, node_image: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """jest cannot load our reporter (left out of /ddra): no report, so the result is plain `npm test`'s."""
    files = {"test/a.test.js": _body("jest", {"adds": "pass"})}
    tree = _project("jest", tmp_path / "p", files)
    assert checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed
    every = checks.reporter_files()
    monkeypatch.setattr(checks, "reporter_files", lambda: {k: v for k, v in every.items() if k != "jest.cjs"})
    done = checks.run_check(tree, run_id=run_id, check_no=1, image=node_image, command="npm test")
    assert done.outcomes is None
    assert done.exit_code == 0, done.output_tail  # the guarded run failed; plain npm test passes
    assert "/ddra/jest.cjs" not in done.output_tail  # the output is the plain run's


READ_ONLY = """const { test } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
test("the reporters cannot be changed", () => {
  assert.throws(() => fs.writeFileSync("/ddra/guard.cjs", "// replaced"), /EROFS|EACCES|EPERM/);
  assert.throws(() => fs.writeFileSync("/ddra/new.cjs", "x"), /EROFS|EACCES|EPERM/);
  assert.throws(() => fs.unlinkSync("/ddra/summary.cjs"), /EROFS|EACCES|EPERM/);
});
"""


def test_the_ddra_mount_is_read_only(tmp_path: Path, run_id: str, node_image: str) -> None:
    tree = _project("node_test", tmp_path / "p", {"test/ro.test.js": READ_ONLY})
    assert checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed
    done = checks.run_check(tree, run_id=run_id, check_no=1, image=node_image, command="npm test")
    assert done.outcomes is not None, done.output_tail
    assert done.outcomes["test/ro.test.js::the reporters cannot be changed"] == PASSED, done.output_tail
    assert done.exit_code == 0


CHILD = """const { test } = require("node:test");
const assert = require("node:assert");
const { execFileSync } = require("node:child_process");
test("a child node sees none of our options", () => {
  const seen = execFileSync(process.execPath, ["-e", "process.stdout.write(process.env.NODE_OPTIONS || '')"]);
  assert.strictEqual(String(seen), "");
});
"""


@pytest.mark.parametrize("script", ["node --test test/a.test.js", "node --test test/"])
def test_node_test_with_a_path_gets_a_report_and_the_same_exit_code(
    script: str, tmp_path: Path, run_id: str, node_image: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Words after a path are test arguments for node, so the reporter words go in NODE_OPTIONS; the guard takes
    them out again, so a child node the tests start sees nothing of ours. node 24 reads `test/` as a module name
    and fails with or without the check: only the same exit code is asserted then."""
    files = {"test/a.test.js": _body("node_test", {"adds": "pass"}) + CHILD.split("\n", 1)[1]}
    monkeypatch.setitem(SCRIPTS, "node_test", script)
    tree = _project("node_test", tmp_path / "p", files)
    assert checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed
    seen = {}
    for no, on in enumerate((True, False), start=1):
        monkeypatch.setattr(npm_outcomes, "NPM_PER_TEST_ENABLED", on)
        seen[on] = checks.run_check(tree, run_id=run_id, check_no=no, image=node_image, command="npm test")
    got = seen[True].outcomes
    assert got is not None, seen[True].output_tail
    assert got[outcomes.RUNNER_KEY] == INTACT
    assert seen[True].exit_code == seen[False].exit_code, seen[True].output_tail
    if script.endswith(".js"):
        assert seen[True].exit_code == 0, seen[True].output_tail
        assert got["test/a.test.js::adds"] == PASSED
        assert got["test/a.test.js::a child node sees none of our options"] == PASSED


def test_after_a_check_without_a_report_the_run_skips_the_guarded_attempt(
    tmp_path: Path, run_id: str, node_image: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The suite runs twice at most once per run: later checks go straight to plain `npm test`."""
    tree = _project("jest", tmp_path / "p", {"test/a.test.js": _body("jest", {"adds": "pass"})})
    assert checks.install(tree, run_id=run_id, image=node_image, snapshot_dir=tmp_path / "deps").passed
    every = checks.reporter_files()
    monkeypatch.setattr(checks, "reporter_files", lambda: {k: v for k, v in every.items() if k != "jest.cjs"})
    calls: list[str] = []
    real = checks._guarded_check

    def counted(*args: object, **kwargs: object) -> checks.CheckResult:
        calls.append("guarded")
        return real(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(checks, "_guarded_check", counted)
    for no in (1, 2):
        done = checks.run_check(tree, run_id=run_id, check_no=no, image=node_image, command="npm test")
        assert done.outcomes is None
        assert done.exit_code == 0, done.output_tail
    assert calls == ["guarded"]
