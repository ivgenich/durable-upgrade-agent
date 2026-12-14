"""The small semver subset declared_deps uses to tell a linked workspace package from a registry fetch."""

import pytest

from ddra.security.semver_range import satisfies


@pytest.mark.parametrize(
    ("version", "spec", "expected"),
    [
        ("2.12.3", "^2.10.0", True),
        ("3.0.0", "^2.10.0", False),
        ("0.2.5", "^0.2.1", True),
        ("0.3.0", "^0.2.1", False),
        ("1.2.9", "~1.2.3", True),
        ("1.3.0", "~1.2.3", False),
        ("1.0.0", "1.0.0", True),
        ("1.0.1", "=1.0.0", False),
        ("1.5.0", "1.x", True),
        ("2.0.0", "1", False),
        ("4.0.0", "*", True),
        ("4.0.0", "", True),
        ("1.5.0", ">=1.0.0 <2.0.0", True),
        ("2.0.0", ">=1.0.0 <2.0.0", False),
        ("1.5.0", "1.0.0 - 1.9.0", True),
        ("3.1.0", "^1.0.0 || ^3.0.0", True),
        ("1.0.0-beta.1", "^1.0.0", False),
        ("1.0.0-beta.1", "1.0.0-beta.1", True),
    ],
)
def test_satisfies(version: str, spec: str, expected: bool) -> None:
    assert satisfies(version, spec) is expected


@pytest.mark.parametrize(("version", "spec"), [("1.0.0", "latest"), ("x", "^1.0.0"), ("1.0.0", "1.x.3")])
def test_unknown_input_is_none(version: str, spec: str) -> None:
    assert satisfies(version, spec) is None
