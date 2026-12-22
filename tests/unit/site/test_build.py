"""The page and the two Proof blocks (README.md, docs/EVALUATION.md), built from the committed result files."""

import json
import re
from dataclasses import replace
from pathlib import Path

from ddra.bench.cli import main
from ddra.bench.records import load_dir
from ddra.bench.site.blocks import END, START
from ddra.bench.site.evidence import collect
from ddra.bench.site.proof import proof_items
from ddra.bench.site.render import PITCH, render

from .conftest import REPO


def _hrefs(page: str) -> list[str]:
    return re.findall(r'href="([^"]+)"', page)


def test_builds_from_the_committed_results(tmp_path: Path) -> None:
    out = tmp_path / "site" / "index.html"
    assert main(["site", "--root", str(REPO), "--out", str(out)]) == 0
    page = out.read_text(encoding="utf-8")

    # The numbers come from the files, whatever they are now.
    summary = json.loads((REPO / "results/kill-matrix-5x-local.summary.json").read_text(encoding="utf-8"))
    assert f"{summary['passed']} of {summary['tests']}" in page
    for folder in [p for p in (REPO / "results").iterdir() if (REPO / f"results/{p.name}.expected.json").is_file()]:
        for rec in load_dir(folder):
            if rec.gates_passed and rec.hidden_tests_pass is False:
                assert rec.case_id in page, f"false accept {folder.name}/{rec.case_id} missing from the page"
    for name in ("proof", "clean-runs", "repair", "false-accepts", "crash", "live", "injection", "limits"):
        assert f'id="{name}"' in page
    clean = page[page.index('id="clean-runs"') : page.index('id="repair"')]
    assert "8 of 25" in clean  # wrong among accepted, every clean run pooled
    assert "14 of 25" in clean  # correct human fixes stopped
    assert "Static gates alone (fixes they checked)" in clean
    assert "3 of 22" in clean  # over the fixes the static gates checked, not all 25
    assert '<meta name="viewport"' in page
    assert "<script" not in page

    # Every relative link points at a file in the repo.
    local = [h for h in _hrefs(page) if not h.startswith(("https://", "#"))]
    assert local
    for href in local:
        assert (out.parent / href).resolve().is_file(), href


def test_every_proof_line_has_a_number_and_an_evidence_file() -> None:
    items = proof_items(collect(REPO))
    assert [i.title for i in items] == [
        "Why a human approves patches",
        "The wrong patches by kind (a reading of the cases, not a second measurement)",
        "Earlier paid runs 2 to 4 (uncommitted code)",
        "The same patches under today's gates (in-sample)",
        "Correct patches the gates stop",
        "Correct human fixes, earlier run (uncommitted code)",
        "Injection (a regression suite)",
        "Crash safety",
        "Real repair with human approval",
        "Cost per repair",
    ]
    for item in items:
        assert re.search(r"\d", item.text), item.title
        assert any((REPO / href).is_file() for _, href in item.links), item.title
        words = item.text.lower()
        for banned in ("autonomous", "guarantee", "immune", "production-ready", "exactly once", "exactly-once"):
            assert banned not in words, (item.title, banned)
        assert "first" not in words.split(), item.title


def test_readme_proof_block_is_current(tmp_path: Path) -> None:
    out = tmp_path / "index.html"
    assert main(["site", "--root", str(REPO), "--out", str(out), "--check-readme", str(REPO / "README.md")]) == 0


def test_readme_starts_with_the_pitch_then_the_proof() -> None:
    lines = (REPO / "README.md").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# durable-upgrade-agent"
    assert lines[2] == PITCH
    assert lines.count(START) == 1
    assert lines.count(END) == 1
    assert "first" not in "\n".join(lines[: lines.index(END)]).lower().split()


