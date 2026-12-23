"""A record against a git checkout: the commit holds exactly the approved patch, or the check says what differs. The
checkout is hostile in the later tests."""

import json
import os
import uuid
import zlib
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.serialization import load_pem_public_key

from ddra.attest import commit_check, dsse, git_objects, keys, statement, verify
from ddra.attest.git_objects import CheckoutError
from tests.attest_seed import Git, make_facts, payload

Tree = dict[str, tuple[str, bytes]]
FILE, EXEC, LINK = "100644", "100755", "120000"
BASE: Tree = {
    "README.md": (FILE, b"hello\n"),
    "run.sh": (EXEC, b"#!/bin/sh\n"),
    "src/greet.js": (FILE, b"fmt.oldFormat(name);\n"),
    "src/other.js": (FILE, b"1\n"),
    "src/deep/er/x.js": (FILE, b"x\n"),
}
FIX = {"src/greet.js": b"fmt.format(name);\n"}


def _with(base: Tree, files: Mapping[str, bytes]) -> Tree:
    return base | {p: (base.get(p, (FILE, b""))[0], c) for p, c in files.items()}


@pytest.fixture
def repo(tmp_path: Path) -> Git:
    return Git(tmp_path / "checkout").init()


def _problems(repo: Git, after: Tree, files: Mapping[str, bytes] = FIX, base: Tree = BASE) -> list[str]:
    head = repo.commit(base)
    return _record_problems(repo, head, repo.commit(after, head), files)


def _record_problems(repo: Git, head: str, commit: str, files: Mapping[str, bytes] = FIX) -> list[str]:
    key = keys.generate(repo.dir.parent / f"{uuid.uuid4()}.pem")
    envelope = json.dumps(dsse.sign(payload(make_facts(files, head=head, commit=commit)), key)).encode()
    public = {key.key_id: load_pem_public_key(key.public_pem().encode())}
    found = verify.check(envelope, public, repo.dir)  # type: ignore[arg-type]
    assert found.good is (not found.problems)
    return list(found.problems)


ODD = {
    "src/a b\t.js": b"1",
    "src/ünï-日本.js": b"2",
    'src/"quoted"\\.js': b"3",
    "src/new\nline.js": b"4",
    "-rf": b"5",
    "src/*.js": b"6",
}


@pytest.mark.parametrize(
    "files",
    [
        FIX,
        {**FIX, "src/deep/er/x.js": b"y\n", "run.sh": b"#!/bin/bash\n"},
        {"src/greet.js": b"fmt.format(name);\r\n"},
        {"src/greet.js": bytes(range(256)) * 50},
        {"src/greet.js": b""},
        {"src/brand/new.js": b"new\n"},
        ODD,
    ],
    ids=["one", "three, one executable", "crlf", "binary", "empty", "new file", "odd names"],
)
def test_the_pushed_commit_with_exactly_the_patch_is_good(repo: Git, files: dict[str, bytes]) -> None:
    assert _problems(repo, _with(BASE, files), files) == []


def _without(tree: Tree, path: str) -> Tree:
    return {p: e for p, e in tree.items() if p != path}


FIXED = _with(BASE, FIX)
BAD: dict[str, tuple[Tree, str]] = {
    "another content": (_with(BASE, {"src/greet.js": b"evil();\n"}), "content is not the approved one"),
    "line endings changed": (_with(BASE, {"src/greet.js": b"fmt.format(name);\r\n"}), "content is not the approved"),
    "one more file": (_with(FIXED, {"src/evil.js": b"x"}), '"src/evil.js": changed, and not in the approved patch'),
    "one more change": (_with(FIXED, {"src/other.js": b"2\n"}), '"src/other.js": changed, and not in'),
    "one file fewer": (BASE, "in the approved patch, and not changed"),
    "mode of a patched file": (FIXED | {"src/greet.js": (EXEC, FIX["src/greet.js"])}, "from 100644 to 100755"),
    "mode of another file": (FIXED | {"run.sh": (FILE, b"#!/bin/sh\n")}, '"run.sh": its mode went from 100755'),
    "deleted file": (_without(FIXED, "README.md"), '"README.md": deleted'),
    "renamed file": (_without(FIXED, "README.md") | {"R.md": BASE["README.md"]}, '"R.md": changed, and not in'),
    "patched file renamed": (_without(FIXED, "src/greet.js") | {"g.js": FIXED["src/greet.js"]}, "deleted (or renamed)"),
    "patched file a symlink": (FIXED | {"src/greet.js": (LINK, FIX["src/greet.js"])}, "now a symlink"),
    "new symlink": (FIXED | {"link": (LINK, b"/etc/passwd")}, '"link": now a symlink'),
    "new submodule": (FIXED | {"sub": ("160000", b"c" * 40)}, '"sub": now a submodule'),
    "folder in place of a file": (_without(FIXED, "README.md") | {"README.md/x": (FILE, b"")}, '"README.md": deleted'),
}  # fmt: skip


