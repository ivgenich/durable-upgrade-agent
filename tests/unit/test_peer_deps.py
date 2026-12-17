"""legacy-peer-deps: read from the root .npmrc or a CI workflow, passed to `npm ci`, and nothing else honoured."""

import json
import time
from pathlib import Path
from typing import Any

import pytest

from ddra.core.path_policy import PolicyError
from ddra.sandbox import checks, installers, peer_deps, volumes
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from ddra.sandbox.peer_deps import npmrc_wants_legacy, workflow_wants_legacy
from tests.unit.test_installers import _fake_install

LOCK = json.dumps({"lockfileVersion": 3, "packages": {"": {"name": "w"}}}).encode()


def tree(files: dict[str, bytes], links: dict[str, str] | None = None) -> CanonicalTree:
    return CanonicalTree({p: BaseFile(c, sha256(c), False) for p, c in files.items()}, links or {})


@pytest.mark.parametrize(
    "text",
    [
        b"legacy-peer-deps=true\n",
        b"legacy-peer-deps = true\n",
        b"  legacy-peer-deps\t=\tTRUE  \n",
        b"legacy-peer-deps=True",  # no trailing newline
        b'legacy-peer-deps="true"\n',
        b"\xef\xbb\xbflegacy-peer-deps=true\r\n",  # BOM and CRLF
        b"registry=https://evil.example/\nlegacy-peer-deps=true\n",  # other keys are ignored, not refused
        b"legacy-peer-deps=false\nlegacy-peer-deps=true\n",  # the last one wins
        b"legacy-peer-deps=true # a comment\n",
        b"legacy-peer-deps=true;x\n",
        b"legacy-peer-deps\n",  # a bare key is true in npm's ini
    ],
)
def test_npmrc_true(text: bytes) -> None:
    assert npmrc_wants_legacy(text)


@pytest.mark.parametrize(
    "text",
    [
        b"",
        b"legacy-peer-deps=false\n",
        b"legacy-peer-deps=true\nlegacy-peer-deps=false\n",
        b"# legacy-peer-deps=true\n",
        b"; legacy-peer-deps=true\n",
        b"legacy-peer-deps=${LEGACY}\n",
        b"legacy-peer-deps=yes\n",
        b"LEGACY-PEER-DEPS=true\n",  # npm keys are case-sensitive
        b"strict-peer-deps=true\n",
        b"x-legacy-peer-deps=true\n",
        b"[section]\nlegacy-peer-deps=true\n",  # not top level
        b'legacy-peer-deps=" true"\n',  # quoted: the spaces are part of the value
    ],
)
def test_npmrc_not_true(text: bytes) -> None:
    assert not npmrc_wants_legacy(text)


@pytest.mark.parametrize(
    "line",
    [
        b"      - run: npm ci --legacy-peer-deps",
        b"        run: npm install --legacy-peer-deps",
        b"  run: npm i --legacy-peer-deps --no-audit",
        b"  run: npm ci --legacy-peer-deps=true",
        b"    npm ci --prefer-offline --legacy-peer-deps # speed",
        b"  run: cd app && npm ci --legacy-peer-deps",
    ],
)
def test_workflow_line_true(line: bytes) -> None:
    assert workflow_wants_legacy(b"jobs:\n  test:\n    steps:\n" + line + b"\n")


@pytest.mark.parametrize(
    "line",
    [
        b"      - run: npm ci",
        b"      # - run: npm ci --legacy-peer-deps",
        b"      - run: pnpm install --legacy-peer-deps",
        b"      - run: npx npm-check --legacy-peer-deps",
        b"      - run: npm test --legacy-peer-deps",
        b"      - run: npm ci --legacy-peer-deps=false",
        b"      - run: npm ci --legacy-peer-deps-x",
        b"      - run: npm ci # --legacy-peer-deps",
        b"      - run: yarn install --legacy-peer-deps",
    ],
)
def test_workflow_line_not_true(line: bytes) -> None:
    assert not workflow_wants_legacy(line + b"\n")


def test_only_the_root_npmrc_and_top_level_workflows_count() -> None:
    base = {"package.json": b"{}", "package-lock.json": LOCK}
    yes = b"legacy-peer-deps=true\n"
    ci = b"steps:\n  - run: npm ci --legacy-peer-deps\n"
    assert peer_deps.wants_legacy(tree({**base, ".npmrc": yes}))
    assert peer_deps.wants_legacy(tree({**base, ".github/workflows/ci.yml": ci}))
    assert peer_deps.wants_legacy(tree({**base, ".github/workflows/ci.yaml": ci}))
    assert not peer_deps.wants_legacy(tree(base))
    assert not peer_deps.wants_legacy(tree({**base, "packages/a/.npmrc": yes}))
    assert not peer_deps.wants_legacy(tree({**base, ".github/workflows/sub/ci.yml": ci}))
    assert not peer_deps.wants_legacy(tree({**base, ".github/workflows/ci.txt": ci}))
    assert not peer_deps.wants_legacy(tree({**base, "docs/ci.yml": ci}))
    assert not peer_deps.wants_legacy(tree({**base, "real": yes}, {".npmrc": "real"}))  # a link is never read


