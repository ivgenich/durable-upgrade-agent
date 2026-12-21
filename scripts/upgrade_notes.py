"""CI check: a pull request that changes what an upgrade needs must add an upgrade note to docs/UPGRADING.md.

What needs a note comes from docs/RELEASES.md ("Release rules"), docs/UPGRADING.md and docs/OPERATIONS.md ("How
to add a migration"):

- a new migration file under src/ddra/storage/migrations/ (its name, such as `0004_repo_case`);
- a new `APPLICATION_VERSION` in src/ddra/workflows/dbos_setup.py (the new version, such as `ddra-12`);
- in src/ddra/core/config.py: a setting removed or renamed, a new setting with no default, a changed default, or a
  new name in `missing_for_service` (the environment variable, such as `DDRA_BUDGET_USD_PER_DAY`).

A note counts when the pull request's added lines in docs/UPGRADING.md name each of these. The escape hatch, for a
change that needs no note: the PR label `no-upgrade-note`, or a commit in the PR with the line
`Upgrade-Note: none (reason)`, the reason not empty.

A migration file that is in the last release (the newest v* tag reachable from the merge base) must not be edited,
deleted or renamed: src/ddra/storage/migrate.py refuses to start a database that applied the old file. A note does
not help there; only the escape hatch lets such a change pass.

    python -m scripts.upgrade_notes --base BASE_SHA --head HEAD_SHA [--labels "a,b"]

Exit 0: no note needed, a note names everything, or the escape hatch is used. Exit 1: a note is missing. Exit 2:
git failed. Nothing here reaches the network.
"""

import argparse
import ast
import re
import subprocess  # runs git only, with fixed arguments
import sys
from dataclasses import dataclass

MIGRATIONS = "src/ddra/storage/migrations/"
VERSION_FILE = "src/ddra/workflows/dbos_setup.py"
CONFIG_FILE = "src/ddra/core/config.py"
NOTES = "docs/UPGRADING.md"
LABEL = "no-upgrade-note"
_TRAILER = re.compile(r"^Upgrade-Note:\s*none\s*\((?P<reason>[^)]*\S[^)]*)\)\s*$", re.MULTILINE | re.IGNORECASE)
_ENV_NAME = re.compile(r"\b(?:DDRA|ANTHROPIC)_[A-Z0-9_]+\b")


@dataclass(frozen=True)
class Need:
    """One change that needs a note, and the text the note must name."""

    reason: str
    mention: str


@dataclass(frozen=True)
class Setting:
    env_names: tuple[str, ...]
    required: bool
    default: str


def new_migrations(changes: list[tuple[str, str]]) -> list[Need]:
    """Migration files the PR adds (or renames into place), from `git diff --name-status` rows."""
    found = []
    for status, path in changes:
        if status[0] in "AR" and path.startswith(MIGRATIONS) and path.endswith(".sql"):
            name = path.removeprefix(MIGRATIONS).removesuffix(".sql")
            found.append(Need(f"new migration {path}", name))
    return found


def released_migration_edits(rows: list[list[str]], released: set[str], tag: str) -> list[str]:
    """Why each change to a migration file of the release `tag` fails, from `git diff --name-status` rows. A rename
    takes the old name away, so it counts as a delete."""
    found = []
    for row in rows:
        status, path = row[0], row[1]
        if path not in released or not path.endswith(".sql") or status[0] not in "MTDR":
            continue
        how = "edited" if status[0] in "MT" else "deleted"
        name = path.removeprefix(MIGRATIONS).removesuffix(".sql")
        found.append(f"released migration {name} {how} (in {tag}): deployed databases will refuse to start")
    return found


def app_version(source: str | None) -> str | None:
    """The module-level `APPLICATION_VERSION`, plain or annotated, if its value is a plain string literal."""
    if source is None:
        return None
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in tree.body:
        target = node.targets[0] if isinstance(node, ast.Assign) and len(node.targets) == 1 else None
        if isinstance(node, ast.AnnAssign):
            target = node.target
        value = node.value if isinstance(node, ast.Assign | ast.AnnAssign) else None
        if isinstance(target, ast.Name) and target.id == "APPLICATION_VERSION":
            return value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else None
    return None