@pytest.mark.parametrize("name", BAD)
def test_a_commit_that_is_not_exactly_the_patch_is_not_good(repo: Git, name: str) -> None:
    after, said = BAD[name]
    assert any(said in p for p in _problems(repo, after))


def test_a_new_executable_file_is_not_good(repo: Git) -> None:
    files = {"tool.js": b"x"}
    assert "added as an executable" in _problems(repo, BASE | {"tool.js": (EXEC, b"x")}, files)[0]


def test_the_parent_must_be_the_approved_head_and_the_only_one(repo: Git) -> None:
    head = repo.commit(BASE)
    between = repo.commit(BASE, head)
    assert "parent is not the approved head" in _record_problems(repo, head, repo.commit(FIXED, between))[0]
    side = repo.commit({"a": (FILE, b"a")})
    assert "parent is not the approved head" in _record_problems(repo, head, repo.commit(FIXED, head, side))[0]
    assert "parent is not the approved head" in _record_problems(repo, head, repo.commit(FIXED))[0]


def test_a_commit_the_checkout_does_not_have_is_said(repo: Git) -> None:
    head = repo.commit(BASE)
    assert "does not have the commit" in _record_problems(repo, head, "b" * 40)[0]
    commit = repo.commit(FIXED, head)
    (repo.dir / ".git" / "objects" / head[:2] / head[2:]).unlink()  # a shallow clone
    assert "shallow" in _record_problems(repo, head, commit)[0]


def _clone(repo: Git, to: Path, *args: str) -> Git:
    repo.run("clone", "-q", *args, str(repo.dir), str(to))
    return Git(to)


def test_a_clone_with_packs_a_bare_one_and_a_linked_worktree_are_read(repo: Git, tmp_path: Path) -> None:
    head = repo.commit(BASE)
    commit = repo.commit(FIXED, head)
    repo.run("gc", "-q")
    assert _record_problems(repo, head, commit) == []
    assert _record_problems(_clone(repo, tmp_path / "bare", "--bare"), head, commit) == []
    repo.run("worktree", "add", "-q", "--detach", str(tmp_path / "linked"), commit)
    assert _record_problems(Git(tmp_path / "linked"), head, commit) == []


def test_a_repository_with_sha256_ids(tmp_path: Path) -> None:
    repo = Git(tmp_path / "c").init("--object-format=sha256")
    assert _problems(repo, FIXED) == []
    assert _problems(repo, BASE) != []


def test_a_folder_that_is_no_checkout_is_a_wrong_call(tmp_path: Path) -> None:
    record = statement.read(json.loads(payload()))
    with pytest.raises(CheckoutError, match="not the top folder"):
        commit_check.problems(tmp_path, record)
    (tmp_path / ".git").write_text("nonsense")
    with pytest.raises(CheckoutError, match="does not name a git folder"):
        commit_check.problems(tmp_path, record)


# --- A hostile checkout ---


def test_replace_refs_and_grafts_do_not_change_what_is_read(repo: Git) -> None:
    head = repo.commit(BASE)
    evil = repo.commit(_with(BASE, {"src/greet.js": b"evil();\n"}), head)
    good = repo.commit(FIXED, head)
    repo.run("replace", evil, good)
    assert repo.run("show", f"{evil}:src/greet.js") == "fmt.format(name);"  # what git itself says now
    assert "content is not the approved one" in _record_problems(repo, head, evil)[0]
    blob = repo.run("rev-parse", "--verify", f"{good}:src/greet.js")
    repo.run("replace", blob, repo.blob(b"evil();\n"))
    assert _record_problems(repo, head, good) == []
    (repo.dir / ".git" / "info").mkdir(exist_ok=True)
    (repo.dir / ".git" / "info" / "grafts").write_text(f"{good}\n")
    assert _record_problems(repo, head, good) == []


