"""The one source build we allow: a package that has no wheel, whose name, version and hash are the same in the
base branch as in the PR. Anything new or changed with no wheel is still `needs_build` (NEEDS_HUMAN).

Why this one: the base branch already builds that exact file in its own CI on every push, so building it here adds
no code the repository did not already run. It is still third-party build code (setup.py, a build backend), so it
runs alone: a separate container with `--network none`, no secrets, the same hardening as every other container,
and only the pinned setuptools of our image as its backend (`--no-build-isolation`; a package that needs another
backend fails to build and stays `needs_build`).

  host (preflight)    allowed() -> the pins that may be built: unchanged from base and pinned by a sha256 hash
  install container   FETCH_SCRIPT, through the PyPI-only proxy: for each allowed pin with no wheel among its
                      hashes, download the sdist from files.pythonhosted.org and check its sha256; write a copy of
                      each requirements file without those lines (uv: a --no-install-package list); then the
                      normal install, wheels only
  build container     `--network none`, the deps volume READ-ONLY: `pip wheel --no-deps --no-build-isolation
                      --no-index` on each fetched sdist into an empty volume of its own (OUT_DIR)
  install-built       `--network none`: VERIFY_SCRIPT checks every wheel against the pins (name, version, one
                      each, nothing else), then the wheels are installed with no index
"""

import inspect
import shlex
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass

from ddra.ecosystems.python import requirements as reqs
from ddra.ecosystems.python.layout import Layout

NEEDS_BUILD_MARK = "ddra: needs_build"  # in an install's output: a package needed a build that was not allowed
FILES_PREFIX = "https://files.pythonhosted.org/packages/"
SDIST_DIR = "/sandbox/.ddra-sdists"
REQ_DIR = "/sandbox/.ddra-req"  # requirements files without the lines of the packages built from source
MAX_PINS = 400


@dataclass(frozen=True)
class Pin:
    name: str  # normalised
    version: str
    hashes: tuple[str, ...]  # "sha256:<hex>"
    url: str = ""  # uv.lock gives the sdist's URL; for pip the fetch script looks it up in the simple index

    def as_list(self) -> list[object]:
        return [self.name, self.version, list(self.hashes), self.url]

    @classmethod
    def from_list(cls, row: list[object]) -> Pin:
        name, version, hashes, url = row
        return cls(str(name), str(version), tuple(str(h) for h in hashes), str(url))  # type: ignore[attr-defined]


def _uv_sdists(lock: bytes) -> set[Pin]:
    try:
        doc = tomllib.loads(lock.decode("utf-8"))
    except UnicodeDecodeError, tomllib.TOMLDecodeError:
        return set()
    out: set[Pin] = set()
    for entry in doc.get("package", []):
        sdist = entry.get("sdist") if isinstance(entry, dict) else None
        if entry.get("wheels") or not isinstance(sdist, dict):
            continue
        url, digest = str(sdist.get("url", "")), str(sdist.get("hash", ""))
        if url.startswith(FILES_PREFIX) and digest.startswith("sha256:") and len(digest) == 71:
            out.add(Pin(reqs.normalize(str(entry.get("name", ""))), str(entry.get("version", "")), (digest,), url))
    return out


def _pip_pins(texts: Iterable[bytes]) -> set[Pin]:
    out: set[Pin] = set()
    for text in texts:
        for line in reqs.requirements(text.decode("utf-8", errors="replace")):
            hashes = tuple(sorted(h for h in line.hashes if h.startswith("sha256:")))
            if line.version is not None and not line.direct and hashes:
                out.add(Pin(line.name, line.version, hashes))
    return out


def allowed(layout: Layout, base: dict[str, bytes], head: dict[str, bytes]) -> list[Pin]:
    """Pins that may be built from source: in head's install inputs, hashed, and identical in base's.
    `base` / `head`: the install input files (repo path -> bytes) of each side."""
    if layout.kind == "uv":
        found = _uv_sdists(head.get("uv.lock", b"")) & _uv_sdists(base.get("uv.lock", b""))
    else:
        files = layout.requirement_files
        texts = [head.get(f, b"").decode("utf-8", errors="replace") for f in files]
        if any(isinstance(line, reqs.OptionLine) for text in texts for line in reqs.parse(text)):
            return []  # the fetch script filters a copy of each file; a relative -r/-c in a copy would point wrong
        found = _pip_pins(head.get(f, b"") for f in files) & _pip_pins(base.get(f, b"") for f in files)
    return sorted(found, key=lambda p: (p.name, p.version))[:MAX_PINS]


