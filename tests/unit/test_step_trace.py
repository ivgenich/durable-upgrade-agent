from pathlib import Path

import pytest

from ddra.agent.mock_provider import MockProvider
from ddra.agent.pricing import PriceTable
from ddra.core.tracing import read_spans, span_file
from ddra.workflows import runtime
from ddra.workflows.step_trace import annotate, bind_run, traced

PRICES = Path(__file__).parents[2] / "pricing" / "anthropic-2026-12-13.json"


@traced
def a_step(x: int) -> int:
    annotate(doubled=x * 2)
    return x * 2


@traced
def a_failing_step() -> None:
    raise KeyError("nope")


def test_traced_writes_a_span_with_annotations_and_errors(tmp_path: Path) -> None:
    runtime.configure(
        runtime.Runtime(MockProvider([]), PriceTable.load(PRICES), "postgresql://unused", work_dir=tmp_path)
    )
    bind_run("ddra:v1:o/r:1:h")
    assert a_step(21) == 42
    with pytest.raises(KeyError):
        a_failing_step()
    spans = read_spans(span_file(tmp_path / "traces", "ddra:v1:o/r:1:h"))
    assert [(s["name"], s["outcome"]) for s in spans] == [("a_step", "ok"), ("a_failing_step", "error:KeyError")]
    assert spans[0]["attrs"] == {"doubled": 42}


def test_an_unwritable_trace_dir_never_fails_the_step(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("x")
    runtime.configure(
        runtime.Runtime(MockProvider([]), PriceTable.load(PRICES), "postgresql://unused", trace_dir=blocker / "traces")
    )
    bind_run("r")
    assert a_step(1) == 2
