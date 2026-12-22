"""The screen table: how many PRs each screen of docs/PLAN-python-cases.md dropped, and why."""

from collections import Counter

from ddra.bench.real.mined.record import Candidate

SCREENS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("1 shape", ("licence", "fork_or_archived", "language", "commit_count", "no_human_commit", "commit_shape")),
    ("2 files", ("too_many_files", "no_lock_changed", "no_source_changed")),
    ("3 title", ("title",)),
    ("repository cap", ("repo_cap",)),
    ("4 checks", ("checks",)),
    ("5 bump diff", ("bump_changes_more", "lock_not_at_root")),
    (
        "6 human fix",
        (
            "fix_edits_manifest", "fix_also_edits_docs", "fix_tests_only", "fix_edits_harness", "fix_edits_generated",
            "fix_deletes_or_renames", "fix_edits_refused_file", "fix_whitespace_only",
        ),
    ),
    ("7 failed checks", ("bump_failure_not_test",)),
    (
        "8 lock kind",
        ("only_poetry", "only_pipenv", "only_pdm", "poetry_and_more", "pipenv_and_more", "pdm_and_more"),
    ),
)  # fmt: skip


def table(candidates: list[Candidate]) -> str:
    """A Markdown table: screen, dropped, left after it, and the drops by code. Codes of no screen above are the
    layout screen's (the service's own reason codes) and errors."""
    dropped = Counter(c.reason_code for c in candidates if c.status == "skipped")
    known = {code for _, codes in SCREENS for code in codes}
    rows = [*SCREENS, ("9 layout", tuple(sorted(set(dropped) - known)))]
    left = len(candidates)
    lines = ["| Screen | Dropped | Left | Dropped by reason |", "|---|---|---|---|", f"| found | | {left:,} | |"]
    for name, codes in rows:
        found = [(code, dropped[code]) for code in codes if dropped[code]]
        left -= (total := sum(n for _, n in found))
        why = ", ".join(f"`{code}` {n:,}" for code, n in sorted(found, key=lambda x: -x[1]))
        lines.append(f"| {name} | {total:,} | {left:,} | {why} |")
    return "\n".join(lines)
