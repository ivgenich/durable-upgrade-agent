import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from ddra.core import trace_export
from ddra.core.tracing import Tracer, read_spans


def test_spans_are_written_with_outcome_and_result_attrs(tmp_path: Path) -> None:
    tracer = Tracer(tmp_path, "ddra:v1:o/r:1:abc")
    with tracer.span("model_turn", turn=1) as span:
        span["output_tokens"] = 75
    with pytest.raises(ValueError, match="boom"), tracer.span("run_check", check=2):
        raise ValueError("boom")
    lines = [json.loads(line) for line in tracer.path.read_text().splitlines()]
    assert [(r["name"], r["outcome"]) for r in lines] == [("model_turn", "ok"), ("run_check", "error:ValueError")]
    assert lines[0]["attrs"] == {"turn": 1, "output_tokens": 75}
    assert lines[0]["run_id"] == "ddra:v1:o/r:1:abc"
    assert lines[0]["end"] >= lines[0]["start"]
    assert "/" not in tracer.path.name.removesuffix(".spans.jsonl")


def test_long_values_are_truncated(tmp_path: Path) -> None:
    tracer = Tracer(tmp_path, "r")
    with tracer.span("x", detail="y" * 2000):
        pass
    assert len(json.loads(tracer.path.read_text())["attrs"]["detail"]) == 500


def test_a_step_span_is_written_once_per_process(tmp_path: Path) -> None:
    tracer = Tracer(tmp_path, "r")
    for _ in range(2):  # the same step (workflow, function) closing twice in one process
        with tracer.span("load_pr_step", workflow_id="r", function_id=1):
            pass
    with tracer.span("checkout_step", workflow_id="r", function_id=2):
        pass
    assert [(s["name"], s["attempt"]) for s in read_spans(tracer.path)] == [("load_pr_step", 1), ("checkout_step", 1)]


def test_a_step_run_again_by_another_process_is_attempt_two(tmp_path: Path) -> None:
    tracer = Tracer(tmp_path, "r")
    with tracer.span("model_turn_step", workflow_id="r-5", function_id=7):
        pass
    record = {"name": "model_turn_step", "workflow_id": "r-5", "function_id": 7, "span_id": "r-5#7#other-process"}
    assert tracer.append(dict(record)) is True
    assert tracer.append(dict(record)) is False  # idempotent by span id
    assert [s["attempt"] for s in read_spans(tracer.path)] == [1, 2]


def test_a_torn_last_line_is_skipped_and_not_glued_to_the_next(tmp_path: Path) -> None:
    tracer = Tracer(tmp_path, "r")
    tracer.path.write_text('{"name": "half')  # killed mid-write
    with tracer.span("next", workflow_id="r", function_id=3):
        pass
    assert [s["name"] for s in read_spans(tracer.path)] == ["next"]


def test_otlp_export_posts_derived_ids(tmp_path: Path) -> None:
    tracer = Tracer(tmp_path, "run-1")
    with tracer.span("gates_step", workflow_id="run-1", function_id=4) as extra:
        extra["findings"] = 0
    sent: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/traces"
        assert request.headers["authorization"] == "Bearer t"
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    headers = trace_export.headers_from("authorization=Bearer t")
    assert trace_export.export(tracer.path, "http://collector:4318", headers, client) == 1
    assert trace_export.export(tracer.path, "http://collector:4318", headers, client) == 1
    first, second = (s["resourceSpans"][0]["scopeSpans"][0]["spans"][0] for s in sent)
    assert (first["traceId"], first["spanId"]) == (second["traceId"], second["spanId"])  # re-export: same span
    assert len(first["traceId"]) == 32
    assert len(first["spanId"]) == 16
    assert {"key": "ddra.findings", "value": {"intValue": "0"}} in first["attributes"]