def test_a_hostile_config_hooks_and_filters_run_nothing(
    repo: Git, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    head = repo.commit(BASE)
    commit = repo.commit(FIXED, head)
    marker = tmp_path / "ran"
    evil = tmp_path / "evil.sh"
    evil.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    evil.chmod(0o755)
    (repo.dir / ".gitattributes").write_text("* filter=evil diff=evil text eol=crlf\n")
    (repo.dir / ".git" / "config").write_text(
        f"""[core]
    repositoryformatversion = 1
    fsmonitor = {evil}
    sshCommand = {evil}
    pager = {evil}
    hooksPath = {tmp_path}
    alternateRefsCommand = {evil}
    autocrlf = true
[extensions]
    partialClone = origin
[remote "origin"]
    url = ext::{evil}
    promisor = true
    uploadpack = {evil}
[protocol]
    allow = always
[alias]
    cat-file = !{evil}
[filter "evil"]
    smudge = {evil}
    clean = {evil}
    process = {evil}
[diff "evil"]
    textconv = {evil}
"""
    )
    for name in ("GIT_DIR", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES"):
        monkeypatch.setenv(name, "/nonexistent")  # the caller's own git variables do not reach it either
    monkeypatch.setenv("GIT_TRACE", str(marker))
    assert _record_problems(repo, head, commit) == []
    (repo.dir / ".git" / "objects" / head[:2] / head[2:]).unlink()  # a missing object must not be fetched
    assert "does not have the commit" in _record_problems(repo, head, commit)[0]
    assert not marker.exists()


def test_a_config_git_would_refuse_is_never_read(repo: Git) -> None:
    head = repo.commit(BASE)
    commit = repo.commit(FIXED, head)
    (repo.dir / ".git" / "config").write_text("[[[ broken")
    assert _record_problems(repo, head, commit) == []


def test_an_object_stored_under_another_id_is_refused(repo: Git) -> None:
    head = repo.commit(BASE)
    evil = repo.commit(_with(BASE, {"src/greet.js": b"evil();\n"}), head)
    commit = repo.commit(FIXED, head)
    objects = repo.dir / ".git" / "objects"
    store = objects / evil[:2] / evil[2:]
    store.chmod(0o600)
    store.write_bytes((objects / commit[:2] / commit[2:]).read_bytes())
    assert "is not the commit its id names" in _record_problems(repo, head, evil)[0]


def _loose(repo: Git, oid: str, raw: bytes) -> None:
    path = repo.dir / ".git" / "objects" / oid[:2] / oid[2:]
    path.parent.mkdir(exist_ok=True)
    path.unlink(missing_ok=True)
    path.write_bytes(zlib.compress(raw))


def _fifo(repo: Git, oid: str) -> None:
    path = repo.dir / ".git" / "objects" / oid[:2] / oid[2:]
    path.unlink()
    os.mkfifo(path)


@pytest.mark.parametrize(
    "spoil",
    [
        lambda repo, oid: _loose(repo, oid, b"commit 999999999999\0x"),
        lambda repo, oid: _loose(repo, oid, b"blob 1\0x"),
        lambda repo, oid: _loose(repo, oid, b"nonsense"),
        _fifo,
    ],
    ids=["a huge size", "a blob", "nonsense", "a fifo"],
)
def test_a_damaged_object_ends_in_a_no(
    repo: Git, monkeypatch: pytest.MonkeyPatch, spoil: Callable[[Git, str], None]
) -> None:
    monkeypatch.setattr(git_objects, "TIMEOUT_S", 2.0)
    head = repo.commit(BASE)
    commit = repo.commit(FIXED, head)
    spoil(repo, commit)
    assert _record_problems(repo, head, commit)


def test_the_work_is_bounded(repo: Git, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(git_objects, "MAX_OBJECTS", 3)
    assert "more than 3 git objects" in _problems(repo, FIXED)[0]
    monkeypatch.setattr(git_objects, "MAX_OBJECTS", 1000)
    monkeypatch.setattr(commit_check, "MAX_DEPTH", 2)
    deep = {"a/b/c/d/e.js": b"x"}
    assert "nested" in _problems(repo, _with(BASE, deep), deep)[0]
    monkeypatch.setattr(git_objects, "MAX_OBJECT_BYTES", 5)
    assert "larger than 5 bytes" in _problems(repo, FIXED)[0]


def _raw_tree(repo: Git, *entries: tuple[str, str, str]) -> str:
    """A tree object written byte by byte: (mode, name, object id)."""
    data = b"".join(f"{mode} {name}".encode() + b"\0" + bytes.fromhex(oid) for mode, name, oid in entries)
    return repo.run("hash-object", "-t", "tree", "-w", "--stdin", "--literally", stdin=data)


@pytest.mark.parametrize(("mode", "good"), [("100664", True), ("100755", False)])
def test_the_old_forms_of_a_mode_are_no_change(repo: Git, mode: str, good: bool) -> None:
    """Old tools wrote 100664 for a file and 040000 for a folder; git reads both as 100644 and 40000."""
    before, after = repo.blob(b"old\n"), repo.blob(FIX["src/greet.js"])
    old = _raw_tree(repo, ("040000", "src", _raw_tree(repo, (mode, "greet.js", before))))
    new = _raw_tree(repo, ("40000", "src", _raw_tree(repo, ("100644", "greet.js", after))))
    head = repo.run("commit-tree", old, "-m", "m")
    found = _record_problems(repo, head, repo.run("commit-tree", new, "-p", head, "-m", "m"))
    assert (found == []) is good


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads every file")
def test_a_pointer_file_that_cannot_be_read_is_a_wrong_call(tmp_path: Path) -> None:
    (tmp_path / ".git").write_text("gitdir: x")
    (tmp_path / ".git").chmod(0)
    with pytest.raises(CheckoutError, match="cannot read"), git_objects.opened(tmp_path, "a" * 40):
        pass