def test_stale_readme_is_caught_and_rewritten(repo: Path) -> None:
    readme = repo / "README.md"
    text = readme.read_text(encoding="utf-8")
    readme.write_text(
        re.sub(r"\| \d+ of \d+ accepted patches, from", "| 1 of 1 accepted patches, from", text),
        encoding="utf-8",
    )
    assert readme.read_text(encoding="utf-8") != text
    out = str(repo / "site" / "index.html")

    assert main(["site", "--root", str(repo), "--out", out, "--check-readme", str(readme)]) == 1
    assert main(["site", "--root", str(repo), "--out", out, "--readme", str(readme)]) == 0
    assert readme.read_text(encoding="utf-8") == text
    assert main(["site", "--root", str(repo), "--out", out, "--check-readme", str(readme)]) == 0


def test_stale_evaluation_is_caught_and_rewritten(repo: Path) -> None:
    readme, evaluation = repo / "README.md", repo / "docs/EVALUATION.md"
    text = evaluation.read_text(encoding="utf-8")
    evaluation.write_text(text.replace("10 of 30 accepted model", "1 of 1 accepted model", 1), encoding="utf-8")
    out = str(repo / "site" / "index.html")

    assert main(["site", "--root", str(repo), "--out", out, "--check-readme", str(readme)]) == 1
    assert main(["site", "--root", str(repo), "--out", out, "--readme", str(readme)]) == 0
    assert evaluation.read_text(encoding="utf-8") == text
    assert main(["site", "--root", str(repo), "--out", out, "--check-readme", str(readme)]) == 0


def test_missing_blocks_fail_the_check_and_write_nothing(repo: Path) -> None:
    from ddra.bench.site.blocks import FULL_END, FULL_HEADING

    readme, evaluation = repo / "README.md", repo / "docs/EVALUATION.md"
    out = str(repo / "site" / "index.html")
    before = readme.read_text(encoding="utf-8")
    full = evaluation.read_text(encoding="utf-8")
    for broken in (full.replace(FULL_END, ""), full.replace(FULL_HEADING + "\n", "")):
        evaluation.write_text(broken, encoding="utf-8")
        assert main(["site", "--root", str(repo), "--out", out, "--check-readme", str(readme)]) == 1
        assert main(["site", "--root", str(repo), "--out", out, "--readme", str(readme)]) == 1
        assert readme.read_text(encoding="utf-8") == before  # neither file is half-written
    evaluation.write_text(full, encoding="utf-8")
    readme.write_text(before.replace(END, ""), encoding="utf-8")
    assert main(["site", "--root", str(repo), "--out", out, "--check-readme", str(readme)]) == 1


def test_bundle_copies_every_linked_file(repo: Path, tmp_path: Path) -> None:
    bundle = tmp_path / "_site"
    assert main(["site", "--root", str(repo), "--bundle", str(bundle)]) == 0
    page = (bundle / "index.html").read_text(encoding="utf-8")
    local = [h for h in _hrefs(page) if not h.startswith(("https://", "#"))]
    assert local
    for href in local:
        assert not href.startswith("../"), href
        assert (bundle / href).is_file(), href


def _clean_section(versions: tuple[str, ...]) -> str:
    ev = collect(REPO)
    ev = replace(ev, clean=replace(ev.clean, model=replace(ev.clean.model, versions=versions)))
    page, _ = render(ev, REPO, "")
    return page[page.index('id="clean-runs"') : page.index('id="repair"')]


def test_clean_section_names_the_recorded_code() -> None:
    tag = _clean_section(("git:v0.3.0",))
    assert "Clean reruns at v0.3.0</h2>" in tag
    assert "Every record names tag v0.3.0 (code_version git:v0.3.0, no uncommitted changes)." in tag
    commit = _clean_section(("git:abc1234",))
    assert "Clean reruns at abc1234</h2>" in commit
    assert "Every record names abc1234 (code_version git:abc1234, no uncommitted changes)." in commit
    assert "v0.3.0" not in commit.split("Method:")[0]
    dirty = _clean_section(("git:v0.3.0", "git:v0.3.0-dirty"))
    assert "(code_version git:v0.3.0, git:v0.3.0-dirty; some records ran from uncommitted code)." in dirty
    assert "no uncommitted changes" not in dirty
