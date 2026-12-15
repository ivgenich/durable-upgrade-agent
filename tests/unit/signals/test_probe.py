"""The in-sandbox probe, run with the host's Node on a tiny script (skipped without Node)."""

import base64
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from ddra.bench.signals.coverage_cmd import parse
from ddra.bench.signals.probe_js import PROBE

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_probe_reads_v8_coverage_of_a_plain_js_file(tmp_path: Path) -> None:
    assert NODE is not None
    repo, cov = tmp_path / "repo", tmp_path / "cov"
    repo.mkdir()
    (cov / "v8").mkdir(parents=True)
    (repo / "lib.js").write_text("function used() {\n  return 1;\n}\nfunction unused() {\n  return 2;\n}\nused();\n")
    env = {**os.environ, "NODE_V8_COVERAGE": str(cov / "v8")}
    subprocess.run([NODE, str(repo / "lib.js")], env=env, check=True)
    (tmp_path / "probe.js").write_text(PROBE)
    spec = {"repo": str(repo), "files": {"lib.js": [2, 5], "never.js": [1]}}
    env = {**os.environ, "DDRA_SIG_SPEC": base64.b64encode(json.dumps(spec).encode()).decode()}
    env.pop("NODE_V8_COVERAGE", None)
    done = subprocess.run([NODE, str(tmp_path / "probe.js"), str(cov)], env=env, capture_output=True, text=True)
    probe, _ = parse(done.stdout)
    assert probe is not None
    assert probe["lib.js"]["covered"] == [2]
    assert probe["lib.js"]["uncovered"] == [5]
    assert probe["never.js"]["loaded"] is False
    assert probe["never.js"]["uncovered"] == [1]


@pytest.mark.skipif(NODE is None, reason="needs node")
def test_probe_reads_istanbul_statement_counts(tmp_path: Path) -> None:
    assert NODE is not None
    repo, cov = tmp_path / "repo", tmp_path / "cov"
    (cov / "istanbul").mkdir(parents=True)
    path = str(repo / "a.ts")
    stmt = {"0": {"start": {"line": 1, "column": 0}, "end": {"line": 3, "column": 1}},
            "1": {"start": {"line": 2, "column": 2}, "end": {"line": 2, "column": 9}}}  # fmt: skip
    data = {path: {"path": path, "statementMap": stmt, "s": {"0": 1, "1": 0}}}
    (cov / "istanbul" / "coverage-final.json").write_text(json.dumps(data))
    (tmp_path / "probe.js").write_text(PROBE)
    spec = {"repo": str(repo), "files": {"a.ts": [1, 2, 9]}}
    env = {**os.environ, "DDRA_SIG_SPEC": base64.b64encode(json.dumps(spec).encode()).decode()}
    done = subprocess.run([NODE, str(tmp_path / "probe.js"), str(cov)], env=env, capture_output=True, text=True)
    probe, _ = parse(done.stdout)
    assert probe is not None
    assert probe["a.ts"] == {"via": "istanbul", "loaded": True, "covered": [1], "uncovered": [2], "unknown": [9]}
