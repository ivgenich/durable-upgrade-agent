"""Tool definitions sent to the model. Strict schemas; inputs are still validated again before running."""

from typing import Any


def _schema(props: dict[str, Any], required: list[str]) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


_STR = {"type": "string"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_files",
        "strict": True,
        "description": "List repository files under a directory (node_modules and .git excluded).",
        "input_schema": _schema({"directory": _STR}, ["directory"]),
    },
    {
        "name": "read_file",
        "strict": True,
        "description": "Read a file, relative to the repository root. node_modules/<pkg>/... is readable.",
        "input_schema": _schema({"path": _STR}, ["path"]),
    },
    {
        "name": "search_code",
        "strict": True,
        "description": (
            "Regex search (RE2 syntax) over repository source files (not node_modules). Up to 50 matches. "
            "Patterns over 200 characters, backreferences and lookaround are refused."
        ),
        "input_schema": _schema({"pattern": _STR}, ["pattern"]),
    },
    {
        "name": "edit_file",
        "strict": True,
        "description": (
            "Replace old_string with new_string in a file; old_string must occur exactly once. "
            "Only JS/TS source and test files (.js .cjs .mjs .ts .cts .mts .jsx .tsx) can be edited; config files "
            "(package.json, lockfiles, JSON/YAML, tsconfig, jest/vitest/webpack/eslint configs, .*rc files, CI, git, "
            "hidden files and directories) cannot, nor can test harness files the policy recognises by name or "
            "place (setup/teardown/preset files, __mocks__/, cypress/support/, scripts/, setup or bootstrap code "
            "in a test folder). A refused edit says why."
        ),
        "input_schema": _schema(
            {"path": _STR, "old_string": _STR, "new_string": _STR}, ["path", "old_string", "new_string"]
        ),
    },
    {
        "name": "run_tests",
        "strict": True,
        "description": "Run the project's test command on the current files, offline. Returns exit code and output.",
        "input_schema": _schema({}, []),
    },
    {
        "name": "declare_removed_test",
        "strict": True,
        "description": (
            "Say that you removed a test on purpose, for example because the new version dropped the feature it "
            "tested. test_id: the test as `path/to/file.test.js::describe title \u203a test title`. reason: one "
            "short sentence (at most 300 characters). A person reads every declared removal and its reason before "
            "anything is pushed; a declaration never makes a change pass on its own. At most 20 per round. Do not "
            "use it to hide a test you could not fix."
        ),
        "input_schema": _schema({"test_id": _STR, "reason": _STR}, ["test_id", "reason"]),
    },
]

TOOL_NAMES = frozenset(t["name"] for t in TOOLS)
