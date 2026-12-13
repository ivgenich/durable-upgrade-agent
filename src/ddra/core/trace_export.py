"""Optional: send a run's span file to an OTLP/HTTP collector (Jaeger, Tempo, Langfuse, an OTel Collector...).

No OpenTelemetry SDK needed: OTLP/HTTP accepts JSON, and httpx is already a dependency. Nothing in a run calls this;
the JSONL file is the record, and exporting is a step on top of it, after a run or from a cron:

    DDRA_OTLP_ENDPOINT=http://collector:4318 python -m ddra.core.trace_export .cache/runs/traces/*.spans.jsonl
    # DDRA_OTLP_HEADERS="authorization=Bearer xyz,x-scope=ddra" for collectors that want headers

Ids are derived, not random: the trace id from the run id, the span id from the span's own id, so exporting the
same file twice sends the same spans again rather than new ones.
"""

import argparse
import hashlib
import os
import sys
from pathlib import Path
from typing import Any

import httpx

from ddra.core.tracing import read_spans

SERVICE = "durable-upgrade-agent"


def _hex(value: str, chars: int) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:chars]


def _value(v: Any) -> dict[str, Any]:
    if isinstance(v, bool):
        return {"boolValue": v}
    if isinstance(v, int):
        return {"intValue": str(v)}
    if isinstance(v, float):
        return {"doubleValue": v}
    return {"stringValue": str(v)}


def to_otlp(spans: list[dict[str, Any]]) -> dict[str, Any]:
    out = []
    for s in spans:
        attrs = {
            "ddra.run_id": s.get("run_id"),
            "ddra.workflow_id": s.get("workflow_id"),
            "ddra.function_id": s.get("function_id"),
            "ddra.attempt": s.get("attempt"),
            "ddra.outcome": s.get("outcome"),
            **{f"ddra.{k}": v for k, v in (s.get("attrs") or {}).items()},
        }
        out.append(
            {
                "traceId": _hex(str(s.get("run_id")), 32),
                "spanId": _hex(str(s.get("span_id")), 16),
                "name": s["name"],
                "kind": 1,
                "startTimeUnixNano": str(int(float(s["start"]) * 1e9)),
                "endTimeUnixNano": str(int(float(s["end"]) * 1e9)),
                "attributes": [{"key": k, "value": _value(v)} for k, v in attrs.items() if v is not None],
                "status": {"code": 1 if s.get("outcome") == "ok" else 2},
            }
        )
    resource = {"attributes": [{"key": "service.name", "value": {"stringValue": SERVICE}}]}
    return {"resourceSpans": [{"resource": resource, "scopeSpans": [{"scope": {"name": "ddra"}, "spans": out}]}]}


def headers_from(raw: str | None) -> dict[str, str]:
    pairs = [p.split("=", 1) for p in (raw or "").split(",") if "=" in p]
    return {k.strip(): v.strip() for k, v in pairs}


def export(path: Path, endpoint: str, headers: dict[str, str] | None = None, client: httpx.Client | None = None) -> int:
    """POST one span file to <endpoint>/v1/traces. Returns how many spans were sent."""
    spans = read_spans(path)
    if not spans:
        return 0
    http = client or httpx.Client(timeout=10.0)
    url = endpoint.rstrip("/") + "/v1/traces"
    http.post(url, json=to_otlp(spans), headers=headers or {}).raise_for_status()
    return len(spans)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--endpoint", default=os.environ.get("DDRA_OTLP_ENDPOINT"))
    args = parser.parse_args(argv)
    if not args.endpoint:
        parser.error("set DDRA_OTLP_ENDPOINT or pass --endpoint")
    headers = headers_from(os.environ.get("DDRA_OTLP_HEADERS"))
    for path in args.files:
        print(f"{path}: {export(path, args.endpoint, headers)} spans")
    return 0


if __name__ == "__main__":
    sys.exit(main())
