"""Screen 9 of docs/PLAN-python-cases.md: the service's own layout check and preflight on the fetched commits.

Git only (bench.real.git_fetch, hardened): nothing of the repository runs. The checkout is removed afterwards; the
case builder fetches a kept case again.
"""

import re
import shutil
import tomllib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ddra.bench.real import git_fetch
from ddra.bench.real.mined.build import fetch_commits
from ddra.bench.real.mined.python.files import UNSUPPORTED
from ddra.bench.real.mined.record import Candidate
from ddra.core.reasons import Reason
from ddra.ecosystems import dispatch
from ddra.ecosystems.python import requirements as reqs
from ddra.ecosystems.python.layout import Layout, Refusal, choose_python
from ddra.security import python_checks

Fetch = Callable[[str, list[str], Path], None]
_CARET = re.compile(r"^\^(\d+)\.(\d+)(?:\.\d+)?$")


def _decided(c: Candidate, code: str, reason: str, **facts: Any) -> Candidate:
    status = "picked" if not code else "skipped"
    changes = {"status": status, "stage": "tree", "reason_code": code, "reason": reason[:300]} | facts
    return Candidate.model_validate(c.model_dump() | changes)


def judge(c: Candidate, base: Path, head: Path) -> Candidate:
    """A uv or pip pick after the layout check and the preflight, with its versions read from the lock."""
    layout = dispatch.classify_dir(base)
    if not isinstance(layout, Layout):
        code = str(layout.code) if isinstance(layout, Refusal) else "not_a_python_project"
        return _decided(c, code, layout.detail if isinstance(layout, Refusal) else "no Python project at the root")
    findings, bumps = python_checks.preflight(base, head, layout)
    label = ""
    if findings:
        codes = list(dict.fromkeys(str(f.code) for f in findings))
        if codes != [str(Reason.MISSING_INTEGRITY)] or layout.hash_mode:
            return _decided(c, codes[0], "; ".join(f"{f.code} {f.path}: {f.detail}" for f in findings))
        label = codes[0]
    named = [b for b in bumps if b.package == reqs.normalize(c.package)]
    if not named:
        return _decided(c, "bump_not_in_lock", f"the lock diff bumps {[b.package for b in bumps][:5]}, not the title's")
    return _decided(c, "", f"{layout.kind} project, Python {layout.python}", label=label, lockfile=layout.kind,
                    old_version=named[0].from_version, new_version=named[0].to_version)  # fmt: skip


def _toml(root: Path, name: str) -> dict[str, Any]:
    """The file as a table, {} if it is absent, unreadable or a symlink (a link may name a file of this host)."""
    data = dispatch.dir_reader(root)(name)
    try:
        return tomllib.loads(data.decode("utf-8")) if data else {}
    except UnicodeDecodeError, tomllib.TOMLDecodeError:
        return {}


def _python_spec(pyproject: dict[str, Any]) -> str | None:
    """requires-python, or Poetry's own `python = "^3.11"` as a specifier (None: absent, or a form we do not read)."""
    if isinstance(spec := (pyproject.get("project") or {}).get("requires-python"), str):
        return spec
    poetry = ((pyproject.get("tool") or {}).get("poetry") or {}).get("dependencies") or {}
    spec = poetry.get("python")
    if isinstance(spec, str) and (m := _CARET.match(spec)):
        return f">={m[1]}.{m[2]},<{int(m[1]) + 1}"
    return spec if isinstance(spec, str) else None


def judge_unsupported(c: Candidate, head: Path) -> Candidate:
    """Whether the lock kind is all that stops a Poetry, Pipenv or pdm project: code `only_<kind>` stays when it is.
    The project must be at the root and not mixed with npm, on a Python we have, with every locked package from PyPI."""
    layout = dispatch.classify_dir(head)
    if not isinstance(layout, Refusal) or layout.code != Reason.LOCKFILE_UNSUPPORTED:
        why = f"{layout.code}: {layout.detail}" if isinstance(layout, Refusal) else "no project at the root"
        return _decided(c, f"{c.lockfile}_and_more", why)
    if isinstance(python := choose_python(_python_spec(_toml(head, "pyproject.toml"))), Refusal):
        return _decided(c, f"{c.lockfile}_and_more", python.detail)
    packages = _toml(head, f"{c.lockfile}.lock").get("package") or []
    if sources := [p.get("name") for p in packages if isinstance(p, dict) and p.get("source")]:
        return _decided(c, f"{c.lockfile}_and_more", f"packages not from PyPI: {sources[:3]}")
    return _decided(c, f"only_{c.lockfile}", f"{c.lockfile} lock; every other screen passed")


def screen(c: Candidate, work: Path, fetch: Fetch = fetch_commits) -> Candidate:
    """Fetch the PR's base and bump commits, judge them, and remove the checkout."""
    scratch = work / c.task_id
    src, base, head = scratch / "src", scratch / "base", scratch / "head"
    try:
        fetch(f"https://github.com/{c.repo}", [c.bump_sha, c.parent_sha], src)
        for sha, dest in ((c.parent_sha, base), (c.bump_sha, head)):
            git_fetch.reset(src, sha)
            shutil.copytree(src, dest, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        return judge_unsupported(c, head) if c.lockfile in UNSUPPORTED else judge(c, base, head)
    except (git_fetch.GitError, OSError, ValueError) as exc:
        return _decided(c, "tree_error", f"{type(exc).__name__}: {exc}")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
