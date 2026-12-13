"""python -m spike.github <owner/repo>

On a throwaway branch: one commit with the right expected head, the identical request again (a retry),
one with an older head (stale), then reconcile by parent + op key and read the signature status.
Every raw response is saved under out/github_fixtures/ for the fake GitHub. The branch is deleted at the end.
"""

import json
import secrets
import sys
from typing import Any

from spike.common.paths import OUT_DIR
from spike.github.api import GitHub
from spike.github.commit import branch_head, commit_files, find_by_op_key
from spike.github.token import gh_token

FIXTURES = OUT_DIR / "github_fixtures"


def save(name: str, status: int, body: Any) -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    (FIXTURES / f"{name}.json").write_text(json.dumps({"status": status, "body": body}, indent=1))


def main(repo: str) -> None:
    gh = GitHub(gh_token())
    run = secrets.token_hex(3)
    branch = f"ddra-spike/{run}"
    main_head = branch_head(gh, repo, "main")
    gh.post(f"/repos/{repo}/git/refs", {"ref": f"refs/heads/{branch}", "sha": main_head})
    op = f"spike-{run}"
    files = {"src/spike-note.txt": f"spike {run}\n"}
    row: dict[str, Any] = {"branch": branch, "base": main_head}
    try:
        s1, b1 = commit_files(gh, repo=repo, branch=branch, expected_head=main_head,
                              headline="spike: first commit", op_key=op, files=files)
        save("commit_ok", s1, b1)
        new = b1["data"]["createCommitOnBranch"]["commit"]["oid"]
        row["first"] = {"http": s1, "oid": new}

        s2, b2 = commit_files(gh, repo=repo, branch=branch, expected_head=main_head,
                              headline="spike: first commit", op_key=op, files=files)
        save("commit_retry_same_request", s2, b2)
        row["retry"] = {"http": s2, "errors": [e.get("type", "") + " " + e["message"] for e in b2.get("errors", [])],
                        "data": b2.get("data")}

        s3, b3 = commit_files(gh, repo=repo, branch=branch, expected_head="0" * 40,
                              headline="spike: bogus head", op_key=op + "-x", files=files)
        save("commit_unknown_head", s3, b3)
        row["unknown_head"] = {"http": s3, "errors": [e["message"] for e in b3.get("errors", [])]}

        s4, b4 = commit_files(gh, repo=repo, branch=branch, expected_head=new,
                              headline="spike: no-op content", op_key=op + "-noop", files=files)
        save("commit_identical_content", s4, b4)
        row["identical_content"] = {"http": s4, "errors": [e["message"] for e in b4.get("errors", [])],
                                    "oid": (b4.get("data") or {}).get("createCommitOnBranch", {}) and
                                    b4["data"]["createCommitOnBranch"]["commit"]["oid"]}

        row["head_after"] = branch_head(gh, repo, branch)
        row["reconcile_found"] = find_by_op_key(gh, repo, branch, main_head, op)
        _, c = gh.get(f"/repos/{repo}/commits/{new}")
        save("commit_rest", 200, c)
        row["verified"] = c["commit"]["verification"]
        row["author"] = c["commit"]["author"]
        row["committer"] = c["commit"]["committer"]
    finally:
        row["branch_deleted"] = gh.delete(f"/repos/{repo}/git/refs/heads/{branch}")
    (OUT_DIR / "github_probe.json").write_text(json.dumps(row, indent=1))
    print(json.dumps(row, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