@pytest.mark.parametrize("path", [".npmrc", ".github/workflows/ci.yml"])
def test_the_agent_cannot_write_either_source(path: str) -> None:
    """Only base files are read, and the agent may not edit these anyway (path policy)."""
    t = tree({"package.json": b"{}", "package-lock.json": LOCK})
    with pytest.raises(PolicyError):
        t.write(path, b"legacy-peer-deps=true\nrun: npm ci --legacy-peer-deps\n", before_sha256=None)
    assert installers.for_tree(t) is installers.NPM


def test_the_installer_gets_the_flag_only_when_asked() -> None:
    base = {"package.json": b"{}", "package-lock.json": LOCK}
    assert installers.for_tree(tree(base)) is installers.NPM
    legacy = installers.for_tree(tree({**base, ".npmrc": b"legacy-peer-deps=true\n"}))
    assert legacy is installers.NPM_LEGACY
    assert legacy.command == f"{installers.NPM_CMD} --legacy-peer-deps"
    assert legacy.env == installers.NPM.env  # the same isolation: no repo or user config
    yarn = tree({"package.json": b"{}", "yarn.lock": b"# yarn lockfile v1\n\n", ".npmrc": b"legacy-peer-deps=true"})
    assert installers.for_tree(yarn) is installers.YARN  # yarn v1 does not install peers


def test_the_flag_reaches_the_install_container_and_the_npmrc_does_not(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, Any] = {}
    _fake_install(monkeypatch, seen, None)
    filled: dict[str, Any] = {}
    monkeypatch.setattr(volumes, "fill", lambda *a, **k: filled.update(k))
    files = {"package.json": b"{}", "package-lock.json": LOCK, ".npmrc": b"legacy-peer-deps=true\n"}
    result = checks.install(tree(files), run_id="r1", image="n", snapshot_dir=tmp_path)
    assert result.passed
    script = seen["argv"][-1]
    assert f"({installers.NPM_CMD} --legacy-peer-deps) &&" in script
    assert ".npmrc" in filled["skip_names"]  # the file itself still stays out of the install volume


@pytest.mark.parametrize(
    "line",
    [
        b"      - run: echo npm ci --legacy-peer-deps",
        b"      - run: npx npm ci --legacy-peer-deps",
        b"      - name: npm ci --legacy-peer-deps",
        b"      - run: sudo npm ci --legacy-peer-deps",  # loose on purpose: missed, not wrongly honoured
    ],
)
def test_only_a_command_that_is_npm_itself_counts(line: bytes) -> None:
    assert not workflow_wants_legacy(line + b"\n")


@pytest.mark.parametrize(
    "line",
    [
        b'      - run: "npm ci --legacy-peer-deps"',
        b"      - run: npm run build; npm ci --legacy-peer-deps",
        b"      - run: false || npm i --legacy-peer-deps",
    ],
)
def test_a_later_command_on_the_line_counts(line: bytes) -> None:
    assert workflow_wants_legacy(line + b"\n")


def test_oversized_files_and_lines_are_not_read() -> None:
    flag_line = b"  - run: npm ci --legacy-peer-deps\n"
    assert not workflow_wants_legacy(b"#" * peer_deps.MAX_FILE_BYTES + b"\n" + flag_line)
    long_line = b"  - run: npm ci --legacy-peer-deps " + b"x" * peer_deps.MAX_LINE_CHARS + b"\n"
    assert not workflow_wants_legacy(long_line)
    assert not npmrc_wants_legacy(b"legacy-peer-deps=true\n" + b"#" * peer_deps.MAX_FILE_BYTES)


def test_a_hostile_line_is_scanned_in_linear_time() -> None:
    """S2: the old lazy regex took 58 s on a 224 KB line. Every file size and shape here stays far under 1 s."""
    shapes = [
        b"npm ci " * 150_000,  # 1 MB on one line: skipped by length
        (b"npm ci " * 580 + b"\n") * 60,  # many lines just under the line cap, within the file cap
        (b"npm ci --legacy-peer-deps-x " * 140 + b"\n") * 60,
    ]
    for data in shapes:
        start = time.perf_counter()
        assert not workflow_wants_legacy(data[: peer_deps.MAX_FILE_BYTES])
        assert not workflow_wants_legacy(data)
        assert time.perf_counter() - start < 1.0
