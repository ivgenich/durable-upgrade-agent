import json
from pathlib import Path

import pytest

from ddra.core.tracing import Tracer


def test_spans_are_written_with_status_and_result_attrs(tmp_path: Path) -> None:
    tracer = Tracer(tmp_path, "ddra:v1:o/r:1:abc")
    with tracer.span("model_turn", turn=1) as span:
        span["output_tokens"] = 75
    with pytest.raises(ValueError, match="boom"), tracer.span("run_check", check=2):
        raise ValueError("boom")
    lines = [json.loads(line) for line in tracer.path.read_text().splitlines()]
    assert [(r["name"], r["status"]) for r in lines] == [("model_turn", "ok"), ("run_check", "error:ValueError")]
    assert lines[0]["attrs"] == {"turn": 1, "output_tokens": 75}
    assert "/" not in tracer.path.name.removesuffix(".spans.jsonl")


def test_long_values_are_truncated(tmp_path: Path) -> None:
    tracer = Tracer(tmp_path, "r")
    with tracer.span("x", detail="y" * 2000):
        pass
    assert len(json.loads(tracer.path.read_text())["attrs"]["detail"]) == 500
