"""Release check, run by .github/workflows/image.yml before a v* tag's image is built, pushed or signed.

It fails unless all of these hold for the tagged commit:

- the tag is `v` plus the version in pyproject.toml;
- docs/release-notes/<tag>.md exists and holds no `<!--` (the draft comment at its top);
- the check run `check` of GitHub Actions, the one main requires (ci.yml), succeeded on this very commit. Missing,
  still running, or any other result fails;
- the commit is on main's own line: a merge commit, or a commit made on main. The head commit of a merged pull request
  is an ancestor of main too, with a green `check` of its own, but main never was in that state.

    git rev-list --first-parent origin/main > main.txt
    gh api "repos/OWNER/REPO/commits/SHA/check-runs?check_name=check&filter=latest&per_page=100" > checks.json
    python3 -m scripts.release_preflight --tag TAG --sha SHA --checks checks.json --main main.txt

Exit 0: all hold. Exit 1: each problem, one per line. An answer it cannot read counts as a problem. Standard library
only, and no syntax newer than Python 3.12: the workflow runs it with the runner's own python3.
What to do when it fails: docs/RELEASES.md, "When the image run fails".
"""

import argparse
import json
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = "check"
APP = "github-actions"  # a check run of the same name by another App does not count


def tag_problems(tag: str, root: Path) -> list[str]:
    """The tag against pyproject.toml and the release notes."""
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    if tag != f"v{version}":  # the path below is built only from a tag that equals our own version
        return [f"the tag is {tag!r}, but pyproject.toml at this commit says version {version!r}"]
    notes = Path("docs/release-notes") / f"{tag}.md"
    if not (root / notes).is_file():
        return [f"{notes} does not exist at this commit"]
    if "<!--" in (root / notes).read_text(encoding="utf-8"):
        return [f"{notes} still holds an HTML comment (`<!--`): a draft note"]
    return []


def check_problems(answer: object, sha: str) -> list[str]:
    """GitHub's answer to "list check runs for a commit", read so that anything unexpected is a problem."""
    runs = answer.get("check_runs") if isinstance(answer, dict) else None
    if not isinstance(runs, list) or not all(isinstance(r, dict) for r in runs):
        return ["GitHub's answer holds no list of check runs"]
    ours = [r for r in runs if r.get("name") == CHECK and _app(r) == APP and r.get("head_sha") == sha]
    if not ours:
        return [f"no check run `{CHECK}` by GitHub Actions on {sha}"]
    found = []
    for run in ours:
        if run.get("status") != "completed":
            found.append(f"`{CHECK}` on {sha} has not finished (status {run.get('status')!r}): wait, then re-run this")
        elif run.get("conclusion") != "success":
            found.append(f"`{CHECK}` on {sha} ended {run.get('conclusion')!r}, not 'success'")
    return found


def main_problems(main_line: str, sha: str) -> list[str]:
    """`git rev-list --first-parent origin/main`, one full commit id per line. An empty list fails too."""
    if sha in main_line.split():
        return []
    return [f"{sha} is not a commit of main itself (`git rev-list --first-parent origin/main`): tag the merge commit"]


def _app(run: dict[str, object]) -> object:
    app = run.get("app")
    return app.get("slug") if isinstance(app, dict) else None


def main(argv: list[str] | None = None, *, root: Path = ROOT) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    p.add_argument("--tag", required=True)
    p.add_argument("--sha", required=True, help="the tagged commit")
    p.add_argument("--checks", required=True, type=Path, help="GitHub's answer, a JSON file")
    p.add_argument("--main", required=True, type=Path, help="main's own commits, one id per line")
    args = p.parse_args(argv)
    problems = tag_problems(args.tag, root)
    try:
        answer = json.loads(args.checks.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        problems.append(f"cannot read GitHub's answer about the check runs ({type(exc).__name__})")
    else:
        problems += check_problems(answer, args.sha)
    try:
        problems += main_problems(args.main.read_text(encoding="utf-8"), args.sha)
    except (OSError, ValueError) as exc:
        problems.append(f"cannot read the list of main's commits ({type(exc).__name__})")
    for problem in problems:
        print(f"::error::release preflight: {problem}")
    if problems:
        print("Nothing was built or pushed. What to do: docs/RELEASES.md, 'When the image run fails'.")
        return 1
    print(f"release preflight: ok, {args.tag} at {args.sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
