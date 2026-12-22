"""Whether a CI job's name says it runs tests, for Python repositories (yield_screens.is_test_job knows npm's words)."""

import re

from ddra.bench.real.mined import yield_screens

_TEST = frozenset({"pytest", "tox", "nox", "unittest", "unittests", "py", "python"})
_LINTERS = frozenset({"ruff", "mypy", "pyright", "basedpyright", "ty", "black", "flake8", "isort", "pylint", "bandit"})
_NOT_TEST = _LINTERS | {"precommit", "docs", "doc", "mkdocs", "sphinx", "readthedocs", "codespell", "typing"}


def is_test_job(name: str) -> bool | None:
    """True for a test job (or a Python-version matrix job), False for a lint, format, type or docs job, else None."""
    known = yield_screens.is_test_job(name)
    if known:
        return True
    words = set(re.split(r"[^a-z0-9]+", name.casefold().replace("pre-commit", "precommit")))
    if words & _NOT_TEST or known is False:
        return False
    return True if words & _TEST else None
