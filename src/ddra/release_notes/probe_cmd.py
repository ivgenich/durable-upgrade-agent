"""The check command that runs the probe, and the parse of its output into observations by candidate id."""

import base64
import json
from typing import Any

from ddra.release_notes import literals, rx
from ddra.release_notes.candidates import Candidate
from ddra.release_notes.classify import Observation
from ddra.release_notes.probe_js import MARKER, PROBE

REPO = "/sandbox/repo"
_ID = rx.compile(r"^[0-9]{1,4}$")
_KINDS = frozenset({"value", "threw", "undefined", "missing", "unserialisable", "too_long", "timeout", "not_loaded"})


def spec(package: str, calls: list[Candidate], repo: str = REPO) -> dict[str, Any]:
    listed = [{"id": c.id, "callee": c.callee, "args": c.args} for c in calls]
    return {"package": package, "repo": repo, "calls": listed}


def script(edge_spec: dict[str, Any], repo: str = REPO) -> str:
    """Shell for one check: write the probe to the work area, run it from the repository, always exit 0."""
    data = base64.b64encode(json.dumps(edge_spec).encode()).decode()
    probe = base64.b64encode(PROBE.encode()).decode()
    return (
        f"cd {repo} && export DDRA_EDGE_SPEC={data} && "
        f"echo {probe} | base64 -d > /tmp/ddra-edge.js && node /tmp/ddra-edge.js; exit 0"
    )


def _observation(raw: object) -> Observation:
    if not isinstance(raw, dict) or raw.get("kind") not in _KINDS:
        return None
    if raw["kind"] == "value":
        return {"kind": "value", "json": literals.dumps(raw.get("value"))}
    if raw["kind"] == "undefined":
        return {"kind": "value", "json": "undefined"}
    return {k: v for k, v in raw.items() if k in ("kind", "name", "type", "chars", "sha256")}


def parse(output: str) -> dict[int, Observation]:
    """Observations by candidate id from the probe's line; an empty dict when the line is missing or malformed."""
    for line in reversed(output.splitlines()):
        if line.startswith(MARKER):
            try:
                results = json.loads(line[len(MARKER) :]).get("results", {})
            except json.JSONDecodeError, AttributeError, RecursionError:
                return {}
            if not isinstance(results, dict):
                return {}
            return {int(k): _observation(v) for k, v in results.items() if _ID.search(str(k))}
    return {}
