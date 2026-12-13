"""Item: the proposal step diffs against the head tree, and its parameter says so."""

import inspect

from ddra.workflows.github_steps import post_proposal_step


def test_post_proposal_step_takes_the_head_dir() -> None:
    params = list(inspect.signature(post_proposal_step).parameters)
    assert "head_dir" in params
    assert "base_dir" not in params
