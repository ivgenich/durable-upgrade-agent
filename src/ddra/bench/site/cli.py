"""`ddra-bench site`: build the evidence page from committed result files (no model, Docker or network).

Default: `site/index.html`, linking to the repo files with `../` paths (works from a checkout).
`--bundle DIR`: `DIR/index.html` plus a copy of every linked file at the same path, for GitHub Pages.
`--nightly DIR`: a folder of nightly kill-matrix summaries (the nightly-results branch); the page shows the latest.
`--readme README.md` rewrites the README's headline table and the full Proof block in docs/EVALUATION.md next to it;
`--check-readme README.md` exits 1 if either is stale or missing.
"""

import argparse
import os
import shutil
import sys
from pathlib import Path

from ddra.bench.site.blocks import targets
from ddra.bench.site.evidence import collect
from ddra.bench.site.render import render
from ddra.bench.site.sources import SiteSourceError


def add_parser(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = sub.add_parser("site", help="build the evidence page from the committed result files")
    p.add_argument("--root", type=Path, default=Path(), help="repository root (default: current folder)")
    out = p.add_mutually_exclusive_group()
    out.add_argument("--out", type=Path, help="page path (default: <root>/site/index.html)")
    out.add_argument("--bundle", type=Path, metavar="DIR", help="write DIR/index.html plus every linked file")
    p.add_argument(
        "--nightly",
        type=Path,
        metavar="DIR",
        help="a folder of nightly kill-matrix summaries (the nightly-results branch); the page shows the latest",
    )
    p.add_argument("--readme", type=Path, help="rewrite the Proof blocks in this README and its docs/EVALUATION.md")
    p.add_argument(
        "--check-readme",
        type=Path,
        help="exit 1 if the Proof blocks in this README or its docs/EVALUATION.md are stale",
    )


def _prefix(root: Path, page: Path) -> str:
    rel = os.path.relpath(root.resolve(), page.parent.resolve())
    return "" if rel == "." else rel.replace(os.sep, "/") + "/"


def build(root: Path, page: Path, *, bundle: bool = False, nightly: Path | None = None) -> set[str]:
    """Write the page; with `bundle`, links are relative to the page's folder and each linked file is copied.
    `nightly`: a folder of nightly summaries; the page links to the latest one on the nightly-results branch."""
    ev = collect(root, nightly)
    html, used = render(ev, root, "" if bundle else _prefix(root, page))
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(html, encoding="utf-8")
    if bundle:
        for rel in sorted(used):
            dest = page.parent / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / rel, dest)
    return used


def main(args: argparse.Namespace) -> int:
    root: Path = args.root
    page = args.bundle / "index.html" if args.bundle else (args.out or root / "site" / "index.html")
    try:
        used = build(root, page, bundle=args.bundle is not None, nightly=args.nightly)
        if args.readme:
            for path, text in targets(args.readme, collect(root)):
                path.write_text(text, encoding="utf-8")
        if args.check_readme:
            stale = [
                str(p) for p, text in targets(args.check_readme, collect(root)) if p.read_text(encoding="utf-8") != text
            ]
            if stale:
                print(
                    f"{', '.join(stale)}: Proof block is stale; "
                    f"run uv run ddra-bench site --readme {args.check_readme}",
                    file=sys.stderr,
                )
                return 1
    except SiteSourceError as exc:
        print(f"site: {exc}", file=sys.stderr)
        return 1
    print(f"wrote {page} ({len(used)} linked files)")
    return 0
