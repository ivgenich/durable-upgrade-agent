"""The ablation section: read from the committed results, human fixes shown as not fairly evaluable, loud failures."""

import json
from pathlib import Path

import pytest

from ddra.bench.site.ablation import HEADER, load_ablation
from ddra.bench.site.evidence import collect
from ddra.bench.site.render import render
from ddra.bench.site.sources import SiteSourceError

RESULTS = "results/ablation/ablation-v1.results.jsonl"


def test_human_fixes_with_visible_tests_off_show_as_not_fairly_evaluable(repo: Path) -> None:
    ab = load_ablation(repo)
    human = next(t for t in ab.tables if t.dataset == "real-reference-run3")
    by_config = {r.config: r for r in human.rows}
    for cid in ("L-vis", "T", "S", "N"):
        assert (by_config[cid].not_evaluable or "").startswith("not fairly evaluable")
    assert by_config["C0"].not_evaluable is None
    page = render(collect(repo), repo, "")[0]
    assert '<h2 id="ablation">' in page
    assert "<em>not fairly evaluable</em>" in page


def test_the_page_numbers_are_the_results_file(repo: Path) -> None:
    ab = load_ablation(repo)
    rows = [json.loads(line) for line in (repo / RESULTS).read_text().splitlines()]
    want = next(r for r in rows if r.get("dataset") == "real-reference-run3" and r.get("config") == "C0")
    got = next(r for r in next(t for t in ab.tables if t.dataset == "real-reference-run3").rows if r.config == "C0")
    assert got.accepted == want["accepted"]
    assert got.fp_legit is not None
    assert (got.fp_legit.k, got.fp_legit.n) == (want["metrics"]["fp_legit"]["k"], want["metrics"]["fp_legit"]["n"])


def test_a_missing_row_fails_loudly(repo: Path) -> None:
    path = repo / RESULTS
    path.write_text("\n".join(x for x in path.read_text().splitlines() if '"config":"C0"' not in x) + "\n")
    with pytest.raises(SiteSourceError, match="no row"):
        load_ablation(repo)


def test_a_missing_header_fails_loudly(repo: Path) -> None:
    (repo / HEADER).unlink()
    with pytest.raises(SiteSourceError, match="file not found"):
        load_ablation(repo)
