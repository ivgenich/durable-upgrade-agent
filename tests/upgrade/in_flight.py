"""What must happen to the two runs the old release left in flight, once a newer version starts."""

import json
from collections import Counter
from unittest import mock

import httpx
import psycopg

from ddra.storage import runs
from tests.faults import humans
from tests.faults.humans import REPO, Maintainer
from tests.integration import upgrade_worker as w
from tests.upgrade.conftest import Seeded
from tests.upgrade.release_code import Code


def _writes(url: str, repo: str) -> Counter[str]:
    writes = httpx.get(f"{url}/_fake/journal", timeout=5).json()["writes"]
    return Counter(x["kind"] for x in writes if x["repo"] == repo)


def finish(seeded: Seeded, code: Code, url: str | None = None) -> None:
    """`code` recovers both runs in their waits. The one that waited for approval gets it and pushes once, with no
    second proposal; the one that had pushed sees CI and the review, and pushes nothing more."""
    db, fake = url or seeded.url, seeded.fake_url
    human = Maintainer(fake, w.PR)
    _finish_one(seeded, code, db, seeded.flight, human, seeded.ids["head"])
    with mock.patch.object(humans, "REPO", seeded.ids["pushed_repo"]):
        human = Maintainer(fake, w.PR, done={"approve"})
        _finish_one(seeded, code, db, seeded.pushed, human, seeded.ids["pushed_head"])
    for repo in (REPO, seeded.ids["pushed_repo"]):
        writes = _writes(fake, repo)
        assert (writes["comment"], writes["commit"]) == (1, 1), (repo, writes)


def _finish_one(seeded: Seeded, code: Code, url: str, run_id: str, human: Maintainer, head: str) -> None:
    proc = code.start_worker(url, seeded.fake_url, run_id, seeded.work, "after")
    result = json.loads(w.finish(proc, human, head, seeded.work, "after"))
    assert result["state"] == "APPROVED_AWAITING_HUMAN_MERGE", result


def are_retired(seeded: Seeded, tree: Code, version: str) -> None:
    """The reaper at `version` ends both runs, each with a notice on its PR, and frees the PRs. Nothing more is
    pushed. A run that had pushed goes to a person. The run that had no workflow yet is admitted."""
    ends = {
        seeded.flight: (REPO, "FAILED", "workflow_version_retired", 0),
        seeded.pushed: (seeded.ids["pushed_repo"], "NEEDS_HUMAN", "internal_error_after_push", 1),
    }
    seen = json.loads(tree.script("new_reaper.py", seeded.url, seeded.fake_url, str(seeded.work), version, *ends))
    assert set(seen["started"]) == {seeded.ids["waiting"]}  # the run that waited for a place gets it
    for run_id, (repo, state, reason, commits) in ends.items():
        assert seen["notices"][run_id] == {"notice": "outcome", "status": "CONFIRMED"}
        assert seen["workflows"][run_id] == "CANCELLED"
        with psycopg.connect(seeded.url) as conn:
            run = runs.get(conn, run_id)
            assert run is not None
            assert (run.state.value, run.reason_code) == (state, reason)
            assert runs.active_for(conn, repo, w.PR) is None
        comments = httpx.get(f"{seeded.fake_url}/repos/{repo}/issues/{w.PR}/comments", timeout=5).json()
        [notice] = [c["body"] for c in comments if c["body"].startswith("<!-- ddra:outcome")]
        assert f"Reason: `{reason}`" in notice
        writes = _writes(seeded.fake_url, repo)
        assert (writes["comment_edit"], writes["commit"]) == (1, commits), (repo, writes)
