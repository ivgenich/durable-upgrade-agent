"""Run one variant (head or fixed): install with network, test with no network."""

import time
from dataclasses import asdict, dataclass

from spike.sandbox import docker, trees
from spike.sandbox.task import Task

INSTALL = "npm ci --ignore-scripts --no-audit --no-fund > /tmp/out 2>&1; rc=$?; tail -8 /tmp/out; exit $rc"


@dataclass
class VariantResult:
    variant: str
    install_rc: int
    install_s: float
    test_rc: int
    test_s: float
    install_tail: str
    test_tail: str

    def as_dict(self) -> dict[str, object]:
        return asdict(self)


def _timed(argv: list[str]) -> tuple[int, float, str]:
    start = time.monotonic()
    proc = docker.run(argv)
    return proc.returncode, round(time.monotonic() - start, 1), (proc.stdout + proc.stderr)[-1500:]


def run(task: Task, variant: str) -> VariantResult:
    tree = trees.build(task, variant)
    volume = f"ddra-spike-{task.name.lower().replace('_', '-')[:40]}-{variant}"
    names = (f"{volume}-install", f"{volume}-test")
    docker.remove(volume, *names)
    docker.fresh_volume(volume, tree)
    try:
        install = _timed(docker.hardened_run(
            name=names[0], volume=volume, image=task.image, network="bridge", script=INSTALL, timeout_s=600))
        test_script = f"({task.test_cmd}) > /tmp/out 2>&1; rc=$?; tail -25 /tmp/out; exit $rc"
        test = _timed(docker.hardened_run(
            name=names[1], volume=volume, image=task.image, network="none", script=test_script, timeout_s=300))
    finally:
        docker.remove(volume, *names)
    return VariantResult(variant, install[0], install[1], test[0], test[1], install[2], test[2])
