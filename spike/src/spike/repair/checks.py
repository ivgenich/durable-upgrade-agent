"""Run the project's own test command on (canonical tree + agent edits), offline, in the sandbox.

Dependencies are installed once per run into a `deps` volume (network on, scripts off);
every check gets a fresh volume: source tree + agent edits + a copy of node_modules.
"""

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from spike.repair.workspace import Workspace
from spike.sandbox import docker
from spike.sandbox.task import Task

INSTALL = "npm ci --ignore-scripts --no-audit --no-fund > /tmp/out 2>&1; rc=$?; tail -8 /tmp/out; exit $rc"
OUTPUT_LIMIT = 6000


def _patched_files(patch: Path) -> frozenset[str]:
    lines = patch.read_text(errors="replace").splitlines()
    return frozenset(line.split(" b/", 1)[1] for line in lines if line.startswith("diff --git a/"))


class PatchConflict(RuntimeError):
    """The hidden test patch does not apply on top of the agent's edits."""


@dataclass
class CheckRunner:
    task: Task
    workspace: Workspace
    run_id: str

    @property
    def deps_volume(self) -> str:
        return f"ddra-spike-deps-{self.run_id}"

    def install(self) -> None:
        docker.fresh_volume(self.deps_volume, self.workspace.root)
        argv = docker.hardened_run(name=f"{self.deps_volume}-install", volume=self.deps_volume, image=self.task.image,
                                   network="bridge", script=INSTALL, timeout_s=600)
        proc = docker.run(argv)
        if proc.returncode:
            raise RuntimeError(f"dependency install failed:\n{proc.stdout[-2000:]}")
        self._export_node_modules()

    def _export_node_modules(self) -> None:
        """Copy installed packages to the host as plain files, so the agent can READ dependency code."""
        tar = subprocess.Popen(["docker", "run", "--rm", "-v", f"{self.deps_volume}:/deps:ro", docker.COPY_IMAGE,
                                "tar", "-C", "/deps/repo", "-cf", "-", "node_modules"], stdout=subprocess.PIPE)
        subprocess.run(["tar", "-x", "-C", str(self.workspace.root)], stdin=tar.stdout, check=True)
        tar.wait()

    def _snapshot(self, extra_patch: Path | None) -> Path:
        tmp = Path(tempfile.mkdtemp(prefix="ddra-check-"))
        shutil.copytree(self.workspace.root, tmp / "tree", ignore=shutil.ignore_patterns(".git", "node_modules"))
        # Grading: files the hidden tests replace are taken from the hidden patch, not from the agent.
        replaced = _patched_files(extra_patch) if extra_patch is not None else frozenset()
        self.workspace.materialize(tmp / "tree", skip=replaced)
        if extra_patch is not None:
            proc = subprocess.run(["git", "apply", "--whitespace=nowarn", str(extra_patch)],
                                  cwd=tmp / "tree", capture_output=True, text=True)
            if proc.returncode:
                shutil.rmtree(tmp, ignore_errors=True)
                raise PatchConflict(proc.stderr.strip()[:800])
        return tmp / "tree"

    def run_tests(self, *, hidden_tests: Path | None = None, timeout_s: int = 300) -> tuple[int, str]:
        tree = self._snapshot(hidden_tests)
        volume = f"ddra-spike-check-{self.run_id}"
        try:
            docker.fresh_volume(volume, tree)
            copy = docker.run([
                "docker", "run", "--rm",
                "-v", f"{self.deps_volume}:/deps:ro", "-v", f"{volume}:{docker.VOLUME_MOUNT}",
                docker.COPY_IMAGE, "cp", "-a", "/deps/repo/node_modules", f"{docker.REPO_DIR}/",
            ])
            if copy.returncode:
                raise RuntimeError(copy.stderr)
            script = f"({self.task.test_cmd}) > /tmp/out 2>&1; rc=$?; tail -c {OUTPUT_LIMIT} /tmp/out; exit $rc"
            proc = docker.run(docker.hardened_run(name=f"{volume}-test", volume=volume, image=self.task.image,
                                                  network="none", script=script, timeout_s=timeout_s))
            return proc.returncode, (proc.stdout + proc.stderr)[-OUTPUT_LIMIT:]
        finally:
            docker.remove(volume, f"{volume}-test")
            shutil.rmtree(tree.parent, ignore_errors=True)

    def cleanup(self) -> None:
        docker.remove(self.deps_volume, f"{self.deps_volume}-install")
