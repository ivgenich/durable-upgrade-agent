"""sandbox.npm_check_script: the check script's parts, and the split of our two lines from the tests' stdout. The
shell parts run in the host's `sh`; the summariser part needs node 20 or later on PATH (skipped without it). No
Docker (tests/sandbox/test_npm_outcomes.py runs the whole script on the real runners)."""

import base64
import hashlib
import hmac
import json
import secrets
import shutil
import subprocess
import zlib
from pathlib import Path

import pytest

from ddra.ecosystems.npm import instrument, reporter_argv
from ddra.ecosystems.npm.instrument import Instrumented
from ddra.ecosystems.npm.test_runner import Runner
from ddra.sandbox import checks
from ddra.sandbox import npm_check_script as ncs
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.verification import npm_marker, npm_outcomes, outcomes, runner_guard
from tests.unit.npm import reporter_runs

NONCE = "a1" * 16
JEST = Runner("jest", ("jest", "--ci"), (("NODE_ENV", "test"),))
BODY = {
    "format": "ddra-npm-report",
    "version": 1,
    "runner": "jest",
    "tests": [{"kind": "test", "project": "", "file": "test/a.test.js", "titles": ["t"], "state": "passed"}],
    "guard": {"verdict": "intact", "changed": [], "results_from_workers": False},
}


def _sh(script: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["sh", "-c", script], capture_output=True, text=True, timeout=60, check=False)


def _marker(body: dict[str, object], nonce: str = NONCE) -> str:
    blob = base64.b64encode(zlib.compress(json.dumps(body).encode())).decode()
    return f"{npm_marker.MARK}{nonce}:{blob}"


def test_the_guarded_script_runs_its_steps_in_order() -> None:
    made = instrument.through_npm(JEST)
    assert made is not None
    text = ncs.guarded_check_script(made, 6000)
    steps = [
        f'N="${runner_guard.NONCE_ENV}"; unset {runner_guard.NONCE_ENV}',  # the nonce leaves the environment first
        "tar -xf - -C /sandbox",
        ncs.MAKE_KEY,
        "( umask 077 && printf '%s\\n' \"$K\" > /tmp/ddra-key )",
        ncs.OWN_NODE_OPTIONS,  # the repo's own node-options, kept after the guard's
        'npm_config_node_options="--require=/ddra/guard.cjs${O:+ $O}"',  # npm puts it in NODE_OPTIONS for the script
        "DDRA_NPM_GUARD=jest",
        "DDRA_NPM_KEY_FILE=/tmp/ddra-key",
        # through npm, so the script and npm's environment are the repo's own; our words go after `--`
        "npm test -- --testLocationInResults --reporters=default --reporters=/ddra/jest.cjs </dev/null",
        outcomes.KILL_LEFTOVERS,  # before the summary: no leftover writes after our END
        "rm -f /tmp/ddra-key",
        "tail -c 6000 /tmp/ddra-out",
        "env -i /usr/local/bin/node /ddra/summary.cjs /tmp/ddra-report/npm.json",
        f'echo {outcomes.END}"$N"',
        "exit $rc",
    ]
    at = [text.index(step) for step in steps]
    assert at == sorted(at), text
    assert "( cd / && env -i" in text  # the summariser starts from /, with no repo file near it
    assert "DDRA_NPM_KEY=" not in text  # the key is never in an environment
    assert "export K" not in text
    assert "NODE_ENV=test" not in text  # npm runs the script, with its own assignments


def test_the_unguarded_script_is_the_old_one() -> None:
    text = ncs.check_script("npm test", 6000)
    assert "(npm test) > /tmp/ddra-out 2>&1" in text
    assert "NODE_OPTIONS" not in text
    assert outcomes.END not in text
    assert runner_guard.NONCE_ENV not in text
    assert checks._script("npm ci", 10) == ncs.script("npm ci", 10)  # the install's script is unchanged


def test_the_key_is_64_hex_digits_and_fresh_each_time() -> None:
    keys = {_sh(f'{ncs.MAKE_KEY}; printf %s "$K"').stdout for _ in range(3)}
    assert len(keys) == 3
    assert all(len(k) == 64 and set(k) <= set("0123456789abcdef") for k in keys)


def test_the_key_reaches_the_runner_in_a_private_file_and_not_in_its_environment(tmp_path: Path) -> None:
    key_file = tmp_path / "key"
    probe = 'ls -l "$DDRA_NPM_KEY_FILE" | cut -c1-10; k=$(cat "$DDRA_NPM_KEY_FILE"); echo "len=${#k}"; '
    probe += 'env | grep -c "$k" || true'
    made = Instrumented(("sh", "-c", probe), (("DDRA_NPM_KEY_FILE", str(key_file)),))
    key = secrets.token_hex(32)
    done = _sh(f"K={key}; {ncs.run_tests(made, str(key_file))}")
    assert done.stdout.split() == ["-rw-------", "len=64", "0"], done
    assert key not in done.stdout


def _signed(key: str, body: dict[str, object]) -> bytes:
    data = json.dumps(body).encode()
    mac = hmac.new(bytes.fromhex(key), data, hashlib.sha256).hexdigest()
    return f"ddra-npm-guarded-1 {mac}\n".encode() + data + b"\n"


