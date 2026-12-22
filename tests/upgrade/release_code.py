"""One version of ddra as a folder and a Python: a release with its own locked dependencies, or this tree.

Everything a version does here runs in a process of its own, with that version's `ddra` and `tests` packages.
"""

import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from scripts.upgrade_notes import VERSION_FILE, app_version
from tests.upgrade import releases

HERE = Path(__file__).parent
_ADMIN = "import sys; from ddra.admin.cli import main; sys.exit(main())"


@dataclass(frozen=True)
class Code:
    name: str
    root: Path
    python: Path

    @property
    def workflow_version(self) -> str:
        found = app_version((self.root / VERSION_FILE).read_text())
        assert found is not None, f"{self.name}: APPLICATION_VERSION not found in {VERSION_FILE}"
        return found

    @property
    def migrations(self) -> set[str]:
        return {p.stem for p in (self.root / "src/ddra/storage/migrations").glob("*.sql")}

    def env(self, **extra: str) -> dict[str, str]:
        """This version's packages only, and none of the caller's ddra settings or env files."""
        dropped = ("DDRA_", "ANTHROPIC_", "DBOS_", "PYTHON", "VIRTUAL_ENV")
        env = {k: v for k, v in os.environ.items() if not k.startswith(dropped)}
        # PYTHONSAFEPATH: a script of tests/upgrade must not put its own folder on the path.
        return env | {"PYTHONPATH": str(self.root), "PYTHONSAFEPATH": "1", "DDRA_ENV_FILES": "none"} | extra

    def script(self, name: str, *args: str) -> str:
        """Run tests/upgrade/NAME (from this tree) with this version's code. Returns the last line it printed."""
        done = self._run([str(HERE / name), *args], self.env())
        assert done.returncode == 0, (
            f"{name} with {self.name}'s code failed:\n{done.stdout[-2000:]}{done.stderr[-4000:]}"
        )
        return done.stdout.strip().splitlines()[-1] if done.stdout.strip() else ""

    def migrate(self, url: str) -> tuple[int, str]:
        """This version's `ddra-admin migrate`: exit code and output."""
        done = self._run(["-c", _ADMIN, "migrate"], self.env(DDRA_DATABASE_URL=url))
        return done.returncode, done.stdout + done.stderr

    def start_worker(self, url: str, fake_url: str, run_id: str, work: Path, tag: str) -> subprocess.Popen[str]:
        """This version's own tests/integration/upgrade_worker.py: its real workflow under its own workflow version,
        with a scripted model and a fake sandbox. Its output goes where upgrade_worker.logs() reads it."""
        argv = [str(self.python), "-m", "tests.integration.upgrade_worker", url, fake_url, run_id, str(work)]
        with (work.parent / f"{tag}.out").open("w") as out, (work.parent / f"{tag}.err").open("w") as err:
            return subprocess.Popen(
                [*argv, self.workflow_version], cwd=self.root, env=self.env(), stdout=out, stderr=err, text=True
            )

    def _run(self, args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
        argv = [str(self.python), *args]
        return subprocess.run(argv, cwd=self.root, env=env, capture_output=True, text=True, timeout=300, check=False)


def this_tree() -> Code:
    return Code("this tree", releases.ROOT, Path(sys.executable))


def install(tag: str, dest: Path) -> Code:
    """The release `tag` in `dest`, with the dependencies its own uv.lock names."""
    releases.extract(tag, dest)
    env = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT")}
    done = subprocess.run(["uv", "sync", "--locked"], cwd=dest, env=env, capture_output=True, text=True, check=False)
    assert done.returncode == 0, f"uv sync of {tag} failed:\n{done.stderr[-3000:]}"
    return Code(tag, dest, dest / ".venv" / "bin" / "python")
