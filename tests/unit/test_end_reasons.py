"""The reason label of ddra_runs_ended_by_reason_24h is always one of a fixed set (app/end_reasons.py)."""

import re
from pathlib import Path

import pytest

from ddra.app.end_reasons import LABELS, label
from ddra.core.outage_reasons import OUTAGE_REASONS
from ddra.core.reasons import Reason
from ddra.workflows import pr_workflow


@pytest.mark.parametrize(
    ("reason", "want"),
    [
        (None, "none"),
        ("", "none"),
        ("ci_failed", "ci_failed"),
        ("agent_budget", "agent_budget"),
        ("agent_something_new", "agent_other"),
        ("internal_error:KeyError", "internal_error"),
        ("internal_error:acme/widget token=x", "internal_error"),
        ("internal_error_after_push", "internal_error_after_push"),
        ('acme/widget"} 1\nfake', "other"),
        ("CI_FAILED", "other"),
        ("none", "other"),
        ("other", "other"),
    ],
)
def test_a_reason_becomes_one_fixed_label(reason: str | None, want: str) -> None:
    assert label(reason) == want
    assert label(reason) in LABELS


def test_every_reason_of_our_own_lists_keeps_its_name() -> None:
    for reason in [*OUTAGE_REASONS, *map(str, Reason)]:
        assert label(reason) == reason


def test_every_literal_ending_of_the_workflow_keeps_its_name() -> None:
    source = Path(str(pr_workflow.__file__)).read_text()
    endings = set(re.findall(r'(?:_end|_superseded)\([^"\n\[]*"(\w+)"', source))
    assert len(endings) > 20
    assert {e for e in endings if label(e) != e} == set()


def test_the_labels_are_plain_words() -> None:
    assert all(re.fullmatch(r"[a-z_]+", name) for name in LABELS)
    assert len(set(LABELS)) == len(LABELS)
