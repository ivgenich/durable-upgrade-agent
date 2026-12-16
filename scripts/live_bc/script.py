"""The scripted model's turns for the target PR (click 7.1.2 -> 8.x on ivgenich/ddra-scratch-python).

click 8.1 removed `click.get_terminal_size()`; the fix is the standard library's `shutil.get_terminal_size()`.
Checked on Python 3.14 with click 7.1.2 and 8.3.1 (scratch_base/ext/width.py fails on 8.x, passes after the fix).
"""

from ddra.agent.mock_provider import final_turn, tool_turn
from ddra.agent.provider import Turn

WIDTH = "ext/width.py"

TURNS: list[Turn] = [
    tool_turn(("search_code", {"pattern": "get_terminal_size"})),
    tool_turn(("edit_file", {"path": WIDTH, "old_string": "import click\n", "new_string": "import shutil\n"})),
    tool_turn(
        (
            "edit_file",
            {
                "path": WIDTH,
                "old_string": "click.get_terminal_size()",
                "new_string": "shutil.get_terminal_size()",
            },
        )
    ),
    tool_turn(("run_tests", {})),
    final_turn("click 8.1 removed get_terminal_size(); ext/width.py now uses shutil.get_terminal_size()."),
]
