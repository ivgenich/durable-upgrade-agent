"""RA-03: a proposal with a large diff and long warning paths stays within GitHub's comment limit. The warning list
is shortened with a count of what is not shown; the hash and the approve line always stay."""

import hashlib

from ddra.approval.proposal import COMMENT_MAX_CHARS, HASH_PREFIX_MIN, marker, post_once, render
from ddra.core.diff import unified_diff
from tests.unit.approval.conftest import BOT, INSTANCE, REPO, World
from tests.unit.approval.conftest import world as world  # the fake GitHub, which refuses a body over the limit

RUN = "ddra:v1:acme/widget:1:" + "a" * 40


def _big_diff() -> tuple[str, str]:
    """One changed file of about 55,000 diff characters (the review's shape), and the patch's own hash."""
    base = {"src/big.js": "".join(f"const v{j} = lib.safeLoad('{'x' * 250}');\n" for j in range(100)).encode()}
    patch = {p: b.replace(b"safeLoad", b"load") for p, b in base.items()}
    sha = hashlib.sha256(repr(sorted(patch.items())).encode()).hexdigest()
    return unified_diff(base, patch), sha


def _warnings(n: int, path_len: int) -> list[dict[str, object]]:
    out: list[dict[str, object]] = []
    for code in ("untouched_importer", "expected_value_changed"):
        for i in range(n):
            stem = f"packages/{code}/f{i:02d}/"
            out.append({"code": code, "path": stem + "d" * (path_len - len(stem) - 3) + ".js", "lines": [1, 2]})
    return out


def _check(body: str, sha: str) -> None:
    assert len(body) <= COMMENT_MAX_CHARS
    assert body.startswith(marker(RUN, sha))
    assert f"`patch_sha256`: `{sha}`" in body
    assert f"    /ddra approve {sha[:HASH_PREFIX_MIN]}" in body.splitlines()
    assert "#### Patch (exactly what would be pushed)" in body


def test_long_warning_paths_are_cut_with_a_count_and_the_body_fits() -> None:
    diff, sha = _big_diff()
    assert len(diff) > 50_000
    body = render(RUN, sha, diff, warnings=_warnings(10, 1_000))
    _check(body, sha)
    assert "more warnings not shown" in body
    shown = sum(1 for line in body.splitlines() if line.startswith("> - `"))
    hidden = sum(int(line.split()[2]) for line in body.splitlines() if "more warnings not shown" in line)
    assert shown + hidden == 20  # every warning is either listed or counted


def test_with_a_summary_too_the_body_fits() -> None:
    diff, sha = _big_diff()
    body = render(RUN, sha, diff, summary="s" * 1_500, warnings=_warnings(10, 1_000))
    _check(body, sha)


def test_warnings_that_fit_are_unchanged() -> None:
    diff, sha = _big_diff()
    body = render(RUN, sha, diff, warnings=_warnings(2, 60))
    _check(body, sha)
    assert "not shown" not in body


def test_the_fake_github_accepts_the_fitted_body(world: World) -> None:
    diff, sha = _big_diff()
    body = render(RUN, sha, diff, summary="done", warnings=_warnings(10, 1_000), instance=INSTANCE)
    assert len(body) <= COMMENT_MAX_CHARS
    cid = post_once(world.gh, REPO, 1, RUN, sha, body, author=BOT, instance=INSTANCE)
    [posted] = [c for c in world.fake.repo(REPO).comments[1] if c.id == cid]
    assert posted.body == body
