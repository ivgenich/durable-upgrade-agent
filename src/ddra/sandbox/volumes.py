"""Sandbox volumes: one deps volume per run, and the tree as a tar stream.

The tree reaches a container as a tar stream built in Python from the canonical tree: unpacked into the deps
volume by a small helper container for the install, and by the check container itself into its tmpfs work area
(checks.run_check). Only npm writes to the deps volume (`--ignore-scripts`: no repository code runs there).
node_modules goes the other way as a tar stream into a host snapshot that is only read, capped in total bytes and
entries so a package cannot fill the host disk.
"""

import io
import subprocess
import tarfile
from collections.abc import Collection, Mapping
from pathlib import Path, PurePosixPath
from typing import IO

from ddra.sandbox import docker_host
from ddra.sandbox.canonical_tree import CanonicalTree
from ddra.sandbox.docker_runner import HELPER_IMAGE, REPO_DIR, SANDBOX_USER, VOLUME_MOUNT, docker, labels

UID = 10001
MAX_EXPORT_BYTES = 2 * 1024 * 1024 * 1024  # node_modules snapshot on the host
MAX_EXPORT_ENTRIES = 300_000
NPMRC = ".npmrc"
# --quiet: no image pull progress on stderr (it once hid an install error: docker_runner.run_argv).
_HELPER_FLAGS = ["--rm", "--quiet", "--network", "none", "--read-only", "--security-opt", "no-new-privileges"]
# Unpacking as root needs only these capabilities; everything else is dropped.
_ROOT_CAPS = ["--cap-drop", "ALL", "--cap-add", "CHOWN", "--cap-add", "DAC_OVERRIDE", "--cap-add", "FOWNER"]


class VolumeError(RuntimeError):
    pass


def _helper_flags() -> list[str]:
    """The helper's hardening plus the sandbox runtime (gVisor when configured, docker_host.runtime_flags)."""
    return [*_HELPER_FLAGS, *docker_host.runtime_flags()]


def _check(args: list[str], *, stdin: bytes | None = None, timeout_s: float = 300) -> str:
    result = docker(args, stdin=stdin, timeout_s=timeout_s)
    if result.exit_code != 0 or result.timed_out:
        raise VolumeError(f"docker {args[0]} failed (rc {result.exit_code}): {result.output[-800:]}")
    return result.output


def create_argv(volume: str, *, run_id: str | None = None) -> list[str]:
    """`docker volume create` args, labelled (with its run) for `sandbox.sweep`."""
    return ["volume", "create", *labels(run_id), volume]


def recreate(volume: str, *, run_id: str | None = None) -> None:
    """Remove `volume` if it exists and create it empty."""
    docker(["volume", "rm", "-f", volume])
    _check(create_argv(volume, run_id=run_id))


def recreate_owned(volume: str, *, run_id: str | None = None) -> None:
    """Recreate `volume` empty, its root owned by uid 10001 (a container's own output folder)."""
    recreate(volume, run_id=run_id)
    args = ["run", *_helper_flags(), *labels(run_id), *_ROOT_CAPS, "-v", f"{volume}:{VOLUME_MOUNT}", HELPER_IMAGE]
    _check([*args, "sh", "-c", f"chown {SANDBOX_USER} {VOLUME_MOUNT}"])


def remove(*volumes: str) -> None:
    if volumes:
        docker(["volume", "rm", "-f", *volumes])


def tree_tar(tree: CanonicalTree, *, with_edits: bool = True, skip_names: Collection[str] = ()) -> bytes:
    """A tar of the tree under `repo/`, owned by the sandbox user. Built from memory, never from disk.

    Files and links whose name (case-insensitive) is in `skip_names` are left out, at any depth.
    """
    skip = {name.casefold() for name in skip_names}
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for entry in tree.entries(with_edits=with_edits):
            if PurePosixPath(entry.path).name.casefold() in skip:
                continue
            info = tarfile.TarInfo(f"repo/{entry.path}")
            info.uid = info.gid = UID
            if entry.link_target is not None:
                info.type, info.linkname, info.mode = tarfile.SYMTYPE, entry.link_target, 0o777
                tar.addfile(info)
            else:
                info.size, info.mode = len(entry.content), 0o755 if entry.executable else 0o644
                tar.addfile(info, io.BytesIO(entry.content))
    return buf.getvalue()


