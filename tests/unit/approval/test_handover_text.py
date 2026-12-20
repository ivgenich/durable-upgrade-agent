"""The hand-over comment: our own text, the reason's next step, the patch folded away as not pushed, no approve line."""

from ddra.approval import handover
from ddra.approval.next_steps import NEXT_STEP
from ddra.verification import outcomes
from ddra.workflows import outcome_steps

RUN = "ddra:v1:ivgenich/ddra-scratch-python:1:4f2c0e1d9b8a7c6d5e4f3a2b1c0d9e8f7a6b5c4d"
DIFF = (
    "diff --git a/ext/versions.py b/ext/versions.py\n--- a/ext/versions.py\n+++ b/ext/versions.py\n"
    "@@ -1 +1 @@\n-a\n+b\n"
)


def test_it_starts_with_its_marker_and_states_the_ending() -> None:
    body = handover.render(RUN, "NEEDS_HUMAN", "empty_catch_added", DIFF)
    assert body.startswith(f"<!-- ddra:handover run={RUN} -->\n")
    assert "### ddra: handed over to a human (NEEDS_HUMAN)" in body
    assert "Reason: `empty_catch_added`" in body
    assert f"Next step: {NEXT_STEP['empty_catch_added']}" in body
    assert "will not push anything" in body


def test_its_marker_names_the_run_instance() -> None:
    body = handover.render(RUN, "NEEDS_HUMAN", "empty_catch_added", DIFF, instance="a1b2c3d4")
    assert body.startswith(f"<!-- ddra:handover run={RUN} instance=a1b2c3d4 -->\n")


def test_it_is_not_a_proposal() -> None:
    body = handover.render(RUN, "NEEDS_HUMAN", "empty_catch_added", DIFF)
    assert "/ddra approve" not in body
    assert "patch_sha256" not in body
    assert "ddra:proposal" not in body


def test_the_patch_is_folded_away_fenced_and_marked_not_pushed() -> None:
    body = handover.render(RUN, "NEEDS_HUMAN", "empty_catch_added", DIFF)
    assert f"<details>\n<summary>{handover.NOT_PUSHED}</summary>\n\n```diff\n" in body
    assert "not pushed: ddra will not push this; review it yourself" in handover.NOT_PUSHED
    assert body.index("```diff") < body.index("+b") < body.rindex("```") < body.index("</details>")


def test_repo_text_in_the_diff_cannot_leave_the_fence_or_the_fold() -> None:
    hostile = DIFF + "+````\n+</details>\n+@everyone <script>x</script>\n"
    body = handover.render(RUN, "NEEDS_HUMAN", "still_failing", hostile)
    fence = "`````"  # longer than the diff's longest backtick run
    assert f"{fence}diff\n" in body
    assert body.rindex("</details>") > body.rindex(fence)  # our own closing tag comes after the fence closes
    assert body.count("</details>") == 2  # ours, and the repo's literal one inside the fence


def test_no_patch_no_fold_and_a_lost_checkout_says_so() -> None:
    without = handover.render(RUN, "NEEDS_HUMAN", "tests_pass_in_sandbox")
    assert "<details>" not in without
    assert handover.NO_DIFF not in without
    lost = handover.render(RUN, "NEEDS_HUMAN", "still_failing", "")
    assert "<details>" not in lost
    assert handover.NO_DIFF in lost


def test_the_script_runner_notice_is_shown_only_when_given() -> None:
    body = handover.render(RUN, "NEEDS_HUMAN", "still_failing", DIFF, outcomes.SCRIPT_RUNNER_NOTICE)
    assert f"**Note:** {outcomes.SCRIPT_RUNNER_NOTICE}" in body
    assert "**Note:**" not in handover.render(RUN, "NEEDS_HUMAN", "still_failing", DIFF)


def test_state_and_reason_are_filtered_to_code_characters() -> None:
    body = handover.render("ddra:v1:o/r:1:h --> <b>", "FAILED`<i>`", "x`<script>` @everyone")
    assert "<script>" not in body
    assert "@everyone" not in body
    assert "<i>" not in body
    assert body.splitlines()[0].count(">") == 1
    assert "ddra hit an error and stopped" in handover.render(RUN, "FAILED", "internal_error:KeyError")


def test_a_huge_patch_still_fits_one_comment() -> None:
    body = handover.render(RUN, "NEEDS_HUMAN", "patch_too_large", DIFF + "+x\n" * 100_000, "n" * 300)
    assert len(body) <= outcome_steps.COMMENT_MAX_CHARS
    assert body.rstrip().endswith("</details>")


def test_the_docker_ending_also_covers_a_used_up_network_pool() -> None:
    """docker_unavailable also ends a run whose installs found no free Docker network (durable_retry.sandbox):
    "start Docker" alone would send the maintainer the wrong way."""
    text = NEXT_STEP["docker_unavailable"]
    assert "no free network" in text
    assert "start Docker" not in text
