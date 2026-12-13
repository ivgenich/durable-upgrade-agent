from ddra.approval.diff import full_diff
from ddra.approval.proposal import render
from ddra.approval.summary_scope import diff_paths, note, unmentioned

DIFF = full_diff({"src/auth.js": b"a\n", "src/title.js": b"b\n"}, {"src/auth.js": b"x\n", "src/title.js": b"y\n"})


def test_diff_paths_reads_the_headers() -> None:
    assert diff_paths(DIFF) == ["src/auth.js", "src/title.js"]


def test_unmentioned_accepts_a_path_or_a_file_name() -> None:
    assert unmentioned("Changed src/title.js; auth.js too.", ["src/title.js", "src/auth.js"]) == []
    assert unmentioned("Switched src/title.js. No other files changed.", ["src/title.js", "src/auth.js"]) == [
        "src/auth.js"
    ]


def test_note_is_empty_without_a_summary_or_a_mismatch() -> None:
    assert note("", DIFF) == ""
    assert note("Edited src/auth.js and src/title.js.", DIFF) == ""
    assert note("Only src/title.js.", DIFF).endswith("changed but not named in this summary: src/auth.js")


def test_proposal_shows_the_mismatch_inside_the_summary_fence() -> None:
    body = render("run", "a" * 64, DIFF, summary="Only src/title.js.\u202e")
    summary_part = body.split("#### The agent's own summary", 1)[1]
    fenced = summary_part.split("```text\n", 1)[1].split("\n```", 1)[0]
    assert "[ddra, not the model] changed but not named in this summary: src/auth.js" in fenced
    assert "\\u202e" in fenced  # escaped like the rest


def test_proposal_without_mismatch_has_no_note() -> None:
    assert "not named" not in render("run", "a" * 64, DIFF, summary="Edited auth.js and title.js.")