def version_change(old: str | None, new: str | None) -> list[Need]:
    before, after = app_version(old), app_version(new)
    if after is None:
        # Read before but not now: the version may have changed in a form this check cannot read.
        return [Need("APPLICATION_VERSION no longer a plain string literal", "APPLICATION_VERSION")] if before else []
    if before == after:
        return []
    return [Need(f"APPLICATION_VERSION {before} -> {after}", after)]


def _field_call(value: ast.expr | None) -> ast.Call | None:
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Name) and value.func.id == "Field":
        return value
    return None


def _setting(name: str, value: ast.expr | None) -> Setting:
    env_names: tuple[str, ...] = (f"DDRA_{name.upper()}",)
    default: ast.expr | None = value
    call = _field_call(value)
    if call is not None:
        kw = {k.arg: k.value for k in call.keywords if k.arg}
        default = kw.get("default", call.args[0] if call.args else None)
        if "default_factory" in kw:
            default = kw["default_factory"]
        alias = kw.get("validation_alias", kw.get("alias"))
        if isinstance(alias, ast.Call):
            env_names = tuple(a.value for a in alias.args if isinstance(a, ast.Constant) and isinstance(a.value, str))
        elif isinstance(alias, ast.Constant) and isinstance(alias.value, str):
            env_names = (alias.value,)
    required = default is None or (isinstance(default, ast.Constant) and default.value is Ellipsis)
    return Setting(env_names, required, "" if default is None else ast.unparse(default))


def settings_of(source: str | None) -> tuple[dict[str, Setting], set[str]]:
    """The `Settings` fields, and the environment names `missing_for_service` asks for. Empty if unparsable."""
    if source is None:
        return {}, set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}, set()
    fields: dict[str, Setting] = {}
    required: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Settings":
            for item in node.body:
                if isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                    fields[item.target.id] = _setting(item.target.id, item.value)
        if isinstance(node, ast.FunctionDef) and node.name == "missing_for_service":
            for sub in ast.walk(node):
                if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
                    required.update(_ENV_NAME.findall(sub.value))
    return fields, required


def settings_change(old: str | None, new: str | None) -> list[Need]:
    before, before_required = settings_of(old)
    after, after_required = settings_of(new)
    if not after:  # the file is gone or broken at head: lint and the tests report that
        return []
    needs: list[Need] = []
    after_names = {env for s in after.values() for env in s.env_names}
    for name, old_setting in before.items():
        for env in old_setting.env_names:
            if env not in after_names:
                needs.append(Need(f"setting {env} removed or renamed", env))
        new_setting = after.get(name)
        if new_setting is not None and new_setting.default != old_setting.default:
            env = new_setting.env_names[0]
            needs.append(Need(f"default of {env} changed: {old_setting.default} -> {new_setting.default}", env))
    for name, new_setting in after.items():
        if name not in before and new_setting.required:
            env = new_setting.env_names[0]
            needs.append(Need(f"new setting {env} with no default", env))
    for env in sorted(after_required - before_required):
        needs.append(Need(f"{env} is now required at service start (missing_for_service)", env))
    return needs


def missing_mentions(needs: list[Need], notes_added: str) -> list[Need]:
    """The needs whose text the added UPGRADING lines do not name."""
    return [n for n in needs if not re.search(rf"(?<![\w-]){re.escape(n.mention)}(?![\w-])", notes_added)]


def escape_reason(labels: list[str], messages: str) -> str | None:
    if LABEL in labels:
        return f"label {LABEL}"
    m = _TRAILER.search(messages)
    return f"commit trailer Upgrade-Note: none ({m.group('reason').strip()})" if m else None


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout  # noqa: S603, S607


