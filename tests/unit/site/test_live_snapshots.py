"""A live record written by scripts/live_bc (`pr` plus labelled `snapshots`) is read from its last snapshot."""

import json
from pathlib import Path

from ddra.bench.site.live import load_live


def test_snapshot_record_takes_state_and_commits_from_the_last_snapshot(tmp_path: Path) -> None:
    def snap(state: str, commits: list[str]) -> dict[str, object]:
        return {"commits": [{"author": a} for a in commits], "db": {"runs": [{"state": state}]}}

    record = {
        "pr": "https://github.com/o/scratch/pull/2",
        "snapshots": [
            snap("AWAITING_APPROVAL", ["dependabot[bot]"]),
            snap("AWAITING_CI", ["dependabot[bot]", "a[bot]"]),
        ],
    }
    (tmp_path / "results/live").mkdir(parents=True)
    (tmp_path / "results/live/checks.json").write_text(json.dumps(record), encoding="utf-8")
    [line] = load_live(tmp_path).lines
    assert line.final_state == "AWAITING_CI"
    assert line.bot_commits == 1
    assert line.result.startswith("AWAITING_CI; 1 bot commit")
