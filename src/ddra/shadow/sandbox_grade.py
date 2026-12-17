"""Grade a stored shadow patch the way docs/EVALUATION.md grades a mined real case, at $0 (no model).

The case is built by the mined-case builder (bench.real.mined.build): repo/ is the frozen head, hidden/ the test files
the human fix changed (at the fix commit), the reference the fix's source files. Then bench.real.validate runs twice
in the sandbox, each with its own install on head:

  human   the gradeable rule of a mined case: head + hidden tests fail, head + human fix + hidden tests pass
  patch   the same checks with our stored patch in place of the human fix: its "fixed" check is the grade

Nothing here calls a model or re-runs the repair: the patch is the bytes the repair stored, checked by sha256.
"""

import dataclasses
import hashlib
import json
from pathlib import Path, PurePosixPath

from ddra.bench.ablation.recheck import NotEvaluableError, apply_unified
from ddra.bench.real.case import RealCase
from ddra.bench.real.diffs import safe_rel
from ddra.bench.real.manifest import Entry
from ddra.bench.real.mined import node_image, repo_screen
from ddra.bench.real.mined.build import build_mined
from ddra.bench.real.mined.entry import TEST_CMD
from ddra.bench.real.validate import Validation
from ddra.core import text_lines

PATCHES = Path("results/shadow/patches")
PROVISIONAL_IMAGE = node_image.PINNED[20]  # replaced by the repo's own node version once the case is built
# git diff header lines between files; never inside a hunk, where every line starts with " ", "+", "-" or "\".
_GIT_HEADERS = ("diff --git ", "index ", "new file mode ", "old mode ", "new mode ", "similarity ")


class NotGradeableError(Exception):
    """The case cannot be graded; the message is the reason recorded in the ledger."""


def task_id(case_id: str) -> str:
    """owner/repo#12@abcdef123456 -> shadow__owner__repo__12__abcdef123456 (a bench task id)."""
    repo, _, rest = case_id.partition("#")
    pr, _, head = rest.partition("@")
    return "__".join(["shadow", *repo.split("/"), pr, head])


def entry_for(case: dict[str, object], fix_sha: str) -> Entry:
    """The mined-case manifest entry for a shadow case whose human fix is `fix_sha` on the frozen head."""
    return Entry(
        task_id=task_id(str(case["case_id"])),
        source="mined",
        package=str(case["package"]),
        old_version=str(case["from_version"]),
        new_version=str(case["to_version"]),
        image=PROVISIONAL_IMAGE,
        package_manager="yarn" if case["ecosystem"] == "yarn" else "npm",
        license=str(case.get("licence") or ""),
        set="trigger",  # discovery only records PRs whose checks failed on head
        repo_url=f"https://github.com/{case['repo']}",
        pr=int(str(case["pr"])),
        parent_sha=str(case["base_sha"]),
        bump_sha=str(case["head_sha"]),
        fix_sha=fix_sha,
        test_cmd=TEST_CMD,
    )


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8", errors="replace") if path.is_file() and not path.is_symlink() else None


def choose_image(case: RealCase, src: Path) -> str:
    """The pinned node image, by the miner's rule over the built files: .nvmrc / .node-version, then the CI
    workflows' node-version, then engines.node."""
    nvmrc = _read(case.repo_dir / ".nvmrc") or _read(src / ".nvmrc") or _read(src / ".node-version")
    workflows = sorted((src / ".github" / "workflows").glob("*.y*ml")) if (src / ".github").is_dir() else []
    majors = [m for w in workflows if (text := _read(w)) and (m := node_image.from_ci(text)) is not None]
    engines = repo_screen.engines_node(_read(case.repo_dir / "package.json") or "")
    major, _ = node_image.choose(nvmrc, max(majors) if majors else None, engines)
    image = node_image.image_for(major)
    if image is None:
        raise NotGradeableError(f"node {major}: no pinned image")
    return image


def build(case: dict[str, object], fix_sha: str, root: Path) -> RealCase:
    """Fetch base, head and fix (git only, nothing runs) and lay out repo/, hidden/ and the reference."""
    entry = entry_for(case, fix_sha)
    built = build_mined(entry, root=root)
    return dataclasses.replace(built, image=choose_image(built, root / entry.task_id / "src"))


def patch_file(repo_root: Path, patch_path: str) -> Path:
    """The stored patch, which must sit under results/shadow/patches/ (given from the repo root or from there)."""
    patches = (repo_root / PATCHES).resolve()
    rel = PurePosixPath(patch_path)
    target = (repo_root / rel if rel.parts[: len(PATCHES.parts)] == PATCHES.parts else patches / rel).resolve()
    if not target.is_relative_to(patches) or not target.is_file():
        raise NotGradeableError(f"stored patch not found under {PATCHES}: {patch_path}")
    return target


def load_patch(path: Path, sha256: str | None, repo_dir: Path) -> dict[str, str]:
    """The stored patch as {project path: new content}. A JSON object of path -> content, or a unified diff against
    the frozen head (bench.fingerprint.unified's form; git headers allowed)."""
    data = path.read_bytes()
    if sha256 is not None and hashlib.sha256(data).hexdigest() != sha256:
        raise NotGradeableError("stored patch does not match its recorded sha256")
    text = data.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in parsed.items()):
        files = parsed
    else:
        diff = "".join(line for line in text_lines.keepends(text) if not line.startswith(_GIT_HEADERS))
        names = [ln[6:].strip() for ln in diff.split("\n") if ln.startswith("+++ b/")]
        if any(ln.startswith("+++ /dev/null") for ln in diff.split("\n")):
            raise NotGradeableError("stored patch deletes a file")
        if bad := [n for n in names if not safe_rel(n)]:
            raise NotGradeableError(f"stored patch names unsafe paths: {bad[:3]}")
        base = {n: (repo_dir / n).read_bytes() for n in names if (repo_dir / n).is_file()}
        try:
            files = {p: b.decode("utf-8") for p, b in apply_unified(base, diff).items()}
        except (NotEvaluableError, KeyError, UnicodeDecodeError) as exc:
            raise NotGradeableError(f"stored patch does not apply to the frozen head: {exc}"[:300]) from exc
    if bad := [p for p in files if not safe_rel(p)]:
        raise NotGradeableError(f"stored patch names unsafe paths: {bad[:3]}")
    if not files:
        raise NotGradeableError("stored patch changes no file")
    return files


def step_passed(v: Validation) -> bool | None:
    """The `fixed` check of our patch's validation: True pass, False fail, None not run. A patch that passes once and
    fails on a repeat (flaky) is False: the human fix already passed the same checks every time on this case."""
    if v.fixed is None:
        return None
    if any(p.startswith("flaky: fixed") for p in v.problems):
        return False
    return v.fixed.exit_code == 0 and not v.fixed.timed_out


def with_patch(case: RealCase, patch: dict[str, str]) -> RealCase:
    """The same case with our patch where the human fix was: validate() applies it through the write allowlist."""
    return dataclasses.replace(case, reference=patch)


def evidence(v: Validation, *, ours: bool = False) -> dict[str, object]:
    """A validation without the test output tails (upstream text stays out of committed files). For our patch's
    validation, validate()'s "human fix" wording names the patch it actually ran."""
    out = v.as_dict()
    if ours:
        out["problems"] = [p.replace("human fix", "our patch") for p in v.problems]
    for key in ("install", "visible", "head", "fixed"):
        if isinstance(step := out.get(key), dict):
            step.pop("tail", None)
    return out