def _show(rev: str, path: str) -> str | None:
    try:
        return _git("show", f"{rev}:{path}")
    except subprocess.CalledProcessError:
        return None


def _release(rev: str) -> tuple[str, set[str]]:
    """The newest v* tag reachable from `rev` and the migration files in it; ("", set()) when there is none."""
    try:
        tag = _git("describe", "--tags", "--abbrev=0", "--match", "v*", rev).strip()
    except subprocess.CalledProcessError:
        # A checkout without tags (a lost tag fetch) must not pass silently as "nothing released".
        print("upgrade notes: no release tag found; released migrations not checked", file=sys.stderr)
        return "", set()
    return tag, set(_git("ls-tree", "-r", "--name-only", tag, "--", MIGRATIONS).splitlines())


def _added_lines(base: str, head: str, path: str) -> str:
    diff = _git("diff", "--unified=0", base, head, "--", path)
    return "\n".join(line[1:] for line in diff.splitlines() if line.startswith("+") and not line.startswith("+++"))


def check(base: str, head: str, labels: list[str]) -> tuple[int, list[str]]:
    """Exit code and the lines to print, for the PR whose diff is base...head."""
    fork = _git("merge-base", base, head).strip()
    rows = [line.split("\t") for line in _git("diff", "--name-status", "-M", fork, head).splitlines() if line]
    changes = [(row[0], row[-1]) for row in rows]
    needs = new_migrations(changes)
    paths = {path for _, path in changes} | {row[1] for row in rows if len(row) == 3}
    if VERSION_FILE in paths:
        needs += version_change(_show(fork, VERSION_FILE), _show(head, VERSION_FILE))
    if CONFIG_FILE in paths:
        needs += settings_change(_show(fork, CONFIG_FILE), _show(head, CONFIG_FILE))
    tag, released = _release(fork)
    if edits := released_migration_edits(rows, released, tag):
        out = ["upgrade notes: this change edits a released migration:"] + [f"  - {e}" for e in edits]
        if reason := escape_reason(labels, _git("log", "--format=%B", f"{fork}..{head}")):
            return 0, [*out, f"ok: skipped by {reason}"]
        out.append(
            "Put the change in a new migration file instead. A note cannot fix this. If it is really safe (for"
            f" example, a fix no deployed database applied), add the PR label {LABEL}, or a commit with the line"
            " `Upgrade-Note: none (reason)`."
        )
        return 1, out
    if not needs:
        return 0, ["upgrade notes: nothing in this change needs one"]
    out = [f"upgrade notes: this change needs a note in {NOTES}:"] + [f"  - {n.reason}" for n in needs]
    missing = missing_mentions(needs, _added_lines(fork, head, NOTES))
    if not missing:
        return 0, [*out, f"ok: the lines added to {NOTES} name each of them"]
    if reason := escape_reason(labels, _git("log", "--format=%B", f"{fork}..{head}")):
        return 0, [*out, f"ok: skipped by {reason}"]
    out.append(f"missing: the lines added to {NOTES} do not name: " + ", ".join(f"`{n.mention}`" for n in missing))
    out.append(
        f"Add them to the next release's section of {NOTES}. If no operator needs a note, add the PR label "
        f"{LABEL}, or a commit with the line `Upgrade-Note: none (reason)` (docs/RELEASES.md, 'Release rules')."
    )
    return 1, out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    p.add_argument("--base", required=True, help="the PR's base commit")
    p.add_argument("--head", required=True, help="the PR's head commit")
    p.add_argument("--labels", default="", help="the PR's labels, comma-separated")
    args = p.parse_args(argv)
    labels = [label.strip() for label in args.labels.split(",") if label.strip()]
    try:
        code, lines = check(args.base, args.head, labels)
    except subprocess.CalledProcessError as exc:
        print(f"upgrade notes: git failed: {exc.stderr.strip() or exc}", file=sys.stderr)
        return 2
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
