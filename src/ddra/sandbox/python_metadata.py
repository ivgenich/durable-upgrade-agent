"""Write the project's own name and version into the run's venv, after the install (ecosystems.python.project_metadata).

A container of its own with no network, like the sdist steps: only our script runs there, and the name and version
reach it as JSON in the environment, never as part of a command. Every later check mounts the venv read-only.
"""

import json
import shlex

from ddra.ecosystems.python.layout import Layout
from ddra.ecosystems.python.project_metadata import WRITE_SCRIPT, declared
from ddra.sandbox import docker_host
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import VOLUME_MOUNT, Completed, Mount, RunSpec, resource_name, run

TIMEOUT_S = 120


def write(
    tree: CanonicalTree, layout: Layout, *, image: str, volume: str, venv: str, run_id: str, workdir: str
) -> Completed | None:
    """None when the project gets no metadata (no container is started), else how the write ended. The tree's base
    files only: what the agent edits never reaches it."""
    found = declared(layout, tree.base_bytes)
    if found is None:
        return None
    spec = RunSpec(
        name=resource_name(run_id, "metadata"),
        image=image,
        mounts=(Mount(volume, VOLUME_MOUNT),),
        script=f"/usr/local/bin/python3 -I -c {shlex.quote(WRITE_SCRIPT)} {venv} 2>&1",
        timeout_s=TIMEOUT_S,
        network="none",
        run_id=run_id,
        runtime=docker_host.runtime(),
        env=(("PYTHONDONTWRITEBYTECODE", "1"), ("DDRA_METADATA", json.dumps([found.name, found.version]))),
        workdir=workdir,
    )
    return run(spec)
