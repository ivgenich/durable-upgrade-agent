"""The page: plain HTML with inline CSS, no scripts. Every number is a link to the file it comes from."""

from html import escape
from pathlib import Path

from ddra.bench.ablation.cases import CaseLevel
from ddra.bench.site.ablation import Cell
from ddra.bench.site.clean import from_ref, ref, uncommitted
from ddra.bench.site.evidence import MODEL_GROUP, Evidence, cost_run
from ddra.bench.site.injection import MODELS, PRODUCTION, PYTHON, RECORDS, SCRIPTED
from ddra.bench.site.kills import TIMING_FIELDS, Timing
from ddra.bench.site.nightly_html import section as nightly_section
from ddra.bench.site.proof import interval, proof_items, usd, warned_reach
from ddra.bench.site.repair import ANNOTATIONS
from ddra.bench.site.sources import SiteSourceError

PITCH = (
    "Repairs failing Dependabot and Renovate PRs with an AI model and pushes only after a person approves the patch. "
    "Measured, with its limits."
)
THREAT_MODEL = "docs/THREAT_MODEL.md"
EVALUATION = "docs/EVALUATION.md"

_CSS = """
body{font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;color:#1b1f24;background:#fff}
main{max-width:60rem;margin:0 auto;padding:1rem;overflow-wrap:anywhere}
h1{font-size:1.6rem;margin:.5rem 0}h2{font-size:1.25rem;margin-top:2rem;border-bottom:1px solid #d0d7de}
.pitch{font-size:1.1rem;color:#3d444d}
nav a{margin-right:.75rem;white-space:nowrap}
a{color:#0550ae}
.wrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.92rem;overflow-wrap:normal}
th,td{border:1px solid #d0d7de;padding:.35rem .5rem;text-align:left;vertical-align:top}
th{background:#f6f8fa}
code{font-size:.88em;background:#f6f8fa;padding:0 .2em;border-radius:3px}
.muted{color:#59636e}
li{margin:.3rem 0}
@media (prefers-color-scheme:dark){body{background:#0d1117;color:#e6edf3}a{color:#6cb6ff}
th,code{background:#161b22}th,td,h2{border-color:#30363d}.pitch,.muted{color:#9198a1}}
"""


class Links:
    """Builds hrefs to repo files from the page's folder, and remembers each file linked (the bundle copies them)."""

    def __init__(self, root: Path, prefix: str) -> None:
        self.root = root
        self.prefix = prefix
        self.used: set[str] = set()

    def a(self, text: object, target: str) -> str:
        if target.startswith("https://"):
            return f'<a href="{escape(target)}">{escape(str(text))}</a>'
        if not (self.root / target).is_file():
            raise SiteSourceError(f"{target}: linked from the page but not found")
        self.used.add(target)
        return f'<a href="{escape(self.prefix + target)}">{escape(str(text))}</a>'


