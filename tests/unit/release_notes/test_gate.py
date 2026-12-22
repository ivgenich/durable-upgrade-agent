"""The gate's states and the probe output parse, with a fake `observe` (no Docker)."""

from typing import Any

from ddra.release_notes import probe_cmd
from ddra.release_notes.classify import Observation
from ddra.release_notes.gate import FINDING, assess
from ddra.release_notes.probe_js import MARKER

NOTES = b"## 3.0.0\n- `slugify('A B')` stays the same.\n- `slugify('x', { lower: false }) // => 'x'`\n"


def _observer(old: dict[int, Observation], new: dict[int, Observation]) -> Any:
    seen: list[dict[str, Any]] = []

    def observe(which: str, spec: dict[str, Any]) -> dict[int, Observation]:
        seen.append(spec)
        return old if which == "old" else new

    return observe, seen


def _run(notes: bytes | None, old: dict[int, Observation], new: dict[int, Observation], **kw: Any) -> Any:
    observe, _ = _observer(old, new)
    args: dict[str, Any] = {"package": "slugkit", "old": "2.4.0", "new": "3.0.0", "used": {"slugify"}}
    args |= {"ecosystem": "npm"} | kw
    return assess(notes, observe=observe, **args)


def _v(json: str) -> dict[str, str]:
    return {"kind": "value", "json": json}


def test_passed_and_failed() -> None:
    ok = _run(NOTES, {0: _v('"a-b"')}, {0: _v('"a-b"'), 1: _v('"x"')})
    assert (ok.state, ok.finding) == ("PASSED", None)
    bad = _run(NOTES, {0: _v('"a-b"')}, {0: _v('"a_b"'), 1: _v('"x"')})
    assert (bad.state, bad.finding) == ("FAILED", FINDING)
    rows = bad.to_dict()["cases"]
    assert [r["classification"] for r in rows] == ["FAIL", "PASS"]
    assert set(rows[0]) == {"source", "input", "expected", "actual", "classification", "reason"}


def test_inconclusive_when_a_version_gives_nothing() -> None:
    assert _run(NOTES, {}, {}).state == "INCONCLUSIVE"


def test_not_run_states() -> None:
    assert _run(None, {}, {}).reason == "the package ships no release notes"
    assert _run(b"\x00bin", {}, {}).reason == "notes refused: binary"
    assert _run(NOTES, {}, {}, ecosystem="python").state == "NOT RUN"
    assert _run(NOTES, {}, {}, used={"other"}).state == "NOT RUN"


def test_the_probe_gets_json_args_only() -> None:
    observe, seen = _observer({}, {})
    assess(NOTES, package="slugkit", old="2.4.0", new="3.0.0", used={"slugify"}, ecosystem="npm", observe=observe)
    assert seen[0] == {
        "package": "slugkit",
        "repo": "/sandbox/repo",
        "calls": [
            {"id": 0, "callee": "slugify", "args": ["A B"]},
            {"id": 1, "callee": "slugify", "args": ["x", {"lower": False}]},
        ],
    }


def test_probe_output_parse() -> None:
    line = MARKER + '{"results": {"0": {"kind": "value", "value": {"b": 1, "a": "\\u00e9"}},'
    line += ' "1": {"kind": "undefined"},'
    line += ' "2": {"kind": "threw", "name": "TypeError", "extra": "dropped"}, "3": {"kind": "weird"}}}'
    got = probe_cmd.parse(f"noise\n{line}\n")
    assert got == {
        0: {"kind": "value", "json": '{"a":"\\u00e9","b":1}'},
        1: {"kind": "value", "json": "undefined"},
        2: {"kind": "threw", "name": "TypeError"},
        3: None,
    }
    assert probe_cmd.parse("no marker") == {}
    assert probe_cmd.parse(MARKER + "{not json") == {}


def test_probe_ids_are_plain_digits_and_deep_json_is_refused() -> None:
    line = MARKER + '{"results": {"²": {"kind": "value", "value": 1}, "12345": {"kind": "value", "value": 1}}}'
    assert probe_cmd.parse(line) == {}
    assert probe_cmd.parse(MARKER + '{"results": ' + "[" * 100_000 + "]" * 100_000 + "}") == {}


def test_the_probe_caps_each_result_so_twenty_fit_the_output_tail() -> None:
    from ddra.release_notes.probe_js import PROBE
    from ddra.sandbox.docker_runner import OUTPUT_LIMIT

    assert "text.length > 200" in PROBE
    worst = (
        len(MARKER)
        + len('{"results":{}}')
        + 20 * len('"19":{"kind":"too_long","chars":2000000,"sha256":"' + "f" * 64 + '"},')
    )
    assert worst < OUTPUT_LIMIT - 500
