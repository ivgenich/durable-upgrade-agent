"""What a yarn v1 bump PR upgrades, read from package.json ranges and yarn.lock, never from the PR title."""

import json

from ddra.security.risk_rules import Bump
from ddra.security.yarn_bumps import bumps_from_yarn

HEAD = "# yarn lockfile v1\n\n\n"


def lock(*items: tuple[str, str]) -> bytes:
    body = "".join(f'{key}:\n  version "{version}"\n\n' for key, version in items)
    return (HEAD + body).encode()


def pkg(**deps: str) -> bytes:
    return json.dumps({"dependencies": deps}).encode()


def test_direct_dependency_uses_the_locked_versions() -> None:
    base = lock(("js-yaml@^3.14.0", "3.14.1"), ("argparse@^1.0.7", "1.0.10"))
    head = lock(("js-yaml@^4.1.0", "4.1.0"), ("argparse@^2.0.1", "2.0.1"))
    found = bumps_from_yarn(base, head, [(pkg(**{"js-yaml": "^3.14.0"}), pkg(**{"js-yaml": "^4.1.0"}))])
    assert found == [Bump("js-yaml", "3.14.1", "4.1.0")]  # the transitive argparse does not come first


def test_falls_back_to_the_declared_range() -> None:
    assert bumps_from_yarn(lock(), lock(), [(pkg(a="^1.0.0"), pkg(a="^2.0.0"))]) == [Bump("a", "1.0.0", "2.0.0")]


def test_transitive_only_bump_when_one_version_is_locked() -> None:
    base = lock(("minimist@^1.2.0", "1.2.5"), ("x@^1", "1.0.0"), ("x@^2", "2.0.0"))
    head = lock(("minimist@^1.2.0", "1.2.8"), ("x@^1", "1.0.1"), ("x@^2", "2.0.0"))
    assert bumps_from_yarn(base, head, [(pkg(), pkg())]) == [Bump("minimist", "1.2.5", "1.2.8")]


def test_unreadable_input_gives_no_bumps() -> None:
    assert bumps_from_yarn(b"foo@1\n", b"", [(b"not json", b"[]")]) == []


def test_a_workspace_package_bump_counts_as_direct() -> None:
    base = lock(("ajv@^6.10.0", "6.12.6"), ("ajv@^7.0.0", "7.0.0"))
    head = lock(("ajv@^6.10.0", "6.12.6"), ("ajv@^8.0.0", "8.0.0"))  # two versions locked: not a transitive bump
    root = (pkg(), pkg())
    workspace = (pkg(ajv="^7.0.0"), pkg(ajv="^8.0.0"))
    assert bumps_from_yarn(base, head, [root]) == []
    assert bumps_from_yarn(base, head, [root, workspace]) == [Bump("ajv", "7.0.0", "8.0.0")]
