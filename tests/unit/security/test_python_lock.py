"""uv.lock and requirements preflight: only PyPI, only hashed files, no builds (security.python_lock)."""

import pytest

from ddra.security.python_lock import check_requirements, check_uv_lock
from ddra.security.reasons import Reason

H1, H2 = "sha256:" + "1" * 64, "sha256:" + "2" * 64
FILES = "https://files.pythonhosted.org/packages/ab/cd/"


def lock(*entries: str) -> bytes:
    return ("version = 1\nrevision = 3\n" + "".join(entries)).encode()


def pkg(
    name: str,
    version: str,
    *,
    source: str = '{ registry = "https://pypi.org/simple" }',
    wheels: str | None = None,
    sdist: str | None = None,
) -> str:
    wheel_url = f"{FILES}{name}-{version}-py3-none-any.whl"
    wheels = wheels if wheels is not None else f'[{{ url = "{wheel_url}", hash = "{H1}", size = 1 }}]'
    text = f'\n[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {source}\n'
    if sdist is not None:
        text += f"sdist = {sdist}\n"
    return text + f"wheels = {wheels}\n"


ROOT = (
    '\n[[package]]\nname = "app"\nversion = "0.1.0"\nsource = { virtual = "." }\ndependencies = [{ name = "httpx" }]\n'
)
BASE = lock(ROOT, pkg("httpx", "0.27.0"), pkg("idna", "3.7"))


def codes(head: bytes) -> list[Reason]:
    return [f.code for f in check_uv_lock(BASE, head)]


def test_a_registry_bump_with_hashed_wheels_is_clean() -> None:
    root = ROOT.replace("0.1.0", "0.1.0")
    assert codes(lock(root, pkg("httpx", "0.28.1"), pkg("idna", "3.7"))) == []


def test_unchanged_entries_are_not_rechecked() -> None:
    odd = pkg("legacy", "1.0", source='{ git = "https://github.com/x/legacy?rev=1#abc" }')
    base = lock(ROOT, pkg("httpx", "0.27.0"), odd)
    assert check_uv_lock(base, lock(ROOT, pkg("httpx", "0.28.1"), odd)) == []


@pytest.mark.parametrize(
    "source",
    [
        '{ git = "https://github.com/encode/httpx?rev=1#abc" }',
        '{ url = "https://evil.test/httpx-0.28.1-py3-none-any.whl" }',
        '{ path = "vendor/httpx-0.28.1-py3-none-any.whl" }',
        '{ editable = "../httpx" }',
        '{ directory = "libs/httpx" }',
        '{ registry = "https://pypi.evil.test/simple" }',
        '{ virtual = "libs/httpx" }',
    ],
)
def test_non_registry_sources_go_to_a_human(source: str) -> None:
    assert Reason.NON_REGISTRY_RESOLVED in codes(lock(ROOT, pkg("httpx", "0.28.1", source=source), pkg("idna", "3.7")))


def test_a_file_off_files_pythonhosted_goes_to_a_human() -> None:
    wheels = f'[{{ url = "https://evil.test/packages/httpx-0.28.1-py3-none-any.whl", hash = "{H2}" }}]'
    assert codes(lock(ROOT, pkg("httpx", "0.28.1", wheels=wheels), pkg("idna", "3.7"))) == [
        Reason.NON_REGISTRY_RESOLVED
    ]


@pytest.mark.parametrize("digest", ["", "md5:abc", "sha256:XYZ", "sha512:" + "1" * 128])
def test_a_file_without_a_sha256_is_missing_integrity(digest: str) -> None:
    wheels = f'[{{ url = "{FILES}httpx-0.28.1-py3-none-any.whl", hash = "{digest}" }}]'
    assert codes(lock(ROOT, pkg("httpx", "0.28.1", wheels=wheels), pkg("idna", "3.7"))) == [Reason.MISSING_INTEGRITY]


def test_a_changed_package_with_only_an_sdist_needs_a_build() -> None:
    sdist = f'{{ url = "{FILES}httpx-0.28.1.tar.gz", hash = "{H2}" }}'
    found = codes(lock(ROOT, pkg("httpx", "0.28.1", wheels="[]", sdist=sdist), pkg("idna", "3.7")))
    assert found == [Reason.NEEDS_BUILD]


def test_a_malformed_head_lock_is_a_finding() -> None:
    assert codes(b"[[package]\n") == [Reason.LOCKFILE_MALFORMED]


def req_codes(base: str, head: str) -> list[Reason]:
    return [f.code for f in check_requirements("requirements.txt", base, head)]


HASH = " --hash=sha256:" + "a" * 64


def test_a_hashed_pin_bump_is_clean() -> None:
    assert req_codes("httpx==0.27.0" + HASH + "\n", "httpx==0.28.1" + HASH + "\n") == []


def test_a_pin_bump_without_a_hash_is_missing_integrity() -> None:
    assert req_codes("httpx==0.27.0\n", "httpx==0.28.1\n") == [Reason.MISSING_INTEGRITY]


@pytest.mark.parametrize(
    "line",
    [
        "-e git+https://github.com/encode/httpx#egg=httpx",
        "--index-url https://pypi.evil.test/simple",
        "--extra-index-url=https://pypi.evil.test/simple",
        "-f https://evil.test/wheels/",
        "--find-links ./wheels",
        "--trusted-host evil.test",
        "httpx @ https://evil.test/httpx-0.28.1-py3-none-any.whl" + HASH,
        "./vendor/httpx-0.28.1-py3-none-any.whl" + HASH,
        "-r ../other/requirements.txt",
    ],
)
def test_new_source_lines_go_to_a_human(line: str) -> None:
    assert Reason.NON_REGISTRY_RESOLVED in req_codes("httpx==0.27.0" + HASH + "\n", line + "\n")


def test_including_a_root_requirements_file_is_fine() -> None:
    assert req_codes("", "-r requirements-base.txt\n-c constraints.txt\n") == []


def test_a_new_range_is_unpinned() -> None:
    assert Reason.REQUIREMENTS_UNPINNED in req_codes("", "httpx>=0.28" + HASH + "\n")
