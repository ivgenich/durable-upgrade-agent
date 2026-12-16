"""The detected npm Runner as a recorded step value (plain JSON), and back.

preflight_step records it once per run, from the base tree, next to `test_cmd`. A replay reads the recorded value
and never detects again, so a later change to the detection rules cannot change a run in flight. An output
recorded before this key existed has none: that reads as None (no runner), the same as a script runner.
"""

from typing import Any, get_args

from ddra.ecosystems.npm.test_runner import Kind, Runner

KINDS: frozenset[str] = frozenset(get_args(Kind.__value__))


def to_record(runner: Runner | None) -> dict[str, Any] | None:
    """The JSON a step records for `runner`."""
    if runner is None:
        return None
    return {"kind": runner.kind, "argv": list(runner.argv), "env": [list(pair) for pair in runner.env]}


def from_record(data: object) -> Runner | None:
    """The Runner a step recorded, or None when there is none or it is not well formed."""
    if not isinstance(data, dict) or data.get("kind") not in KINDS:
        return None
    argv, env = data.get("argv"), data.get("env")
    if not isinstance(argv, list) or not argv or not all(isinstance(w, str) for w in argv):
        return None
    if not isinstance(env, list) or not all(_pair(p) for p in env):
        return None
    return Runner(data["kind"], tuple(argv), tuple((p[0], p[1]) for p in env))


def _pair(item: object) -> bool:
    return isinstance(item, list) and len(item) == 2 and all(isinstance(x, str) for x in item)
