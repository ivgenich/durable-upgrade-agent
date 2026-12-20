"""The scripted model's turns and the case every burst PR carries: tests/fixtures/rename_api, as in
tests/e2e/test_pr_flow.py (fmt 2.0 renamed oldFormat() to format(); the head fails its tests, the fix is one edit)."""

from pathlib import Path

from ddra.agent.mock_provider import final_turn, tool_turn
from tests.helpers import declared_bump_lock

ROOT = Path(__file__).parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "rename_api"
OLD_FMT = "'use strict';\nfunction oldFormat(name) {\n  return `Hello, ${name}!`;\n}\nmodule.exports = { oldFormat };\n"
SCRIPT = [
    tool_turn(("search_code", {"pattern": "oldFormat"})),
    tool_turn(("edit_file", {"path": "src/greet.js", "old_string": "fmt.oldFormat(", "new_string": "fmt.format("})),
    tool_turn(("run_tests", {})),
    final_turn("fmt 2.0 renamed oldFormat() to format(); I updated the one call in src/greet.js."),
]
TITLE = "Bump fmt from 1.4.0 to 2.0.0"


def case_files() -> tuple[dict[str, str], dict[str, str]]:
    """(base files, head files) for one PR."""
    files = {p.relative_to(FIXTURE).as_posix(): p.read_text() for p in FIXTURE.rglob("*") if p.is_file()}
    head = {**files, "package-lock.json": declared_bump_lock("rename-api-fixture", "fmt", "^2.0.0")}
    old_lock = declared_bump_lock("rename-api-fixture", "fmt", "^1.4.0")
    base = {**head, "vendor/fmt.js": OLD_FMT, "package-lock.json": old_lock}
    return base, head
