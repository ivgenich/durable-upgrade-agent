"""ecosystems.python.runner_args: each valued option needs a value it can only read as a value."""

import pytest

from ddra.ecosystems.python import runner_args


@pytest.mark.parametrize("opt", ["-k", "-m"])
@pytest.mark.parametrize(
    "value",
    [
        None,  # missing
        "-p",  # pytest would read another option, not an expression (fourth checker)
        "--rootdir=/",
        "a\nb",
        "x" * 201,
        "",
    ],
)
def test_a_pytest_selector_without_a_plain_value_is_refused(opt: str, value: str | None) -> None:
    args = ["-q", opt] + ([] if value is None else [value])
    assert runner_args.pytest_problem(args) is not None


@pytest.mark.parametrize("args", [["-k", "not slow"], ["-m", "unit and not db"], ["-k", "a-b"], ["-k", "x" * 200]])
def test_a_plain_pytest_selector_is_accepted(args: list[str]) -> None:
    assert runner_args.pytest_problem(args) is None


@pytest.mark.parametrize("value", ["-p", "--locals", "a\nb", ""])
def test_a_unittest_k_value_must_be_plain(value: str) -> None:
    assert runner_args.unittest_problem(["-k", value]) is not None
    assert runner_args.unittest_problem(["-k", "nightly"]) is None
