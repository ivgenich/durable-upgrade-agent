"""admin/dbos_export.py: the DBOS workflows prune writes to the export file before DBOS deletes them."""

import json
import math
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast

from dbos import DBOSClient

from ddra.admin import dbos_export
from ddra.workflows.notice_ids import notice_id


@dataclass
class _Point:
    x: int


class _Unprintable:
    def __repr__(self) -> str:
        raise RuntimeError("no")


class _FakeClient:
    """parent -> children, and per workflow its status fields and steps."""

    def __init__(self, tree: dict[str, list[str]], steps: dict[str, list[dict[str, Any]]]) -> None:
        self.tree, self.steps = tree, steps
        self.loaded: list[tuple[bool, bool]] = []

    def _status(self, wid: str, parent: str | None) -> SimpleNamespace:
        name = "pr_run" if wid.startswith("run-") else "repair_round"
        return SimpleNamespace(
            workflow_id=wid, name=name, status="SUCCESS", parent_workflow_id=parent, input={"args": [wid]}
        )

    def list_workflows(self, **kw: Any) -> list[SimpleNamespace]:
        self.loaded.append((kw["load_input"], kw["load_output"]))
        if "workflow_ids" in kw:
            return [self._status(w, None) for w in kw["workflow_ids"] if w in self.tree]
        return [self._status(c, p) for p in kw["parent_workflow_id"] for c in self.tree.get(p, [])]

    def list_workflow_steps(self, wid: str, *, load_output: bool) -> list[dict[str, Any]]:
        assert load_output
        return self.steps.get(wid, [])


def _client(tree: dict[str, list[str]], steps: dict[str, list[dict[str, Any]]] | None = None) -> Any:
    return _FakeClient(tree, steps or {})


def test_a_tree_is_written_parents_before_children_with_its_steps_and_run() -> None:
    client = _client(
        {"run-1": ["round-1"], "round-1": ["round-1b"], "round-1b": []},
        {"run-1": [{"function_id": 1, "function_name": "call_model", "output": {"text": "turn"}, "error": None}]},
    )
    rows = [json.loads(r) for _, r in dbos_export.records(cast(DBOSClient, client), "run-1")]
    assert [r["workflow_id"] for r in rows] == ["run-1", "round-1", "round-1b"]
    assert {r["run_id"] for r in rows} == {"run-1"}
    assert rows[0]["input"] == {"args": ["run-1"]}
    assert rows[0]["steps"] == [
        {"function_id": 1, "function_name": "call_model", "output": {"text": "turn"}, "error": None}
    ]
    assert rows[1]["steps"] == []
    assert set(client.loaded) == {(True, True)}  # input and output are read


def test_a_notice_workflow_names_its_run() -> None:
    nid = notice_id("run-2", 1)
    rows = [json.loads(r) for _, r in dbos_export.records(cast(DBOSClient, _client({nid: []})), nid)]
    assert rows[0]["run_id"] == "run-2"


def test_values_json_cannot_hold_are_written_as_text() -> None:
    cycle: list[object] = []
    cycle.append(cycle)
    step = {
        "function_id": 1,
        "output": {"blob": b"\x00\xff", "tags": {"a"}, "point": _Point(3), "odd": _Unprintable()},
        "error": ValueError("bad step"),
        "nan": math.nan,
        "cycle": cycle,
        "pickled": "gASVAAAA-not-deserialised",
    }
    row = json.loads(dbos_export.records(cast(DBOSClient, _client({"w": []}, {"w": [step]})), "w")[0][1])
    out = row["steps"][0]
    assert out["output"]["blob"] == {"base64": "AP8="}
    assert out["output"]["tags"] == ["a"]
    assert out["output"]["point"] == {"x": 3}
    assert out["output"]["odd"] == "<_Unprintable: unprintable>"
    assert out["error"] == {"exception": "ValueError", "message": "bad step"}
    assert out["nan"] == "nan"
    assert out["cycle"] == "[[...]]"
    assert out["pickled"] == "gASVAAAA-not-deserialised"  # what DBOS hands back, stored as is


def test_export_writes_one_tree_per_call_and_returns_the_ids_written() -> None:
    client = _client({"a": ["a1"], "a1": [], "b": []})
    calls: list[tuple[str, int]] = []
    ids = dbos_export.export(cast(DBOSClient, client), ["a", "b", "gone"], lambda t, rows: calls.append((t, len(rows))))
    assert calls == [("dbos_workflows", 2), ("dbos_workflows", 1)]
    assert ids == ["a", "a1", "b"]


class _RaisesOnAnyAttribute:
    def __getattr__(self, name: str) -> object:
        raise RuntimeError("no attributes here")

    def __repr__(self) -> str:
        return "<odd>"


def test_an_object_whose_attributes_raise_is_written_as_its_repr() -> None:
    step = {"output": _RaisesOnAnyAttribute()}
    row = json.loads(dbos_export.records(cast(DBOSClient, _client({"w": []}, {"w": [step]})), "w")[0][1])
    assert row["steps"][0]["output"] == "<odd>"


def test_a_record_is_one_line() -> None:
    step = {"output": "line\nbreak" + chr(0x2028)}
    row = dbos_export.records(cast(DBOSClient, _client({"w": []}, {"w": [step]})), "w")[0][1]
    assert "\n" not in row
    assert chr(0x2028) not in row
