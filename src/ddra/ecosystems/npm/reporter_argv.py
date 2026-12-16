"""The argv that runs a detected Runner with our reporter attached. Pure: no files, no processes.

Our reporters are small JS files kept next to this module (SOURCE_DIR); each loads report.cjs from its own
folder. A later step mounts them read-only at REPORTER_DIR in the sandbox (npm-outcomes-design.md, section 8,
step 5). Each writes one report in the common format that verification.npm_report reads.

Only reporter words are added, so the same tests run:
  jest       `--testLocationInResults --reporters=default --reporters=<dir>/jest.cjs` appended (the location
             gives each test's declared position, so `#n` does not follow a `randomize` run order)
  vitest     `--reporter=default --reporter=<dir>/vitest.mjs` appended
  mocha      `--reporter=<dir>/mocha.cjs` appended (mocha takes one reporter; ours also prints mocha's spec output)
  node:test  `--test-reporter=spec --test-reporter-destination=stdout --test-reporter=<dir>/node_test.mjs
             --test-reporter-destination=stdout` right after `--test`, before any file path

Appending is safe: the step-1 allowlists refuse `--` and every reporter flag, and each value is read with its flag,
so the added words are never read as a value or a test path. A reporter given on the command line replaces the one
a config file names (checked on jest 30.5.2, vitest 5.1.2 and mocha 12.0.3). A wrapper (nyc, c8) stays in front.
"""

from pathlib import Path

from ddra.ecosystems.npm.test_runner import Kind, Runner

REPORTER_DIR = "/ddra"
SOURCE_DIR = Path(__file__).resolve().parent / "reporters"
FILES: dict[Kind, str] = {
    "jest": "jest.cjs",
    "vitest": "vitest.mjs",
    "mocha": "mocha.cjs",
    "node_test": "node_test.mjs",
}


def reporter_words(kind: Kind, reporter_dir: str = REPORTER_DIR) -> tuple[str, ...]:
    """The words that attach our reporter for `kind`, loaded from `reporter_dir`."""
    path = f"{reporter_dir.rstrip('/')}/{FILES[kind]}"
    match kind:
        case "jest":
            return ("--testLocationInResults", "--reporters=default", f"--reporters={path}")
        case "vitest":
            return ("--reporter=default", f"--reporter={path}")
        case "mocha":
            return (f"--reporter={path}",)
        case "node_test":
            return ("--test-reporter=spec", "--test-reporter-destination=stdout",
                    f"--test-reporter={path}", "--test-reporter-destination=stdout")  # fmt: skip


def instrument(runner: Runner, reporter_dir: str = REPORTER_DIR) -> tuple[str, ...]:
    """The runner's argv (wrapper included) with our reporter attached."""
    words = reporter_words(runner.kind, reporter_dir)
    if runner.kind != "node_test":
        return (*runner.argv, *words)
    at = _after_node_test(runner.argv)
    return (*runner.argv[:at], *words, *runner.argv[at:])


def _after_node_test(argv: tuple[str, ...]) -> int:
    """The index right after `node --test`. Wrapper words come before it and are flags, never `node`."""
    for i in range(len(argv) - 1):
        if argv[i] == "node" and argv[i + 1] == "--test":
            return i + 2
    raise ValueError(f"not a node:test argv: {argv!r}")
