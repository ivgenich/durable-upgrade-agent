"""A repo whose root .npmrc sets legacy-peer-deps: plain `npm ci` fails on the peer conflict, the sandbox's command
for that tree installs, and the lockfile checks still pass on the result. Needs Docker; no network (a local
registry inside the container)."""

import json
from pathlib import Path

import pytest

from ddra.sandbox import install_record, installers
from ddra.sandbox.canonical_tree import BaseFile, CanonicalTree, sha256
from tests.sandbox.local_registry import URL, dump_installed, installed_from, manifest, publish, run_in_node

pytestmark = pytest.mark.docker


def _repo(src: Path) -> CanonicalTree:
    """a@1 wants b@^2 as a peer; the repo pins b@1, and b@2 exists: a peer conflict npm refuses."""
    www = src / "www"
    peers = {"peerDependencies": {"b": "^2.0.0"}}
    a = publish(www, "a", "1.0.0", {"package/package.json": manifest("a", "1.0.0", **peers), "package/index.js": "1"})
    b = publish(www, "b", "1.0.0", {"package/package.json": manifest("b", "1.0.0"), "package/index.js": "1"})
    publish(www, "b", "2.0.0", {"package/package.json": manifest("b", "2.0.0"), "package/index.js": "2"})
    lock = {"name": "w", "version": "1.0.0", "lockfileVersion": 3, "requires": True, "packages": {
        "": {"name": "w", "version": "1.0.0", "dependencies": {"a": "1.0.0", "b": "1.0.0"}},
        "node_modules/a": {"version": "1.0.0", "resolved": a[0], "integrity": a[1], **peers},
        "node_modules/b": {"version": "1.0.0", "resolved": b[0], "integrity": b[1]},
    }}  # fmt: skip
    files = {
        "package.json": json.dumps({"name": "w", "version": "1.0.0", "dependencies": {"a": "1.0.0", "b": "1.0.0"}}),
        "package-lock.json": json.dumps(lock),
        ".npmrc": "legacy-peer-deps=true\n",
    }
    (src / "repo").mkdir(parents=True)
    for rel, text in files.items():
        if rel != ".npmrc":  # the sandbox leaves it out of the install
            (src / "repo" / rel).write_text(text)
    return CanonicalTree({p: BaseFile(t.encode(), sha256(t.encode()), False) for p, t in files.items()}, {})


def test_legacy_peer_deps_installs_and_the_lock_checks_still_pass(tmp_path: Path, node_image: str) -> None:
    tree = _repo(tmp_path)
    env = (*installers.NPM.env, ("npm_config_registry", URL))
    rc, out = run_in_node(tmp_path, node_image, installers.NPM.command, env)
    assert rc != 0, out[-1500:]  # plain npm ci: the peer conflict
    assert "ERESOLVE" in out, out[-1500:]

    chosen = installers.for_tree(tree)
    assert chosen is installers.NPM_LEGACY
    rc, out = run_in_node(tmp_path, node_image, f"{chosen.command} && {dump_installed()}", env)
    assert rc == 0, out[-1500:]
    installed = installed_from(out)
    record = installed["node_modules/.package-lock.json"]
    assert install_record.verify("npm", tree, record) is None
    on_disk = {k: v for k, v in installed.items() if k != "node_modules/.package-lock.json"}
    assert set(on_disk) == {"node_modules/a/package.json", "node_modules/b/package.json"}
    assert install_record.verify_installed("npm", tree, on_disk) is None
