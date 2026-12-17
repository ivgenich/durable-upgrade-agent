"""Every yarn cache entry must be a package yarn.lock pins (URL and version); anything fetched outside it fails."""

import json

from ddra.sandbox.yarn_fetched import check
from ddra.security.yarn_lock import parse

URL = "https://registry.yarnpkg.com/p/-/p-1.0.0.tgz#0123456789abcdef0123456789abcdef01234567"
LOCK = parse(f'# yarn lockfile v1\n\np@^1.0.0:\n  version "1.0.0"\n  resolved "{URL}"\n  integrity sha512-x\n'.encode())


def meta(url: object, version: object) -> bytes:
    return json.dumps({"remote": {"resolved": url}, "manifest": {"name": "p", "version": version}}).encode()


def test_pinned_entries_pass() -> None:
    assert check(LOCK, [("npm-p-1.0.0-0123-integrity", meta(URL, "1.0.0"))]) is None
    assert check(LOCK, []) is None  # an empty cache fetched nothing


def test_a_url_or_version_the_lock_does_not_have_fails() -> None:
    live = check(LOCK, [("e", meta("http://127.0.0.1:8080/q-1.2.0.tgz#undefined", "1.2.0"))])
    assert live is not None
    assert "q-1.2.0.tgz" in live
    assert check(LOCK, [("e", meta(URL, "1.0.1"))]) is not None
    assert check(LOCK, [("e", meta(URL.split("#")[0], "1.0.0"))]) is not None  # not the lock's exact URL


def test_an_entry_without_readable_metadata_fails() -> None:
    for data in (b"", b"{not json", json.dumps({"remote": {}}).encode(), meta(None, "1.0.0"), meta(URL, 1)):
        assert check(LOCK, [("e", data)]) is not None
