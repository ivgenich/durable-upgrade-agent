"""The page's "Nightly" section: the latest summary from the nightly-results branch, or a line saying none was given."""

from html import escape

from ddra.bench.site.kills import TIMING_FIELDS, Timing
from ddra.bench.site.nightly import NightlyGap, NightlyRun

WORKFLOW = "https://github.com/ivgenich/durable-upgrade-agent/actions/workflows/nightly-kill-matrix.yml"
COMMIT_URL = "https://github.com/ivgenich/durable-upgrade-agent/commit/"
_LABELS = {"recovery_latency": "Recovery latency", "end_to_end": "End to end"}


def _a(text: object, href: str) -> str:
    return f'<a href="{escape(href)}">{escape(str(text))}</a>'


def _timing(t: Timing | None, href: str) -> str:
    if t is None:
        return '<span class="muted">not recorded</span>'
    return _a(f"median {t.median:g} {t.unit}, p95 {t.p95:g} {t.unit} (n={t.n})", href)


def section(nightly: NightlyRun | NightlyGap | None) -> str:
    head = (
        '<h2 id="nightly">Nightly crash tests</h2>'
        f"<p>The {_a('nightly workflow', WORKFLOW)} runs the same kill matrix on a GitHub runner against the fake "
        "GitHub, with a scripted model ($0), and keeps each night's summary, pass or fail, on the "
        "<code>nightly-results</code> branch.</p>"
    )
    if nightly is None:
        return head + '<p class="muted">No nightly summary was given to this build.</p>'
    if isinstance(nightly, NightlyGap):
        return head + (
            f'<p class="muted">Latest nightly summary: not recorded ({escape(nightly.reason)}). '
            "The page was built without it.</p>"
        )
    n = nightly
    commit = _a(n.commit[:7], COMMIT_URL + n.commit) if n.commit else "not recorded"
    rows = [
        ("Run", _a(f"{n.date}, run {n.run_id}", n.url) + " " + _a(f"(nights kept: {n.nights})", n.url)),
        ("Job result", _a(n.job_result or "not recorded", n.url)),
        ("Code", commit),
        (
            "Passed",
            _a(f"{n.passed} of {n.tests}", n.url) + (" " + _a(f"({n.failed} failed)", n.url) if n.failed else ""),
        ),
        ("Duplicate commits or comments", _a(n.duplicate_writes, n.url)),
        *[(_LABELS[f], _timing(n.timings[f], n.url)) for f in TIMING_FIELDS],
    ]
    body = "".join(f"<tr><th>{escape(k)}</th><td>{v}</td></tr>" for k, v in rows)
    return head + f'<div class="wrap"><table><tbody>{body}</tbody></table></div>'
