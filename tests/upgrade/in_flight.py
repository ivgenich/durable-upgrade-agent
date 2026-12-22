"""What must happen to the run the old release left waiting for approval, once a newer version starts."""

import json

import httpx
import psycopg

from ddra.storage import runs
from tests.faults.humans import REPO, Maintainer
from tests.integration import upgrade_worker as w
from tests.upgrade.conftest import Seeded
from tests.upgrade.release_code import Code


def _writes(url: str) -> list[str]:
    return [x["kind"] for x in httpx.get(f"{url}/_fake/journal", timeout=5).json()["writes"]]


def finishes(seeded: Seeded, code: Code, url: str | None = None) -> None:
    """`code` recovers the run in its approval wait; approved, it pushes once and posts no second proposal."""
    proc = code.start_worker(url or seeded.url, seeded.fake_url, seeded.flight, seeded.work, "after")
    out = w.finish(proc, Maintainer(seeded.fake_url, w.PR), seeded.ids["head"], seeded.work, "after")
    result = json.loads(out)
    assert result["state"] == "APPROVED_AWAITING_HUMAN_MERGE", result
    writes = _writes(seeded.fake_url)
    assert (writes.count("comment"), writes.count("commit")) == (1, 1), writes


def is_retired(seeded: Seeded, tree: Code, version: str) -> None:
    """The reaper at `version` ends the run with a notice on its PR and frees the PR; nothing is pushed. The run that
    had no workflow yet is admitted."""
    args = (seeded.url, seeded.fake_url, seeded.flight, str(seeded.work), version)
    seen = json.loads(tree.script("new_reaper.py", *args))
    assert seen["notice"] == {"notice": "outcome", "status": "CONFIRMED"}
    assert seen["workflow"] == "CANCELLED"
    assert set(seen["started"]) == {seeded.ids["waiting"]}  # the run that waited for a place gets it
    with psycopg.connect(seeded.url) as conn:
        run = runs.get(conn, seeded.flight)
        assert run is not None
        assert (run.state.value, run.reason_code) == ("FAILED", "workflow_version_retired")
        assert runs.active_for(conn, REPO, w.PR) is None
    comments = httpx.get(f"{seeded.fake_url}/repos/{REPO}/issues/{w.PR}/comments", timeout=5).json()
    [notice] = [c["body"] for c in comments if c["body"].startswith("<!-- ddra:outcome")]
    assert "Reason: `workflow_version_retired`" in notice
    writes = _writes(seeded.fake_url)
    assert (writes.count("comment_edit"), writes.count("commit")) == (1, 0), writes
