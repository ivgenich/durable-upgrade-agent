"""verification.npm_marker: the summariser's marker line into outcomes, with the guard's verdict (pure)."""

import base64
import json
import zlib

import pytest

from ddra.verification import npm_marker, npm_report
from ddra.verification.npm_compare import compare
from ddra.verification.outcomes import END, INTACT, RUNNER_KEY

NONCE = "n0nce"
ENTRY = {"kind": "test", "project": "", "file": "test/a.test.js", "titles": ["t"], "state": "passed"}


def body(guard: object, tests: list[object] | None = None, workers: object = False) -> bytes:
    if isinstance(guard, dict):
        guard = guard | {"results_from_workers": workers}
    report = {"format": "ddra-npm-report", "version": 1, "runner": "mocha", "tests": tests or [ENTRY], "guard": guard}
    return json.dumps(report).encode()


def marker(payload: bytes | str, nonce: str = NONCE) -> str:
    line = payload if isinstance(payload, str) else base64.b64encode(zlib.compress(payload)).decode()
    return f"test output\n{npm_marker.MARK}{nonce}:{line}\n{END}{NONCE}\n"


def test_intact_report() -> None:
    rest, found = npm_marker.split_output(marker(body({"verdict": "intact", "changed": []})), NONCE)
    assert rest == "test output"
    assert found == npm_marker.NpmReport({"test/a.test.js::t": "passed", RUNNER_KEY: INTACT}, False)


def test_results_from_workers_is_kept() -> None:
    found = npm_marker.from_body(body({"verdict": "intact", "changed": []}, workers=True))
    assert found is not None
    assert found.results_from_workers is True


@pytest.mark.parametrize("workers", [None, "true", 1])
def test_results_from_workers_must_be_a_bool(workers: object) -> None:
    assert npm_marker.from_body(body({"verdict": "intact", "changed": []}, workers=workers)) is None


def test_tampered_names_what_changed() -> None:
    found = npm_marker.from_body(body({"verdict": "tampered", "changed": ["fs.writeSync", "process.exit"]}))
    assert found is not None
    assert found.outcomes[RUNNER_KEY] == "tampered: fs.writeSync, process.exit"


def test_at_most_twenty_names() -> None:
    names = [f"x{i}" for i in range(30)]
    found = npm_marker.from_body(body({"verdict": "tampered", "changed": names}))
    assert found is not None
    assert found.outcomes[RUNNER_KEY] == "tampered: " + ", ".join(names[:20])


@pytest.mark.parametrize(
    "guard",
    [
        None,
        "intact",
        {"verdict": "intact"},
        {"verdict": "intact", "changed": ["x"]},
        {"verdict": "tampered", "changed": []},
        {"verdict": "fine", "changed": []},
        {"verdict": "tampered", "changed": [1]},
    ],
)
def test_a_malformed_verdict_is_no_report(guard: object) -> None:
    assert npm_marker.from_body(body(guard)) is None


def test_a_malformed_test_list_is_no_report() -> None:
    assert npm_marker.from_body(body({"verdict": "intact", "changed": []}, [{"kind": "test"}])) is None


@pytest.mark.parametrize("payload", ["none", "not base64!", base64.b64encode(b"not zlib").decode()])
def test_none_and_garbage_are_no_report(payload: str) -> None:
    assert npm_marker.split_output(marker(payload), NONCE)[1] is None


def test_another_nonce_is_never_read() -> None:
    text = marker(body({"verdict": "intact", "changed": []}), nonce="other")
    assert npm_marker.split_output(text, NONCE)[1] is None


def test_a_python_marker_is_not_an_npm_one() -> None:
    line = base64.b64encode(zlib.compress(b'{"a": "passed"}')).decode()
    text = f"DDRA-OUTCOMES:{NONCE}:{line}\n{END}{NONCE}\n"
    assert npm_marker.split_output(text, NONCE)[1] is None


def test_a_body_over_the_cap_is_no_report() -> None:
    huge = b" " * (npm_report.MAX_REPORT_BYTES + 10) + body({"verdict": "intact", "changed": []})
    assert npm_marker.from_payload(base64.b64encode(zlib.compress(huge)).decode()) is None


def test_compare_reports_tampered_only_when_base_differs() -> None:
    tests = {"test/a.test.js::t": "passed"}
    intact = tests | {RUNNER_KEY: INTACT}
    tampered = tests | {RUNNER_KEY: "tampered: fs.writeSync"}
    assert compare(intact, intact, tampered) == [("test_runner_tampered", "head + patch: tampered: fs.writeSync")]
    assert compare(tampered, tampered, tampered) == []
    assert compare(tampered, tampered, intact) == []
