"""Scripted models for the click 7.1.2 -> 8.x lanes ($0, no Anthropic key). Each is a fixed list of turns.

- fix: the fix scripts/live_bc uses (click 8.1 removed get_terminal_size; shutil has it).
- fix_with_print: the same fix plus a debug print( that the py-pytest lane's CI lint rejects (scenario 9). The
  sandbox runs only the tests, so the patch passes there and fails in CI.
- fix_and_test_edit: the same fix plus a comment line in tests/test_width.py, a test path (scenario 11b).
"""

from ddra.agent.mock_provider import final_turn, tool_turn
from ddra.agent.provider import Turn
from scripts.live_bc.script import TURNS as FIX
from scripts.live_bc.script import WIDTH

TEST_FILE = "tests/test_width.py"
_FIXED_CALL = "shutil.get_terminal_size()"

_PRINT: list[Turn] = [
    tool_turn(("search_code", {"pattern": "get_terminal_size"})),
    tool_turn(("edit_file", {"path": WIDTH, "old_string": "import click\n", "new_string": "import shutil\n"})),
    tool_turn(
        (
            "edit_file",
            {
                "path": WIDTH,
                "old_string": "    columns, _rows = click.get_terminal_size()\n",
                "new_string": f"    columns, _rows = {_FIXED_CALL}\n    print(f'width: {{columns}}')\n",
            },
        )
    ),
    tool_turn(("run_tests", {})),
    final_turn("click 8.1 removed get_terminal_size(); ext/width.py now uses shutil.get_terminal_size()."),
]

_TEST_EDIT: list[Turn] = [
    *FIX[:-1],
    tool_turn(
        (
            "edit_file",
            {
                "path": TEST_FILE,
                "old_string": "from ext.width import table_width\n",
                "new_string": "# Checked against click 8.\nfrom ext.width import table_width\n",
            },
        )
    ),
    tool_turn(("run_tests", {})),
    FIX[-1],
]

SCRIPTS: dict[str, list[Turn]] = {"fix": FIX, "fix_with_print": _PRINT, "fix_and_test_edit": _TEST_EDIT}
