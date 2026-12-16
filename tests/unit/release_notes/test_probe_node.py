"""The probe script itself, run with the host's Node on a small package written here (skipped without Node)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ddra.release_notes import probe_cmd
from ddra.release_notes.candidates import Candidate
from ddra.release_notes.probe_js import PROBE

NODE = shutil.which("node")
PKG = """
module.exports = {
  slugify: (s, o) => s.toLowerCase().split(' ').join((o && o.separator) || '-'),
  boom: () => { throw new RangeError('no'); },
  later: async (x) => x + 1,
  nothing: () => undefined,
  fn: () => () => 1,
  polluted: () => ({}).polluted === undefined,
  value: 3,
};
"""


def _c(i: int, callee: str, args: list[object]) -> Candidate:
    return Candidate(i, "1.0.0", 1, False, "", callee, args, None)


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_probe_runs_calls_as_data(tmp_path: Path) -> None:
    pkg = tmp_path / "node_modules" / "kit"
    pkg.mkdir(parents=True)
    (pkg / "package.json").write_text('{"name": "kit", "version": "1.0.0", "main": "index.js"}')
    (pkg / "index.js").write_text(PKG)
    calls = [
        _c(0, "slugify", ["A B", {"separator": "_"}]),
        _c(1, "boom", []),
        _c(2, "later", [1]),
        _c(3, "nothing", []),
        _c(4, "fn", []),
        _c(5, "missingName", []),
        _c(6, "kit.slugify", ["X Y"]),
        _c(7, "value", []),
        _c(8, "toString", []),  # inherited, not an own export
        _c(9, "polluted", [{"__proto__": {"polluted": 1}}]),
    ]
    spec = probe_cmd.spec("kit", calls, repo=str(tmp_path))
    script = tmp_path / "probe.js"
    script.write_text(PROBE)
    env = {"DDRA_EDGE_SPEC": __import__("base64").b64encode(json.dumps(spec).encode()).decode(), "PATH": ""}
    assert NODE is not None
    out = subprocess.run([NODE, str(script)], env=env, capture_output=True, text=True, timeout=30, check=True).stdout
    got = probe_cmd.parse(out)
    assert got[0] == {"kind": "value", "json": '"a_b"'}
    assert got[1] == {"kind": "threw", "name": "RangeError"}
    assert got[2] == {"kind": "value", "json": "2"}
    assert got[3] == {"kind": "value", "json": "undefined"}
    assert got[4] == {"kind": "unserialisable", "type": "function"}
    assert got[5] == got[7] == got[8] == {"kind": "missing"}
    assert got[6] == {"kind": "value", "json": '"x-y"'}
    assert got[9] == {"kind": "value", "json": "true"}
