"""Run with v0.3.0's own code: a second active run on a pull request, the repo spelled in another letter case, as
v0.3.0 made it for a delivery in the new spelling. Prints its run id.

    python old_case_clash.py <database_url> <repo> <pr_number>
"""

import sys

import psycopg

from ddra.storage import runs


def main() -> None:
    url, repo, number = sys.argv[1:4]
    with psycopg.connect(url) as conn:
        run = runs.create(conn, repo=repo, pr_number=int(number), head_sha="c" * 40, base_sha="b" * 40)
        assert run is not None, "this release refused the second run"
    print(run.run_id)


if __name__ == "__main__":
    main()