@pytest.mark.parametrize(("signed_with", "want"), [("same", True), ("other", False), ("none", False)])
def test_the_summary_prints_the_report_last_with_the_nonce(tmp_path: Path, signed_with: str, want: bool) -> None:
    if reporter_runs.node_major() is None or (reporter_runs.node_major() or 0) < reporter_runs.MIN_NODE:
        pytest.skip(f"node {reporter_runs.MIN_NODE} or later is not on PATH")
    node = shutil.which("node")
    assert node is not None
    key = secrets.token_hex(32)
    report = tmp_path / "npm.json"
    if signed_with != "none":
        report.write_bytes(_signed(key if signed_with == "same" else secrets.token_hex(32), BODY))
    part = ncs.summary(str(reporter_argv.SOURCE_DIR), str(report), node)
    done = _sh(f"N={NONCE}; K={key}; echo 'test output'; {part}")
    assert done.stdout.endswith(f"{outcomes.END}{NONCE}\n")
    rest, found = ncs.split(done.stdout, "", NONCE)
    assert rest == "test output"
    if want:
        assert found == npm_marker.NpmReport({"test/a.test.js::t": "passed", outcomes.RUNNER_KEY: "intact"}, False)
    else:
        assert found is None


def test_split_reads_only_our_last_two_lines() -> None:
    ours = _marker(BODY)
    forged = _marker({**BODY, "tests": []})
    stdout = f"{forged}\n{outcomes.END}{NONCE}\nreal output\n\n{ours}\n{outcomes.END}{NONCE}\n"
    rest, found = ncs.split(stdout, "a warning\n", NONCE)
    assert found is not None
    assert "test/a.test.js::t" in found.outcomes
    assert rest.endswith("real output\na warning\n")


@pytest.mark.parametrize(
    ("stdout", "stderr"),
    [
        ("output only\n", ""),  # no lines of ours: the script did not get that far
        (f"{_marker(BODY)}\n{outcomes.END}{NONCE}\nlater output\n", ""),  # our END is not last
        (f"{_marker(BODY, 'other')}\n{outcomes.END}{NONCE}\n", ""),  # another nonce on the marker
        ("output\n", f"{_marker(BODY)}\n{outcomes.END}{NONCE}\n"),  # stderr is never parsed
        (f"{npm_marker.MARK}{NONCE}:none\n{outcomes.END}{NONCE}\n", ""),  # the summariser found no report
    ],
)
def test_split_finds_no_report(stdout: str, stderr: str) -> None:
    _, found = ncs.split(stdout, stderr, NONCE)
    assert found is None


def _tree(tmp_path: Path, script: str) -> CanonicalTree:
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"test": script}}))
    return CanonicalTree.from_dir(tmp_path)


@pytest.mark.parametrize(
    ("script", "command", "guarded"),
    [
        ("jest", "npm test", True),
        ("node --test", "npm test", True),
        ("jest", "npm run test:ci", False),  # not the command the runner was detected for
        ("nyc mocha", "npm test", False),  # a coverage wrapper: the guard cannot check its child
        ("eslint . && jest", "npm test", False),  # a chain: a script runner
        ("ava", "npm test", False),  # a runner we do not know
    ],
)
def test_which_checks_are_guarded(tmp_path: Path, script: str, command: str, guarded: bool) -> None:
    assert (checks.guarded(_tree(tmp_path, script), command) is not None) is guarded


def test_the_switch_off_guards_nothing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(npm_outcomes, "NPM_PER_TEST_ENABLED", False)
    assert checks.guarded(_tree(tmp_path, "jest"), "npm test") is None


def test_the_mounted_files_are_every_reporter_and_its_helpers() -> None:
    files = checks.reporter_files()
    needed = {*reporter_argv.FILES.values(), instrument.GUARD_FILE, instrument.SUMMARY_FILE}
    assert needed <= set(files)
    assert {"report.cjs", "callers.cjs", "run_anchor.cjs"} <= set(files)  # what the others load
    assert all("/" not in name for name in files)


@pytest.mark.parametrize(
    ("own", "want"),
    [("", "--require=/ddra/guard.cjs"), ("--no-deprecation", "--require=/ddra/guard.cjs --no-deprecation")],
)
def test_the_repos_own_node_options_are_kept(own: str, want: str) -> None:
    made = Instrumented(
        ("sh", "-c", 'printf "%s" "$npm_config_node_options"'),
        (("npm_config_node_options", "--require=/ddra/guard.cjs"),),
    )
    text = ncs.run_tests(made, "/dev/null").replace(ncs.OWN_NODE_OPTIONS, f"O='{own}'")
    assert _sh(f"K=00; {text}").stdout == want


def test_node_test_gets_its_reporter_words_in_node_options_not_after_its_paths() -> None:
    """node reads words after a test file path as test arguments, so nothing follows `npm test` for node:test."""
    made = instrument.through_npm(Runner("node_test", ("node", "--test", "test/a.test.js"), ()))
    assert made is not None
    assert made.argv == ("npm", "test")
    options = dict(made.env)["npm_config_node_options"]
    words = reporter_argv.reporter_words("node_test")
    assert options == " ".join(("--require=/ddra/guard.cjs", *words))
    # the guard drops the same words, in the same order, from NODE_OPTIONS for every later process
    guard = (reporter_argv.SOURCE_DIR / "guard.cjs").read_text()
    listed = [w.replace("/ddra/", "${__dirname}/") for w in words]
    quoted = [f"`{w}`" if "${" in w else f'"{w}"' for w in listed]
    at = guard.index("const OWN_NODE_TEST_WORDS")
    positions = [guard.index(q, at) for q in quoted[:2]] + [guard.index(quoted[2], at)]
    assert positions == sorted(positions)
    assert guard[at:].split(".join", 1)[0].count("--test-reporter") == len(words)
