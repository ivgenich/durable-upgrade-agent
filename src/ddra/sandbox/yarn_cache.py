"""Read back the tarballs yarn v1 kept in its cache for one package name (sandbox.yarn_bundled proves them).

yarn runs with `--cache-folder /sandbox/.yarn-cache` (sandbox.installers), in the run's deps volume, and keeps each
fetched tarball as `v6/<entry>/node_modules/<name>/.yarn-tarball.tgz`. Nothing here is trusted: the caller only
uses a tarball whose hash matches the yarn.lock integrity. The reads run in the read-only helper container with no
network, and each tarball is capped in size.
"""

import subprocess

from ddra.sandbox.install_record import helper_argv

MAX_TARBALL_BYTES = 256 * 1024 * 1024
MAX_TARBALLS = 16
_CACHE = "/deps/.yarn-cache/v6"
_LIST = f'for f in {_CACHE}/*/node_modules/"$1"/.yarn-tarball.tgz; do [ -f "$f" ] && printf "%s\\0" "$f"; done; true'
_READ = f'head -c {MAX_TARBALL_BYTES + 1} "$1"'


def read_tarballs(volume: str, name: str, *, run_id: str | None = None) -> list[bytes]:
    """The cached tarballs for `name` (several when yarn fetched several versions); [] when there are none."""
    args = helper_argv(volume, run_id)
    listed = subprocess.run([*args, "sh", "-c", _LIST, "sh", name], capture_output=True, timeout=120, check=False)  # noqa: S603
    if listed.returncode != 0:
        raise RuntimeError(f"listing the yarn cache for {name[:100]!r} failed (rc {listed.returncode})")
    paths = [p.decode("utf-8", "surrogateescape") for p in listed.stdout.split(b"\0") if p]
    if len(paths) > MAX_TARBALLS:
        return []  # nothing is proven, so the packages stay refused
    out: list[bytes] = []
    for path in paths:
        got = subprocess.run([*args, "sh", "-c", _READ, "sh", path], capture_output=True, timeout=300, check=False)  # noqa: S603
        if got.returncode != 0:
            raise RuntimeError(f"reading a cached tarball for {name[:100]!r} failed (rc {got.returncode})")
        if len(got.stdout) <= MAX_TARBALL_BYTES:
            out.append(got.stdout)
    return out
