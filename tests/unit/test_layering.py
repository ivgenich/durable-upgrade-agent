"""F12: storage is the bottom layer; no storage module imports no workflow or publish code."""

import ast
from pathlib import Path

STORAGE = Path(__file__).parents[2] / "src" / "ddra" / "storage"


def test_storage_modules_do_not_import_upward() -> None:
    for path in STORAGE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(("ddra.workflows", "ddra.publish", "ddra.app")), (
                    path.name,
                    node.module,
                )
