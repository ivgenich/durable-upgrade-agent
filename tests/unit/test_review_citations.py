"""Every review report the docs and tests cite is in docs/reviews/, attributed, and free of local paths."""

import re
from pathlib import Path

ROOT = Path(__file__).parents[2]
REVIEWS = ROOT / "docs" / "reviews"
CITED = re.compile(r"\b((?:check-py|check-yarn)\d?\.md|review-security\.md|verify-security\.md)\b")
SCANNED = ("README.md", "SECURITY.md", "docs", "benchmarks", "tests", "src", "spike")
LOCAL = re.compile(r"/private/tmp|/Users/|claude-502|scratchpad/|pr-review-agent|smee\.io/")


def _text_files() -> list[Path]:
    out: list[Path] = []
    for name in SCANNED:
        path = ROOT / name
        if path.is_file():
            out.append(path)
        elif path.is_dir():
            out += [p for p in path.rglob("*") if p.suffix in {".md", ".py"} and ".venv" not in p.parts]
    return out


def test_every_cited_report_is_kept_in_docs_reviews() -> None:
    cited = {m for p in _text_files() for m in CITED.findall(p.read_text(encoding="utf-8", errors="replace"))}
    assert cited >= {"check-py.md", "check-py2.md", "check-py3.md", "check-py4.md", "review-security.md"}
    missing = sorted(name for name in cited if not (REVIEWS / name).is_file())
    assert missing == []


def test_each_report_says_who_wrote_it_and_holds_no_local_paths() -> None:
    reports = sorted(p for p in REVIEWS.glob("*.md") if p.name != "README.md")
    assert reports
    for report in reports:
        text = report.read_text(encoding="utf-8")
        assert text.startswith("> Written by a Claude agent (claude-opus-5-5) directed by the author"), report.name
        assert LOCAL.search(text) is None, (report.name, LOCAL.search(text))