# Runs in the install container (stdlib only, `python -I`), with the proxy in HTTPS_PROXY. argv: the requirement
# files to filter. DDRA_SDISTS: JSON list of [name, version, [hashes], url]. Prints nothing on success. The
# requirement files are read with the same `logical_lines` the audit uses (its source is embedded below), so the
# filtered copy and the audit cannot disagree about where a line starts.
FETCH_SCRIPT = (
    r"""
import hashlib, json, os, re, sys, urllib.request
pins = json.loads(os.environ.get("DDRA_SDISTS", "[]"))
SD, RQ, PREFIX = "@SD@", "@RQ@", "@PREFIX@"
os.makedirs(SD, exist_ok=True); os.makedirs(RQ, exist_ok=True)
@COMMENT_AT@
@LOGICAL_LINES@
def get(url, accept=None):
    req = urllib.request.Request(url, headers={"Accept": accept} if accept else {})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read(50_000_000)
built = []
for name, version, hashes, url in pins:
    want = {h.split(":", 1)[1] for h in hashes}
    if not url:
        index = json.loads(get("https://pypi.org/simple/%s/" % name, "application/vnd.pypi.simple.v1+json"))
        files = [f for f in index.get("files", []) if f.get("hashes", {}).get("sha256") in want]
        if not files or any(f["filename"].endswith(".whl") for f in files):
            continue
        url = files[0]["url"]
    if not url.startswith(PREFIX) or not re.fullmatch(r"[A-Za-z0-9_.+-]+\.(tar\.gz|zip)", url.rsplit("/", 1)[-1]):
        sys.exit("ddra: sdist url not on files.pythonhosted.org: " + url)
    data = get(url)
    if hashlib.sha256(data).hexdigest() not in want:
        sys.exit("ddra: sdist hash mismatch for " + name)
    with open(os.path.join(SD, url.rsplit("/", 1)[-1]), "wb") as f:
        f.write(data)
    built.append([name, version])
norm = lambda s: re.sub(r"[-_.]+", "-", s).lower()
names = {norm(n) for n, _ in built}
for i, path in enumerate(sys.argv[1:]):
    with open(path, encoding="utf-8") as f:
        lines = logical_lines(f.read())
    keep = []
    for line in lines:
        m = re.match(r"([A-Za-z0-9][A-Za-z0-9._-]*)", line)
        if m and not line.startswith("-") and norm(m.group(1)) in names:
            continue
        keep.append(line)
    with open(os.path.join(RQ, "%d.txt" % i), "w", encoding="utf-8") as f:
        f.write("\n".join(keep) + "\n")
with open(os.path.join(SD, "built.json"), "w") as f:
    json.dump(built, f)
with open(os.path.join(SD, "built.txt"), "w") as f:
    f.write(" ".join("--no-install-package " + n for n, _ in built))
""".replace("@SD@", SDIST_DIR)
    .replace("@RQ@", REQ_DIR)
    .replace("@PREFIX@", FILES_PREFIX)
    .replace("@COMMENT_AT@", inspect.getsource(reqs.comment_at))
    .replace("@LOGICAL_LINES@", inspect.getsource(reqs.logical_lines))
)

OUT_DIR = "/out"  # the build's own empty volume: the only place the build container may write

# Runs before the built wheels are installed (stdlib only, `python -I`, no network): every file in OUT_DIR must be
# a wheel of a package the fetch built, at its pinned version, one each, and nothing else.
VERIFY_SCRIPT = r"""
import json, os, re, sys
norm = lambda s: re.sub(r"[-_.]+", "-", s).lower()
want = {(norm(n), v.lower()) for n, v in json.load(open("@SD@/built.json"))}
seen = set()
for f in sorted(os.listdir("@OUT@")):
    m = re.fullmatch(r"([A-Za-z0-9_.]+)-([A-Za-z0-9_.!+]+)(-[0-9][^-]*)?-[^-]+-[^-]+-[^-]+\.whl", f)
    key = (norm(m.group(1)), m.group(2).lower()) if m else None
    if key is None or key not in want or key in seen:
        sys.exit("ddra: the build produced a file that is not one of the pinned packages: " + f)
    seen.add(key)
if seen != want:
    sys.exit("ddra: the build did not produce a wheel for: " + ", ".join(sorted(n for n, _ in want - seen)))
""".replace("@SD@", SDIST_DIR).replace("@OUT@", OUT_DIR)


def build_script(build_venv: str) -> str:
    """The build container's script (`--network none`, the deps volume read-only): each fetched sdist -> a wheel
    in OUT_DIR, with our pinned setuptools and no index anywhere."""
    return (
        "set -e; "
        f'for f in {SDIST_DIR}/*.tar.gz {SDIST_DIR}/*.zip; do [ -f "$f" ] || continue; '
        f"{build_venv}/bin/python -I -m pip --isolated wheel --no-cache-dir --disable-pip-version-check --no-deps "
        f'--no-build-isolation --no-index -w {OUT_DIR} "$f"; done'
    )


def install_built_script(venv: str) -> str:
    """After the build (`--network none`, the deps volume writable, OUT_DIR read-only): check the wheels against
    the pins, then install them with no index."""
    script = shlex.quote(VERIFY_SCRIPT)
    return (
        f"set -e; [ -s {SDIST_DIR}/built.json ] && [ \"$(cat {SDIST_DIR}/built.json)\" != '[]' ] || exit 0; "
        f"python3 -I -c {script}; "
        f"uv pip install --no-config --offline --no-index --no-deps --python {venv}/bin/python {OUT_DIR}/*.whl"
    )
