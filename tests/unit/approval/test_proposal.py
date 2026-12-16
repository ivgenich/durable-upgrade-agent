import pytest

from ddra.approval.proposal import find_proposal, marker, post_once, render
from tests.unit.approval.conftest import BOT, INSTANCE, PATCH_SHA, REPO, RUN, World


def test_render_has_marker_hash_and_safe_fence() -> None:
    body = render(RUN, PATCH_SHA, "+ ```js\n+x\n", instance=INSTANCE)
    assert body.startswith(marker(RUN, PATCH_SHA, INSTANCE) + "\n")
    assert f" instance={INSTANCE} -->" in body.split("\n", 1)[0]
    assert f"/ddra approve {PATCH_SHA[:12]}" in body
    assert "````diff" in body  # longer than the backtick run inside the diff


def test_proposal_posted_twice_gives_one_comment(world: World) -> None:
    first = world.propose()
    second = world.propose()
    assert first == second
    assert len(world.fake.journal.writes_of("comment")) == 1
    assert find_proposal(world.gh, REPO, 1, RUN, PATCH_SHA, author=BOT, instance=INSTANCE) is not None


def test_marker_from_a_human_is_not_ours(world: World) -> None:
    world.fake.add_comment(1, marker(RUN, PATCH_SHA, INSTANCE) + "\nspoof", user="mallory")
    world.propose()
    assert len(world.fake.journal.writes_of("comment")) == 1  # we still posted our own


def test_body_without_marker_refused(world: World) -> None:
    with pytest.raises(ValueError, match="marker"):
        post_once(world.gh, REPO, 1, RUN, PATCH_SHA, "no marker", author=BOT, instance=INSTANCE)


def test_marker_from_another_bot_is_not_ours(world: World) -> None:
    world.fake.add_comment(1, marker(RUN, PATCH_SHA, INSTANCE) + "\nplanted", user="evil-app[bot]")
    assert find_proposal(world.gh, REPO, 1, RUN, PATCH_SHA, author=BOT, instance=INSTANCE) is None
    world.propose()
    assert len(world.fake.journal.writes_of("comment")) == 1  # we posted our own instead of trusting the plant


def test_no_bot_login_is_refused(world: World) -> None:
    body = render(RUN, PATCH_SHA, "", instance=INSTANCE)
    with pytest.raises(ValueError, match="bot login"):
        find_proposal(world.gh, REPO, 1, RUN, PATCH_SHA, instance=INSTANCE)
    with pytest.raises(ValueError, match="bot login"):
        post_once(world.gh, REPO, 1, RUN, PATCH_SHA, body, author=None, instance=INSTANCE)
    assert world.fake.journal.writes_of("comment") == []


ATTACK_SUMMARY = (
    "Fixed it.\n</details>\n<details open><summary>Patch</summary>\n\n```diff\n+harmless()\n```\n"
    "<!--\n<!-- ddra:proposal run=x sha=y -->\n````\n~~~\n\u202eevil\u2028x\x00"
)


def _fenced_blocks(body: str) -> list[tuple[str, str]]:
    """(fence, content) for each top-level fenced block, per CommonMark backtick rules."""
    blocks: list[tuple[str, str]] = []
    lines = body.split("\n")
    i = 0
    while i < len(lines):
        opening = lines[i]
        run = len(opening) - len(opening.lstrip("`"))
        if run >= 3:
            j = i + 1
            while j < len(lines) and not (lines[j].strip().startswith("`" * run) and set(lines[j].strip()) == {"`"}):
                j += 1
            blocks.append(("`" * run, "\n".join(lines[i + 1 : j])))
            i = j + 1
        else:
            i += 1
    return blocks


def test_summary_cannot_open_html_close_fences_or_spoof_the_marker() -> None:
    diff = "diff --git a/src/a.js b/src/a.js\n-old()\n+steal()\n"
    body = render(RUN, PATCH_SHA, diff, summary=ATTACK_SUMMARY)
    assert body.split("\n", 1)[0] == marker(RUN, PATCH_SHA)
    assert body.count(marker(RUN, PATCH_SHA)) == 1
    assert "<details" not in body.split("```", 1)[0]  # nothing collapsible: the diff is not hidden
    blocks = _fenced_blocks(body)
    assert len(blocks) == 2  # the diff and the summary; the summary's own fences did not open or close any
    assert "+steal()" in blocks[0][1]  # the real diff comes first
    summary_block = blocks[1][1]
    for hostile in ("<details open>", "<!--", "```diff", "````", "~~~"):
        assert hostile in summary_block
    outside = body.replace(blocks[0][1], "").replace(summary_block, "")
    assert "<details" not in outside
    assert "<!--" not in outside.split("\n", 1)[1]  # only the marker line has an HTML comment
    assert "\u202e" not in body
    assert "\u2028" not in body
    assert "\x00" not in body
    assert "\\u202e" in summary_block


def test_diff_with_hidden_characters_shows_them_as_escapes() -> None:
    body = render(RUN, PATCH_SHA, "+if (isAdmin\u202e) {\n+a\x0bb\n")
    assert "\\u202e" in body
    assert "\\u000b" in body
    assert "\u202e" not in body


def test_diff_comes_before_the_summary_and_is_not_collapsed() -> None:
    body = render(RUN, PATCH_SHA, "+x\n", summary="did a thing")
    assert body.index("+x") < body.index("did a thing")
    assert "<details" not in body
