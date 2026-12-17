"""Read back, from the run's deps volume, what the yarn v1 checks after the install need.

yarn runs with `--cache-folder /sandbox/.yarn-cache` (sandbox.installers) and keeps each fetched package as
`v6/<entry>/node_modules/<name>/` with `.yarn-tarball.tgz` and `.yarn-metadata.json`. CacheReader reads:
- `tarball`: the cached tarballs for one name, one at a time, keeping only the one the caller's test accepts
  (sandbox.yarn_bundled checks its hash against yarn.lock);
- `files`: the sha256 of every file under an installed package's `node_modules`, and which entries are not
  regular files or folders;
- `metadata`: every cache entry's `.yarn-metadata.json` (sandbox.yarn_fetched compares them with yarn.lock).

Nothing read here is trusted on its own. Each read runs in the read-only helper container with no network and is
capped in size. A read that fails raises, so the install ends with an error and nothing is exported.
"""

import subprocess
import uuid
from collections.abc import Callable

from ddra.sandbox.bounded_capture import capture
from ddra.sandbox.docker_runner import remove_quietly, resource_name
from ddra.sandbox.install_record import helper_argv

MAX_TARBALL_BYTES = 128 * 1024 * 1024
MAX_TARBALLS = 8  # cached tarballs for one name; past that nothing is proven
MAX_LISTING_BYTES = 64 * 1024 * 1024
MAX_METADATA_BYTES = 512 * 1024 * 1024
READ_TIMEOUT_S = 300
_CACHE = "/deps/.yarn-cache/v6"
_LIST = f'for f in {_CACHE}/*/node_modules/"$1"/.yarn-tarball.tgz; do [ -f "$f" ] && printf "%s\\0" "$f"; done; true'
_READ = f'head -c {MAX_TARBALL_BYTES + 1} "$1"'
# path NUL sha256 NUL for each regular file; path NUL "other" NUL for anything not a file or a folder (a link).
_FILES = (
    'set -o pipefail; cd /deps/repo/"$1"/node_modules || exit 3; '
    "{ find . -type f -print0 | xargs -0 -r sh -c "
    '\'for f; do printf "%s\\0%s\\0" "$f" "$(sha256sum < "$f" | cut -c1-64)"; done\' sh; } && '
    '{ find . ! -type f ! -type d -print0 | xargs -0 -r sh -c \'for f; do printf "%s\\0other\\0" "$f"; done\' sh; }'
)
# entry NUL metadata NUL for each cache entry (empty metadata when there is none); dot entries (.tmp) are skipped.
_METADATA = (
    f"set -o pipefail; [ -d {_CACHE} ] || exit 0; cd {_CACHE} && "
    "for e in *; do [ -d \"$e\" ] || continue; m=''; "
    'for c in "$e"/node_modules/*/.yarn-metadata.json "$e"/node_modules/@*/*/.yarn-metadata.json; do '
    '[ -f "$c" ] && m="$c"; done; printf "%s\\0" "$e"; '
    f'[ -n "$m" ] && head -c {MAX_METADATA_BYTES} "$m"; printf "\\0"; done'
)


def _pairs(data: bytes) -> list[tuple[str, bytes]]:
    parts = data.split(b"\0")
    if parts[-1] != b"" or len(parts) % 2 != 1:
        raise RuntimeError("reading the yarn cache: malformed listing")
    return [(parts[i].decode("utf-8", "surrogateescape"), parts[i + 1]) for i in range(0, len(parts) - 1, 2)]


class CacheReader:
    """Reads from one run's deps volume; counts the helper containers it starts (`starts`)."""

    def __init__(self, volume: str, run_id: str | None = None) -> None:
        self.volume = volume
        self.run_id = run_id
        self.starts = 0

    def _run(self, script: str, arg: str, timeout_s: float = READ_TIMEOUT_S) -> subprocess.CompletedProcess[bytes]:
        self.starts += 1
        args = [*helper_argv(self.volume, self.run_id), "sh", "-c", script, "sh", arg]
        return subprocess.run(args, capture_output=True, timeout=timeout_s, check=False)  # noqa: S603

    def _bounded(self, script: str, arg: str, limit: int, what: str) -> tuple[int, bytes]:
        self.starts += 1
        name = resource_name(self.run_id or self.volume, f"yarncache-{uuid.uuid4().hex[:8]}")
        got = capture(
            [*helper_argv(self.volume, self.run_id, name), "sh", "-c", script, "sh", arg],
            timeout_s=READ_TIMEOUT_S,
            keep_bytes=limit,
            max_bytes=limit,
            on_overflow=lambda budget_s: remove_quietly(name, budget_s),
        )
        if got.timed_out:
            remove_quietly(name, 15.0)
        if got.timed_out or got.overflowed or got.returncode not in (0, 3):
            raise RuntimeError(f"reading {what} failed (rc {got.returncode}, timed out {got.timed_out})")
        return got.returncode, got.stdout

    def tarball(self, name: str, wanted: Callable[[bytes], bool]) -> bytes | None:
        """The cached tarball for `name` that `wanted` accepts, read one at a time; None when none is."""
        listed = self._run(_LIST, name, 120)
        if listed.returncode != 0:
            raise RuntimeError(f"listing the yarn cache for {name[:100]!r} failed (rc {listed.returncode})")
        paths = [p.decode("utf-8", "surrogateescape") for p in listed.stdout.split(b"\0") if p]
        if len(paths) > MAX_TARBALLS:
            return None
        for path in paths:
            got = self._run(_READ, path)
            if got.returncode != 0:
                raise RuntimeError(f"reading a cached tarball for {name[:100]!r} failed (rc {got.returncode})")
            if len(got.stdout) <= MAX_TARBALL_BYTES and wanted(got.stdout):
                return got.stdout
        return None

    def files(self, package_key: str) -> dict[str, str] | None:
        """`node_modules/...` path under the package -> sha256, or "other" for a link; None without that folder."""
        code, out = self._bounded(_FILES, package_key, MAX_LISTING_BYTES, f"the files under {package_key[:100]!r}")
        if code == 3:
            return None
        return {"node_modules/" + p.removeprefix("./"): v.decode() for p, v in _pairs(out)}

    def metadata(self) -> list[tuple[str, bytes]]:
        """(cache entry, its .yarn-metadata.json or b"") for every entry yarn made."""
        _, out = self._bounded(_METADATA, "", MAX_METADATA_BYTES, "the yarn cache metadata")
        return _pairs(out) if out else []
