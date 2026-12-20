"""The live end-to-end matrix: `uv run --locked python -m scripts.live_e2e.driver <command>`.

  preflight  [--scenario S]           read-only checks; exit 1 with the problems
  run        [--scenario S] (--live | --dry-run) [--total-usd X] [--port P] [--allow-dirty]
                                      run one scenario, a comma list, or `all` (default); --dry-run prints every
                                      step and does nothing else. A run that touches GitHub (and may spend money)
                                      needs --live; scenario 12 alone is local and free and needs neither.
                                      A real-model scenario refuses uncommitted code unless --allow-dirty
  setup-base --lane py-pytest|py-unittest|npm [--dry-run]
                                      push the lane's base files to its new repo (one commit, the owner's git)

A run needs DDRA_DATABASE_URL_BASE (read -rs, never on the command line), the App's files in ~/.config/ddra, and
ANTHROPIC_API_KEY only when a real-model scenario (1, 2) is selected. On Linux the sandbox runs under gVisor
(DDRA_SANDBOX_RUNTIME=runsc, required). Evidence: results/live/e2e-matrix-<UTC stamp>.json, .requests.jsonl and
.model.jsonl. Pre-registration: docs/PREDICTIONS-e2e-matrix.md.
"""

import argparse
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from ddra.bench import provenance
from ddra.core.config import Settings
from scripts.live_e2e import dry, env, matrix, preflight, setup_base
from scripts.live_e2e.scenarios import TOTAL_CAP_USD, Scenario, select

ROOT = Path(__file__).resolve().parents[2]


def _total(text: str) -> float:
    value = float(text)
    if not 0 < value <= TOTAL_CAP_USD:
        raise argparse.ArgumentTypeError(f"--total-usd must be above 0 and at most {TOTAL_CAP_USD:g}")
    return value


def _settings(selected: list[Scenario]) -> Settings:
    if all(s.lane == "local" for s in selected):
        return Settings(_env_file=None)  # type: ignore[call-arg]  # scenario 12 needs no App
    app = env.App.load()
    return Settings(  # type: ignore[call-arg]  # pydantic-settings' init option
        _env_file=None, github_app_id=int(app.app_id), github_private_key_path=app.key_path, github_app_slug=app.slug
    )


def refuse_without_live(selected: list[Scenario]) -> str:
    """Why `run` without --live is refused; empty when only local scenarios (12) are selected."""
    github = [s.id for s in selected if s.lane != "local"]
    if not github:
        return ""
    return f"scenario(s) {', '.join(github)} write to GitHub and may spend money: add --live (or --dry-run to see them)"


def guard_paid(selected: list[Scenario], *, allow_dirty: bool) -> None:
    """A real-model scenario spends money: refuse uncommitted code unless --allow-dirty (bench.provenance)."""
    if any(s.real for s in selected):
        provenance.require_clean("the live e2e matrix (real-model scenarios)", allow_dirty=allow_dirty)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="live_e2e.driver", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    p.add_argument("command", choices=["preflight", "run", "setup-base"])
    p.add_argument("--scenario", default="all")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--live", action="store_true", help="really run: GitHub writes, services, maybe model spend")
    p.add_argument("--total-usd", type=_total, default=TOTAL_CAP_USD)
    p.add_argument("--port", type=int, default=8021, help="the service; the webhook filter takes the next one")
    p.add_argument("--lane", default="py-pytest")
    p.add_argument("--allow-dirty", action="store_true", help="real-model scenarios on uncommitted code")
    args = p.parse_args(argv)
    on_host = env.host()
    if args.command == "setup-base":
        return setup_base.run(args.lane, ROOT / ".cache" / "live-e2e" / "setup", args.dry_run)
    selected = select(args.scenario)
    if args.dry_run and args.live:
        raise SystemExit("--dry-run and --live together: choose one")
    if args.command == "run" and not args.dry_run and not args.live and refuse_without_live(selected):
        raise SystemExit(refuse_without_live(selected))
    if args.command == "run" and args.live:
        guard_paid(selected, allow_dirty=args.allow_dirty)
    if args.dry_run:
        if args.command == "preflight":
            raise SystemExit("preflight is read-only already; --dry-run is for run")
        dry.run(selected, args.total_usd, on_host)
        return 0
    found = preflight.check(selected, _settings(selected), os.environ.get("ANTHROPIC_API_KEY"), on_host, args.port)
    print(json.dumps(found, indent=1))
    for problem in found["problems"]:
        print(f"NOT READY: {problem}", file=sys.stderr)
    if args.command == "preflight" or found["problems"]:
        return 1 if found["problems"] else 0
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return matrix.run(selected, args.total_usd, on_host, args.port, matrix.Paths(ROOT, stamp))


if __name__ == "__main__":
    sys.exit(main())
