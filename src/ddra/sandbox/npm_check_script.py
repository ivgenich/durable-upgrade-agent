"""The shell script an npm check container runs, and the reading of its stdout. Pure: no Docker, no files.

Without the npm per-test check (verification.npm_outcomes says when) the script is the one the npm check always
ran: unpack the tree, copy node_modules in, run `npm test` with stdout and stderr together, print the tail, exit
with its code (check_script).

With it (guarded_check_script), the script mirrors the Python check (sandbox.python_sandbox._check_script):
1. take the run's nonce out of the environment (N) and unset it, so the tests do not inherit it;
2. make the run's key in the container (K, 32 random bytes as hex from /dev/urandom). It is never in the
   environment or a command line: printf is a shell builtin, and the key reaches the guard on descriptor 3
   through a pipe (ecosystems.npm.instrument.KEY_FD);
3. run the runner itself, not `npm test`, with our reporter's words, NODE_OPTIONS loading the guard, and
   node_modules/.bin on PATH as npm would put it; stdout and stderr go to /tmp/ddra-out as before;
4. kill every process the tests left (outcomes.KILL_LEFTOVERS), so none can write after this point;
5. print the output tail, then the summariser's one marker line (`env -i node /ddra/summary.cjs`, cwd `/`, the
   nonce and key on its stdin) and our END line with the nonce.
Only stdout is parsed, and only its last two lines (verification.npm_marker.split_output). The JS files come from a
read-only mount at /ddra (reporter_argv.REPORTER_DIR; sandbox.checks fills it).

What this does not stop: the tests run as the same user as this script. They can read the nonce from
/proc/1/environ and the key from the memory of the processes that hold it. docs/THREAT_MODEL.md lists these; the
npm check is evidence only.
"""

import shlex

from ddra.ecosystems.npm import instrument
from ddra.ecosystems.npm.instrument import Instrumented
from ddra.ecosystems.npm.reporter_argv import REPORTER_DIR
from ddra.sandbox.check_result import SETUP_FAILED
from ddra.sandbox.docker_runner import REPO_DIR, VOLUME_MOUNT
from ddra.verification import npm_marker, outcomes, runner_guard

DEPS_MOUNT = "/deps"
NODE = "/usr/local/bin/node"  # the node of the official node images (core.images.NODE_IMAGE)
KEY_BYTES = 32
NONCE_VAR, KEY_VAR = "N", "K"
MAKE_KEY = f"{KEY_VAR}=$(od -An -N{KEY_BYTES} -tx1 /dev/urandom | tr -d ' \\n')"
_RESERVED = f"[ $rc -eq 125 ] || [ $rc -eq {SETUP_FAILED} ] && rc=1"

# Every node_modules folder of the install, each to the same place in the work area: the root one, and the ones a
# workspace install puts in package folders (yarn and npm put a version there when the root holds another one).
# `find` does not follow links, does not descend into a node_modules it found, and fails if a copy fails.
COPY_MODULES = (
    f"cd {DEPS_MOUNT}/repo && find . -name node_modules -type d -prune -exec sh -c"
    f' \'for d; do mkdir -p "$0/${{d%/*}}" && cp -a "$d" "$0/$d" || exit 1; done\' {REPO_DIR} {{}} +'
)
_SETUP = f"tar -xf - -C {VOLUME_MOUNT} && mkdir -p {REPO_DIR} && ( {COPY_MODULES} ) && cd {REPO_DIR}"
_FAILED = f"echo 'ddra: could not prepare the work area' >&2; exit {SETUP_FAILED}"


def script(command: str, limit: int) -> str:
    """Run the command, keep only the tail of its output in /tmp (the tmpfs), keep its exit code. Exit codes our
    side reads as infrastructure failures (Docker's 125, SETUP_FAILED) are reported as 1 when the command uses them."""
    return f"({command}) > /tmp/ddra-out 2>&1; rc=$?; {_RESERVED}; tail -c {limit} /tmp/ddra-out; exit $rc"


def check_script(command: str, limit: int) -> str:
    """Unpack the tree from stdin into the tmpfs work area, copy node_modules in, then run the command."""
    return f"{{ {_SETUP}; }} || {{ {_FAILED}; }}; {script(command, limit)}"


def run_tests(made: Instrumented) -> str:
    """The guarded runner, the key on descriptor KEY_FD and stdin from /dev/null. Its exit code is the tests'."""
    env = " ".join(shlex.quote(f"{name}={value}") for name, value in made.env)
    path = 'export PATH="$PWD/node_modules/.bin:$PATH"'
    fd = instrument.KEY_FD
    return f"printf '%s\\n' \"${KEY_VAR}\" | ( {path}; env {env} {shlex.join(made.argv)} {fd}<&0 </dev/null )"


def summary(reporter_dir: str = REPORTER_DIR, report: str = instrument.REPORT_PATH, node: str = NODE) -> str:
    """The summariser's marker line, then our END line, both with the nonce. The summariser runs with an empty
    environment from `/`, so no repo file or setting is near it."""
    argv = shlex.join((node, *instrument.summary_argv(reporter_dir, report)[1:]))
    feed = f'printf \'%s\\n%s\\n\' "${NONCE_VAR}" "${KEY_VAR}"'
    marker = f"{feed} | ( cd / && env -i {argv} ) 2>/dev/null | head -c {outcomes.MAX_MARK_BYTES}"
    return f'echo; {marker}; echo; echo {outcomes.END}"${NONCE_VAR}"'


def guarded_check_script(made: Instrumented, limit: int) -> str:
    """check_script for a guarded run: the nonce, the key, the runner, kill the leftovers, then our summary."""
    nonce = f'{NONCE_VAR}="${runner_guard.NONCE_ENV}"; unset {runner_guard.NONCE_ENV}'
    tests = (
        f"({run_tests(made)}) > /tmp/ddra-out 2>&1; rc=$?; {outcomes.KILL_LEFTOVERS}; {_RESERVED}; "
        f"tail -c {limit} /tmp/ddra-out"
    )
    return f"{nonce}; {{ {_SETUP}; }} || {{ {_FAILED}; }}; {MAKE_KEY}; {tests}; {summary()}; exit $rc"


def split(stdout: str, stderr: str, nonce: str) -> tuple[str, npm_marker.NpmReport | None]:
    """(the output the approver and the agent see, the report): stdout without our two lines, then stderr. A
    marker the tests printed themselves is never read (npm_marker.split_output)."""
    rest, report = npm_marker.split_output(stdout, nonce)
    return (f"{rest}\n{stderr}" if stderr else rest), report
