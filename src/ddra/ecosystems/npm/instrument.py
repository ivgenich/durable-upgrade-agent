"""What the check runs for a detected npm Runner under our guard: the argv and the env to add. Pure: no files, no
processes. (Design note step 4 named it verification/npm_instrument.py; it needs reporter_argv and Runner from
this layer, and verification may not import ecosystems.)

    argv  reporter_argv.instrument(runner): the runner with our reporter attached
    env   the Runner's own assignments (step 1's ENV_NAMES only), then
          NODE_OPTIONS=--require=<dir>/guard.cjs   the guard loads before any repo code (reporters/guard.cjs)
          DDRA_NPM_GUARD=<kind>                    which runner's main process the guard acts in
          DDRA_NPM_REPORT=<report path>            the file the guard creates (O_EXCL) and writes
          DDRA_NPM_KEY_FD=3                        the descriptor the run's key is read from (hex, then closed)

The key never goes through the environment (a test could read it from /proc/<pid>/environ): the caller opens a
pipe or file holding it on descriptor KEY_FD. After the tests, the summariser (summary_argv, run with `env -i` and
cwd `/`, the nonce and key on its stdin from summary_input, never in argv) checks the report's HMAC with the same
key and prints the marker verification.npm_marker reads.

NODE_OPTIONS cannot come from the repo: step 1 takes only ENV_NAMES from `scripts.test`, and NODE_OPTIONS is not
one of them (test_runner.py); instrument() checks that again. A runner behind nyc or c8 gets None (no per-test
check): the wrapper starts the runner as a child, and its config can be JS run with the key still open
(guard.cjs). The sandbox wiring (the /ddra mount, the key, stdout only) is sandbox/npm_check_script.py.
"""

from dataclasses import dataclass

from ddra.ecosystems.npm import reporter_argv
from ddra.ecosystems.npm.test_runner import Runner
from ddra.verification.runner_guard import REPORT_DIR

REPORT_PATH = f"{REPORT_DIR}/npm.json"
KEY_FD = 3
KEY_FILE = "/tmp/ddra-key"  # noqa: S108 - the check container's own tmpfs; through_npm only
GUARD_FILE = "guard.cjs"
SUMMARY_FILE = "summary.cjs"
GUARD_ENV = ("NODE_OPTIONS", "DDRA_NPM_GUARD", "DDRA_NPM_REPORT", "DDRA_NPM_KEY_FD", "DDRA_NPM_KEY_FILE")
_SAFE_PATH = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/._-")


@dataclass(frozen=True, slots=True)
class Instrumented:
    """The argv to run and the env pairs to add (on top of the check's own env)."""

    argv: tuple[str, ...]
    env: tuple[tuple[str, str], ...]


def supported(runner: Runner) -> bool:
    """Whether the guard can check this runner: not behind a coverage wrapper."""
    return not runner.wrapped


def instrument(
    runner: Runner, reporter_dir: str = reporter_argv.REPORTER_DIR, report_path: str = REPORT_PATH
) -> Instrumented | None:
    """The guarded run for `runner`, or None when it is not supported (a coverage wrapper)."""
    if not supported(runner):
        return None
    if any(name in GUARD_ENV for name, _ in runner.env):
        raise ValueError(f"the runner's env sets a name the guard owns: {runner.env!r}")
    guard = _path(reporter_dir, GUARD_FILE)
    env = (
        *runner.env,
        ("NODE_OPTIONS", f"--require={guard}"),
        ("DDRA_NPM_GUARD", runner.kind),
        ("DDRA_NPM_REPORT", _checked(report_path)),
        ("DDRA_NPM_KEY_FD", str(KEY_FD)),
    )
    return Instrumented(reporter_argv.instrument(runner, reporter_dir), env)


def through_npm(
    runner: Runner, reporter_dir: str = reporter_argv.REPORTER_DIR, report_path: str = REPORT_PATH
) -> Instrumented | None:
    """The guarded run as the sandbox starts it: `npm test -- <our reporter words>`, so npm runs the repo's own
    script with its own environment (npm_package_*, npm_lifecycle_event, INIT_CWD, node_modules/.bin on PATH) as
    without the check. For jest, vitest and mocha npm adds the words after `--` to the end of `scripts.test`; step
    1's allowlists refuse `--` and every reporter flag there, so they are read as flags of the runner. node reads
    words after a test file path as arguments of the tests, so for node:test the reporter words go in
    NODE_OPTIONS instead (node allows --test-reporter and --test-reporter-destination there), and the guard takes
    them out again for every later process (guard.cjs, OWN_NODE_TEST_WORDS). The guard reaches the runner
    through npm's `node-options` setting (npm_config_node_options), which npm puts in NODE_OPTIONS for the script
    only: npm itself runs without the guard, so the guard's variables reach the runner. npm does not pass
    descriptor 3 on to the script, so the key is in KEY_FILE (written mode 600 just before npm starts; the guard
    opens and removes it before any repo code).
    None for a coverage wrapper (unsupported, as instrument)."""
    if not supported(runner):
        return None
    guard = _path(reporter_dir, GUARD_FILE)
    words = reporter_argv.reporter_words(runner.kind, reporter_dir)
    in_options = runner.kind == "node_test"
    options = " ".join((f"--require={guard}", *(words if in_options else ())))
    env = (
        ("npm_config_node_options", options),
        ("DDRA_NPM_GUARD", runner.kind),
        ("DDRA_NPM_REPORT", _checked(report_path)),
        ("DDRA_NPM_KEY_FILE", KEY_FILE),
    )
    return Instrumented(("npm", "test") if in_options else ("npm", "test", "--", *words), env)


def summary_argv(reporter_dir: str = reporter_argv.REPORTER_DIR, report_path: str = REPORT_PATH) -> tuple[str, ...]:
    """`node <dir>/summary.cjs REPORT`; the caller runs it with `env -i`, cwd `/`, and summary_input on stdin."""
    return ("node", _path(reporter_dir, SUMMARY_FILE), _checked(report_path))


def summary_input(nonce: str, key: str) -> bytes:
    """The summariser's stdin: the nonce and the key, one per line."""
    if "\n" in nonce or "\n" in key:
        raise ValueError("the nonce and the key are one line each")
    return f"{nonce}\n{key}\n".encode()


def _path(reporter_dir: str, name: str) -> str:
    return _checked(f"{reporter_dir.rstrip('/')}/{name}")


def _checked(path: str) -> str:
    """An absolute path NODE_OPTIONS and a shell take as one word, or ValueError."""
    if not path.startswith("/") or not set(path) <= _SAFE_PATH:
        raise ValueError(f"not a plain absolute path: {path!r}")
    return path