def fill(
    volume: str,
    tree: CanonicalTree,
    *,
    with_edits: bool = True,
    run_id: str | None = None,
    skip_names: Collection[str] = (),
) -> None:
    """Recreate `volume` and unpack the tree into /sandbox/repo, owned by uid 10001."""
    recreate(volume, run_id=run_id)
    script = f"mkdir -p {REPO_DIR} && tar -xf - -C {VOLUME_MOUNT} && chown -R {SANDBOX_USER} {VOLUME_MOUNT}"
    args = ["run", "-i", *_helper_flags(), *labels(run_id), *_ROOT_CAPS, "-v", f"{volume}:{VOLUME_MOUNT}", HELPER_IMAGE]
    stdin = tree_tar(tree, with_edits=with_edits, skip_names=skip_names)
    _check([*args, "sh", "-c", script], stdin=stdin)


def fill_files(volume: str, files: Mapping[str, bytes], *, run_id: str | None = None) -> None:
    """Recreate `volume` holding `files` (name -> content) at its root, owned by root and readable by all. A
    container that mounts it read-only can read them and change nothing (the npm reporters: sandbox.checks)."""
    recreate(volume, run_id=run_id)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, content in sorted(files.items()):
            if "/" in name or name in ("", ".", ".."):
                raise ValueError(f"not a plain file name: {name!r}")
            info = tarfile.TarInfo(name)
            info.size, info.mode, info.uid, info.gid = len(content), 0o644, 0, 0
            tar.addfile(info, io.BytesIO(content))
    args = ["run", "-i", *_helper_flags(), *labels(run_id), *_ROOT_CAPS, "-v", f"{volume}:/files", HELPER_IMAGE]
    _check([*args, "sh", "-c", "tar -xf - -C /files && chmod 755 /files"], stdin=buf.getvalue())


def extract_capped(stream: IO[bytes], dest: Path, *, max_bytes: int, max_entries: int) -> int:
    """Unpack a tar stream with the "data" filter, stopping once the total size or entry count passes its cap.

    Returns the bytes unpacked. Raises VolumeError on a cap; what was unpacked so far is left for the caller.
    """
    total = entries = 0
    with tarfile.open(fileobj=stream, mode="r|") as tar:
        for member in tar:
            total += max(member.size, 0)
            entries += 1
            if total > max_bytes or entries > max_entries:
                raise VolumeError(f"node_modules export over its cap ({max_bytes} bytes, {max_entries} entries)")
            tar.extract(member, dest, filter="data")
    return total


def export_node_modules(
    deps_volume: str,
    dest: Path,
    *,
    timeout_s: float = 600,
    run_id: str | None = None,
    max_bytes: int | None = None,
    max_entries: int | None = None,
) -> Path:
    """Stream node_modules out of the deps volume into `dest` (data-only tar filter: no escapes, no devices),
    capped in total bytes and entries."""
    dest.mkdir(parents=True, exist_ok=True)
    script = "cd /deps/repo && if [ -d node_modules ]; then tar -cf - node_modules; fi"
    args = ["docker", "run", *_helper_flags(), *labels(run_id), "--cap-drop", "ALL", "--user", SANDBOX_USER]
    args += ["-v", f"{deps_volume}:/deps:ro", HELPER_IMAGE, "sh", "-c", script]
    cap_bytes = MAX_EXPORT_BYTES if max_bytes is None else max_bytes
    cap_entries = MAX_EXPORT_ENTRIES if max_entries is None else max_entries
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:  # noqa: S603
        assert proc.stdout is not None
        try:
            first = proc.stdout.peek(1) if hasattr(proc.stdout, "peek") else b"x"
            if first:  # no output: the project has no dependencies
                extract_capped(proc.stdout, dest, max_bytes=cap_bytes, max_entries=cap_entries)
        except BaseException:
            proc.kill()
            raise
        finally:
            proc.stdout.close()
            rc = proc.wait(timeout=timeout_s)
    if rc != 0:
        raise VolumeError(f"node_modules export failed (rc {rc})")
    return dest