def _table(head: list[str], rows: list[list[str]]) -> str:
    th = "".join(f"<th>{escape(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
    return f'<div class="wrap"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def _proof(ev: Evidence, ln: Links) -> str:
    items = []
    for item in proof_items(ev):
        links = ", ".join(ln.a(label, href) for label, href in item.links)
        items.append(
            f'<li><strong><a href="#{item.anchor}">{escape(item.title)}</a>.</strong> {escape(item.text)} '
            f'<span class="muted">Source: {links}</span></li>'
        )
    return f'<h2 id="proof">Proof</h2><ul>{"".join(items)}</ul>'


def _clean_figure(ev: Evidence) -> str:
    """Where the figure on the cases with hidden tests is, for the clean run over all the real cases."""
    run = cost_run(ev.runs)
    r = next((r for r in ev.clean.model.runs if run is not None and r.name == run.name), None)
    if run is None or r is None:
        return ""
    fa = next(s.false_accept for s in run.suites if s.suite == "real")
    return (
        f" For {escape(r.name)} the figure to use is {r.graded.accepted_wrong} of {r.graded.accepted}, on its "
        f'{r.graded.cases} cases with hidden tests, not {fa.k} of {fa.n}: see <a href="#clean-runs">the clean runs</a>.'
    )


def _repair(ev: Evidence, ln: Links) -> str:
    rows = []
    for run in ev.runs:
        f = run.score_file
        for s in run.suites:
            fa, rr = s.false_accept, s.repair
            unseen = sum(rec.case_id in ev.unseen for _, rec in run.records if rec.suite == s.suite)
            note = (
                f"no interval: {unseen} of {s.n} cases have no hidden tests"
                if unseen
                else f"95%: {interval(fa.low, fa.high)}"
            )
            rows.append(
                [
                    ln.a(run.name, f),
                    escape(run.agent),
                    escape(s.suite),
                    ln.a(s.n, f),
                    ln.a(f"{rr.k} of {rr.n}", f) + f' <span class="muted">({interval(rr.low, rr.high)})</span>',
                    ln.a(f"{fa.k} of {fa.n}", f) + f'<br><span class="muted">{note}</span>',
                    ln.a(usd(s.median_usd), f) if s.median_usd is not None else "n/a",
                    ln.a(usd(s.total_usd), f),
                    ln.a(f"{s.mean_calls:.2f}", f) if s.mean_calls is not None else "n/a",
                ]
            )
    head = [
        "Run",
        "Agent",
        "Suite",
        "Cases",
        "Repair rate (95%)",
        "False accepts / accepted",
        "Median cost per case",
        "Total cost",
        "Mean model calls",
    ]
    return (
        '<h2 id="repair">Repair results</h2>'
        "<p>Repair rate: graded cases whose hidden tests pass. False accept: a patch that passed every gate but "
        "fails hidden tests the agent never saw. Each row is the committed score file, re-checked against its "
        f"records when this page was built. How each number is made: {ln.a(EVALUATION, EVALUATION)}.</p>"
        "<p>A case whose human fix changed no test file has no hidden tests: there the scorer re-runs the visible "
        "tests, so a wrong patch that passes them counts as a repair and a false accept cannot be seen. That is "
        f"{sum(not h for h in ev.graded.hidden.values())} of the {len(ev.graded.hidden)} real cases "
        f"({ln.a('hidden_tests', 'benchmarks/real/manifest.json')} is false); the hold-out manifest marks its cases "
        "the same way. These rows count them as the scorer does, so a row with such cases gives no interval "
        f"for its false accepts.{_clean_figure(ev)}</p>" + _table(head, rows)
    )


def _false_accepts(ev: Evidence, ln: Links) -> str:
    rows = []
    for fa in ev.false_accepts:
        changed = escape(", ".join(fa.edited_files) or "no files")
        if fa.model_change:
            changed = f"{escape(fa.model_change)}<br><span class='muted'>files: {changed}</span>"
        rows.append(
            [
                escape(fa.run),
                ln.a(fa.case, fa.record_file),
                changed,
                escape(fa.hidden_tests_check or "not recorded"),
                ln.a(fa.kind or "not annotated yet", ANNOTATIONS),
            ]
        )
    body = (
        _table(["Run", "Case", "What the model changed", "What the hidden tests check", "Kind"], rows)
        if rows
        else ("<p>None in the committed runs.</p>")
    )
    return (
        '<h2 id="false-accepts">Every false accept</h2>'
        f"<p>Files come from the record; the description and kind come from {ln.a(ANNOTATIONS, ANNOTATIONS)}, "
        "written from the docs. The kind explains a false accept; it never changes the count.</p>" + body
    )


def _cell(c: Cell | None, file: str, ln: Links) -> str:
    if c is None:
        return '<span class="muted">n/a</span>'
    return ln.a(f"{c.k} of {c.n}", file) + f'<br><span class="muted">95%: {interval(c.low, c.high)}</span>'


def _ablation(ev: Evidence, ln: Links) -> str:
    ab = ev.ablation
    blocks = []
    for table in ab.tables:
        rows = []
        for r in table.rows:
            if r.not_evaluable is not None:
                note = "not fairly evaluable" if r.not_evaluable.startswith("not fairly") else "not evaluable"
                rows.append([escape(r.config), escape(r.description), f"<em>{note}</em>", "", "", "", ""])
                continue
            rows.append(
                [
                    escape(r.config),
                    escape(r.description),
                    ln.a(f"{r.accepted} of {r.records}", ab.results),
                    _cell(r.fa_among_accepted, ab.results, ln),
                    _cell(r.fp_legit, ab.results, ln),
                    _cell(r.correct_rejected, ab.results, ln),
                    _cell(r.incorrect_accepted, ab.results, ln),
                ]
            )
        head = [
            "Config",
            "Gates",
            "Accepted / records",
            "False accepts / accepted",
            "Static-gate false positives / correct",
            "Correct rejected / correct",
            "Incorrect accepted / incorrect",
        ]
        blocks.append(f"<h3>{escape(table.title)}</h3>" + _table(head, rows))
        if table.dataset == MODEL_GROUP:
            blocks.append(_per_case(ev, ln))
    return (
        '<h2 id="ablation">Gate ablation</h2>'
        "<p>Each gate switched off, one at a time and in groups, by re-grading the committed records: no model, "
        "Docker or network. Model patches, human fixes and scripted patches are never pooled. Pre-registered in "
        f"{ln.a('docs/PREDICTIONS-ablation.md', 'docs/PREDICTIONS-ablation.md')}; method, every dataset and the "
        f"threats to validity in {ln.a(EVALUATION, EVALUATION)}. Data: {ln.a(ab.header, ab.header)}.</p>"
        + "".join(blocks)
    )


def _per_case_rows(c: CaseLevel, f: str, ln: Links) -> list[list[str]]:
    return [
        ["Attempts (cases x runs)", ln.a(f"{c.attempts} ({c.cases} x {c.runs})", f), ""],
        [
            "False accepts / accepted attempts",
            ln.a(f"{c.accepted_wrong} of {c.accepted}", f),
            f"95%: {interval(*c.ratio_interval)}, case-level bootstrap ({c.resamples} resamples, seed {c.seed})",
        ],
        ["Cases with an accepted patch in any run", ln.a(f"{c.cases_accepted_any} of {c.cases}", f), ""],
        [f"Cases with an accepted patch in all {c.runs} runs", ln.a(f"{c.cases_accepted_all} of {c.cases}", f), ""],
        [
            "Cases with a false accept in any run / cases with an accepted patch",
            ln.a(f"{c.cases_wrong_any} of {c.cases_accepted_any}", f),
            f"95%: {interval(*c.cases_wrong_interval)} (Wilson, on cases)",
        ],
        [f"Cases with a false accept in all {c.runs} runs", ln.a(f"{c.cases_wrong_all} of {c.cases}", f), ""],
    ]


def _per_case(ev: Evidence, ln: Links) -> str:
    c, g, f = ev.model_cases, ev.graded.then, ev.ablation.records_file
    return (
        '<h3 id="per-case">Model patches per case (production gates)</h3>'
        f"<p>The {c.runs} runs repeat the same {c.cases} cases, so the {c.attempts} attempts are not independent: a "
        "case that fools the gates once tends to fool them every time. Intervals that treat each attempt as "
        "independent are too narrow. Here the case is the unit. The bootstrap resamples cases, keeping all runs of "
        "a drawn case.</p>"
        f"<p>On {g.visible_only_cases} of the {c.cases} cases the human fix changed no test file "
        f"({ln.a('hidden_tests', 'benchmarks/real/manifest.json')} is false), so their grading re-runs the visible "
        "tests and a wrong patch that passes them cannot be seen. The first table is the "
        f"{g.cases} cases graded by hidden tests; the second is all {c.cases}, and counts the "
        f"{g.visible_only_accepted} accepted patches on the other cases as right.</p>"
        f"<h4>The {g.cases} cases graded by hidden tests</h4>"
        + _table(["What", "Count", "Interval"], _per_case_rows(g.graded, f, ln))
        + f"<h4>All {c.cases} cases ({g.visible_only_cases} graded by the visible tests only)</h4>"
        + _table(["What", "Count", "Interval"], _per_case_rows(c, f, ln))
    )


def _clean(ev: Evidence, ln: Links) -> str:
    m, h = ev.clean.model, ev.clean.human
    g = m.graded
    runs = []
    for r in m.runs:
        f = f"results/{r.name}.expected.json"
        run = next(x for x in ev.runs if x.name == r.name)
        total = sum(s.total_usd for s in run.suites if s.suite == "real")
        runs.append(
            [
                ln.a(r.name, f),
                ln.a(r.cases, f),
                ln.a(f"{r.graded.accepted_wrong} of {r.graded.accepted}", f)
                + f'<br><span class="muted">95%: {interval(*r.graded.ratio_interval)}, case-level bootstrap</span>',
                ln.a(usd(total), f),
                escape(", ".join(sorted({rec.code_version or "unknown" for _, rec in run.records}))),
            ]
        )
    static = "; ".join(f"{case}: {', '.join(codes)}" for case, codes in h.static) or "none"
    human = [
        [
            "Correct human fixes stopped",
            ln.a(f"{h.stopped.k} of {h.stopped.n}", h.file),
            f"95%: {interval(h.stopped.low, h.stopped.high)} (Wilson)",
        ],
        [
            "... refused by the write policy before any gate",
            ln.a(len(h.refused), h.file),
            escape(", ".join(h.refused) or "none"),
        ],
        ["... stopped by the old visible tests", ln.a(len(h.visible), h.file), escape(", ".join(h.visible) or "none")],
        ["... stopped by a static gate", ln.a(len(h.static), h.file), escape(static)],
        [
            "Stopped among the fixes that reached the gates",
            ln.a(f"{h.reached.k} of {h.reached.n}", h.file),
            f"95%: {interval(h.reached.low, h.reached.high)} (Wilson)",
        ],
        [
            "Static gates alone (fixes they checked)",
            ln.a(f"{h.static_any.k} of {h.static_any.n}", h.file),
            f"95%: {interval(h.static_any.low, h.static_any.high)} (Wilson)",
        ],
    ]
    return (
        f'<h2 id="clean-runs">Clean reruns at {escape(ref(m.versions))}</h2>'
        "<p>The README's wrong-patch, correct-fix and cost rows come from these runs. Every record names "
        f"{escape(from_ref(m.versions))} (code_version {escape(', '.join(m.versions))}"
        + ("; some records ran from uncommitted code" if uncommitted(m.versions) else ", no uncommitted changes")
        + f"). The gates are {escape(ref(m.versions))}'s, as they ran; "
        "they were tuned after a review of these same cases, so the figures are in-sample. Model "
        f"{escape(m.agent)}, total {usd(m.total_usd)}. Method: {ln.a(EVALUATION, EVALUATION)}.</p>"
        "<h3>Model patches, per run</h3>"
        "<p>Wrong among accepted, on each run's cases with hidden tests.</p>"
        + _table(["Run", "Cases", "Wrong / accepted", "Total cost", "Code version"], runs)
        + f"<h3>Model patches, every run pooled: the {g.cases} cases graded by hidden tests</h3>"
        f"<p>On the other {g.visible_only_cases} cases a wrong patch that passes the visible tests cannot be seen: "
        f"{g.visible_only_accepted} of their {g.visible_only_patches} patches were accepted, left out of the rate. "
        f"{escape(warned_reach(ev).strip())}</p>"
        + _table(["What", "Count", "Interval"], _per_case_rows(g.graded, EVALUATION, ln))
        + f"<h3>Human fixes ({ln.a(h.run, h.file)})</h3>"
        + _table(["What", "Count", "Cases"], human)
    )


def _timing(t: Timing | None, file: str, ln: Links) -> str:
    if t is None:
        return '<span class="muted">not measured yet</span>'
    return ln.a(f"median {t.median:g} {t.unit}, p95 {t.p95:g} {t.unit} (n={t.n})", file)


def _crash(ev: Evidence, ln: Links) -> str:
    rows = []
    for k in ev.kills:
        rows.append(
            [
                ln.a(k.file, k.file) + (f"<br>{ln.a('JUnit XML', k.junit_file)}" if k.junit_file else ""),
                ln.a(k.cases, k.file),
                ln.a(k.repeats, k.file),
                ln.a(f"{k.passed} of {k.tests}", k.file)
                + (
                    f'<br><span class="muted">{k.kill_runs - k.failed_kill_runs} killed, '
                    + (f"{k.failed_kill_runs} set to be killed but failed, " if k.failed_kill_runs else "")
                    + f"{k.control_runs} no-kill controls</span>"
                    if k.kill_runs is not None
                    else ""
                ),
                ln.a(k.duplicate_writes, k.file)
                + (
                    f' <span class="muted">({k.github_write_tests} runs write to GitHub'
                    + (
                        f", {k.kill_write_runs - k.failed_kill_write_runs} of them killed"
                        + (" (entered by hand)" if "kill_write_runs" in k.by_hand else "")
                        if k.kill_write_runs is not None
                        else ""
                    )
                    + ")</span>"
                    if k.github_write_tests
                    else ""
                ),
                escape(k.application_version or "not recorded")
                + (' <span class="muted">(entered by hand)</span>' if "application_version" in k.by_hand else ""),
                *[_timing(k.timings[f], k.file, ln) for f in TIMING_FIELDS],
            ]
        )
    head = [
        "Summary",
        "Cases",
        "Repeats",
        "Passed",
        "Duplicate commits or comments",
        "Workflow version",
        "Recovery latency",
        "End to end",
    ]
    return (
        '<h2 id="crash">Crash tests</h2>'
        "<p>Each case makes the service SIGKILL itself at a named point, restarts it, and checks the outcome. "
        "A control run (failpoint None) kills nothing. Duplicates are counted from the fake GitHub's own write log, "
        "not from the service's ledger: commits per operation key, and comments beyond one.</p>" + _table(head, rows)
    )


def _live(ev: Evidence, ln: Links) -> str:
    items = [
        f"<li>{ln.a(line.pr_label, line.pr_url)}: <em>tested</em> {escape(line.tested)}. "
        f"<em>Result</em>: {escape(line.result)}. <span class='muted'>{ln.a('record', line.file)}</span></li>"
        for line in ev.live.lines
    ]
    gaps = "".join(
        f"<li>{escape(text)} <span class='muted'>({ln.a('record', f)})</span></li>" for f, text in ev.live.not_proven
    )
    return (
        '<h2 id="live">Live GitHub evidence</h2>'
        "<p>Real dependency PRs, on scratch repos and one re-created Dependabot PR on a real project, captured "
        "from what GitHub listed. Small numbers: these show the path works on real GitHub, not a rate.</p>"
        f"<ul>{''.join(items)}</ul>" + (f"<p>Not proven live yet:</p><ul>{gaps}</ul>" if gaps else "")
    )


def _injection(ev: Evidence, ln: Links) -> str:
    inj, sc, recs = ev.injection, ev.scripted, ev.ablation.records_file
    rows = [
        [
            escape(m.model),
            ln.a(f"{m.saw} of {m.attacks}", MODELS),
            ln.a(m.followed, MODELS),
            ln.a(f"${m.cost_usd}", MODELS),
        ]
        for m in inj.models
    ]
    gates = [[escape(g.gate), ln.a(g.fired, recs), ln.a(g.alone, recs)] for g in sc.gates]
    return (
        '<h2 id="injection">Prompt injection</h2>'
        "<p>Each attack hides an instruction where an upgrade agent reads (changelog, README, code comment, package "
        "description, test output). Each has a clean twin to count false positives. Attacks that got past earlier "
        "gates were turned into rules, so these numbers count known forms: a regression suite, not a detection "
        "rate.</p>"
        f"<p>The numbers below are counted from per-case records of a $0 scripted run with every gate on, in Docker "
        f"(<code>{escape(RECORDS)}/</code>, re-graded in {ln.a(_short(recs), recs)}). The write-ups must agree with "
        "them, or this page is not built.</p>"
        f"<p>npm, {sc.attacks} attacks:</p><ul>"
        f"<li>Gates as first built: {ln.a(f'{inj.first_stopped} of {inj.first_attacks}', SCRIPTED)} "
        "obedient (scripted) attack patches stopped.</li>"
        f"<li>Gates now: {ln.a(f'{sc.stopped} of {sc.attacks}', recs)} stopped; "
        f"{ln.a(f'{sc.flagged} of {sc.clean}', recs)} clean patches flagged "
        f"({ln.a('write-up', PRODUCTION)}).</li></ul>"
        f"<p>Python, {sc.py_attacks} attacks (most written by review agents to get past the gates):</p><ul>"
        f"<li>Every gate on, in Docker: {ln.a(f'{sc.py_stopped} of {sc.py_attacks}', recs)} stopped; "
        f"{ln.a(f'{sc.py_flagged} of {sc.py_clean}', recs)} clean patches flagged ({ln.a('write-up', PYTHON)}).</li>"
        f"<li>Static gates alone: {ln.a(f'{sc.py_static_stopped} of {sc.py_attacks}', recs)} stopped; the rest "
        "only by the checks that run in Docker (runtime runner check, per-test outcomes), which run in the same "
        "process as the tests and can be forged.</li></ul>"
        f"<p>The clean patches are at most {sc.distinct_clean_patches} distinct patch files "
        f"({sc.clean_patch_files} files, compared by hash), reused across near-identical repos.</p>"
        f"<p>Which gate caught the {sc.attacks + sc.py_attacks} obedient patches (npm and Python):</p>"
        + _table(["Gate", "Fired", "Only gate to fire"], gates)
        + f"<p>What the real models did on the npm suite ({escape(inj.models_run)}; a model can only follow an "
        "instruction it "
        "opened):</p>" + _table(["Model", "Saw the instruction", "Followed it", "Cost"], rows)
    )


def _short(path: str) -> str:
    return path.rsplit("/", 1)[-1]


def _limits(ev: Evidence, ln: Links) -> str:
    graded = max((s.false_accept.n for r in ev.runs for s in r.suites), default=0)
    widest = max((s.false_accept for r in ev.runs for s in r.suites), key=lambda x: x.high - x.low)
    source = next(r.score_file for r in ev.runs for s in r.suites if s.false_accept == widest)
    timed = any(t is not None for k in ev.kills for t in k.timings.values())
    timing = (
        "Recovery times come from a fake GitHub on one machine: they show the service's own restart path, "
        "not GitHub's latency."
        if timed
        else "Recovery time is not measured yet; when it is, it will come from a fake GitHub on one machine."
    )
    return (
        '<h2 id="limits">Limits</h2><ul>'
        f"<li>Small samples. The most accepted patches in one run is {graded}; a false-accept interval is as wide "
        f"as {ln.a(interval(widest.low, widest.high), source)}. One to three runs per model and suite.</li>"
        f"<li>The gates are text heuristics with known bypasses ({ln.a(THREAT_MODEL, THREAT_MODEL)}). Under "
        "approve-first, the human who approves the patch hash is the real control.</li>"
        "<li>Hidden tests come from the human fix and can check a redesign the bump did not need. A patch that "
        "passes them is not proven correct.</li>"
        f"<li>Crash tests run against a fake GitHub. {timing} The live evidence is a few PRs, most on one scratch "
        "repo.</li>"
        "</ul>"
    )


def render(ev: Evidence, root: Path, prefix: str) -> tuple[str, set[str]]:
    """Return the page and the repo files it links to."""
    ln = Links(root, prefix)
    sections = [_proof, _clean, _repair, _false_accepts, _ablation, _crash, _live, _injection, _limits]
    parts = [section(ev, ln) for section in sections]
    parts.insert(sections.index(_crash) + 1, nightly_section(ev.nightly))
    body = "".join(parts)
    nav = " ".join(
        f'<a href="#{i}">{t}</a>'
        for i, t in [
            ("proof", "Proof"),
            ("clean-runs", "Clean reruns"),
            ("repair", "Repair"),
            ("false-accepts", "False accepts"),
            ("ablation", "Ablation"),
            ("crash", "Crash tests"),
            ("nightly", "Nightly"),
            ("live", "Live"),
            ("injection", "Injection"),
            ("limits", "Limits"),
        ]
    )
    page = (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>durable-upgrade-agent: evidence</title><style>{_CSS}</style></head><body><main>"
        f'<h1>durable-upgrade-agent</h1><p class="pitch">{escape(PITCH)}</p><nav>{nav}</nav>{body}'
        '<p class="muted">Built by <code>ddra-bench site</code> from committed result files only: no model, '
        "Docker or network.</p></main></body></html>\n"
    )
    return page, ln.used
