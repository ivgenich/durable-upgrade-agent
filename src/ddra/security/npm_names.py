"""Validation of npm package names and versions that come from untrusted text (PR titles, lockfiles).

Names follow npm's rules for new packages (validate-npm-package-name), with upper case allowed for old packages:
at most 214 characters, an optional `@scope/`, URL-safe characters only, not starting with `.` or `_`.
Versions are semver, optionally with a leading `v`; a PR title may give only `1` or `1.2`.
"""

import re

MAX_NAME_LEN = 214
_PART = r"[A-Za-z0-9~-][A-Za-z0-9._~-]*"
_NAME = re.compile(rf"(?:@{_PART}/)?{_PART}")
_VERSION = re.compile(
    r"v?(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){0,2}"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)
_MAX_VERSION_LEN = 128


def valid_name(name: str) -> bool:
    return (
        len(name) <= MAX_NAME_LEN
        and _NAME.fullmatch(name) is not None
        and name.casefold()
        not in {
            "node_modules",
            "favicon.ico",
        }
    )


def valid_version(version: str) -> bool:
    return len(version) <= _MAX_VERSION_LEN and _VERSION.fullmatch(version) is not None
