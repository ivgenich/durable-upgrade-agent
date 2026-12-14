"""Subprocess entry for the kill matrix: publish one commit against the out-of-process fake, then exit.

python -m tests.faults.publish_worker <database_url> <fake_url> <json CommitRequest fields>
DDRA_FAILPOINT in the environment makes it SIGKILL itself at that point.
"""

import json
import sys

import httpx

from ddra.github.client import GitHubClient
from ddra.github.commits import CommitRequest
from ddra.publish.publisher import publish
from ddra.storage.db import connect


def main() -> None:
    database_url, fake_url, spec = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
    req = CommitRequest(
        repo=spec["repo"],
        branch=spec["branch"],
        expected_head=spec["expected_head"],
        headline=spec["headline"],
        op_key=spec["op_key"],
        additions={k: v.encode() for k, v in spec["additions"].items()},
        author="ddra-app[bot]",  # the fake commits as this login
    )
    with connect(database_url) as conn, httpx.Client(timeout=2.0) as http:
        result = publish(conn, GitHubClient(http, api_url=fake_url), spec["run_id"], req)
    print(json.dumps({"status": result.status.value, "sha": result.sha, "reason": result.reason}))


if __name__ == "__main__":
    main()
