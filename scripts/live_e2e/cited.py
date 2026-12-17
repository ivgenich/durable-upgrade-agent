"""PRs the project cites as evidence. The matrix never acts on one of them.

README.md, docs/ and results/live/ link to PRs that back published claims. A recreate, a close or a push on one
of them would change that evidence, so the driver refuses any PR named there, as a link
(github.com/<repo>/pull/<n>) or as a short reference (<repo>#<n>).

The matrix's own files are left out (results/live/e2e-matrix-*, docs/*e2e-matrix*): it writes its lane's PR into
its evidence after each scenario, and the next scenario on that lane must still run.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PLACES = ("README.md", "docs", "results/live")
OWN = "e2e-matrix"  # in the name of each file the matrix writes or pre-registers


def _files(root: Path) -> list[Path]:
    found: list[Path] = []
    for place in PLACES:
        path = root / place
        if path.is_file():
            found.append(path)
        elif path.is_dir():
            found += sorted(p for p in path.rglob("*") if p.is_file())
    return [p for p in found if OWN not in p.name]


def prs(repo: str, root: Path = ROOT) -> set[int]:
    """The PR numbers of `repo` that the evidence names."""
    pattern = re.compile(rf"(?<![\w.-]){re.escape(repo)}(?:/pull/|#)(\d+)")
    numbers: set[int] = set()
    for path in _files(root):
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        numbers |= {int(n) for n in pattern.findall(text)}
    return numbers


def refusal(repo: str, pr: int, root: Path = ROOT) -> str | None:
    """Why the matrix may not act on this PR, or None."""
    if pr in prs(repo, root):
        return f"{repo}#{pr} is cited as evidence in README.md, docs/ or results/live/: the matrix leaves it alone"
    return None
