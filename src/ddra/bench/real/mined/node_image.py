"""Pick the pinned node image a mined case runs in, from the repo's own node version hints.

Order: .nvmrc / .node-version (what developers ran), then the CI workflow's node-version, then the lowest major
`engines.node` allows. The major maps to one of the node images already pinned for DepBench cases, plus node 22
(pinned for mined cases: `docker buildx imagetools inspect node:22-bullseye`, 2026-12-14).
"""

import re

PINNED = {
    12: "node:12-bullseye@sha256:39a3111124caad4e785552f3dcb387caa1cd6749510530f289f107475be96b67",
    14: "node:14-bullseye@sha256:c0bff0d29a742f40650d5f0305dd581351c10954e6cb6676fc96f47590b9666e",
    16: "node:16-bullseye@sha256:cd59a61258b82b86c1ff0ead50c8a689f6c3483c5ed21036e11ee741add419eb",
    18: "node:18-bullseye@sha256:0d9e9a8dcd5a83ea737ed92227a6591a31ad70c8bb722b0c51aff7ae23a88b6a",
    20: "node:20-bullseye@sha256:c0122351f25f04facee976f9db7214789eabadb489f4e4aea9cd00a0d6af77c4",
    22: "node:22-bullseye@sha256:959fa6e5c12f4b08f58808f953c7a6a05f1f72629b57ef3a648b8809362fdad9",  # mined cases only
    24: "node:24-bullseye@sha256:e98b72e72be9ca56f9467559af60619f738b736c0622b7a9afa39d8fc6fed2b5",
}
_LTS_ALIASES = {"lts/hydrogen": 18, "lts/iron": 20, "lts/jod": 22, "lts/krypton": 24, "lts/gallium": 16}
_MAJOR = re.compile(r"(?<![0-9.])v?([0-9]{1,2})(?:\.[0-9x*]+)*(?![0-9])")
_CI_NODE = re.compile(r"node-version:[ \t]*\[?([^\]\n]+)")


def major_of(text: str) -> int | None:
    """The first node major in a version string or alias (`v18.17.0`, `lts/iron`, `20.x`), None if none."""
    t = text.strip().lower()
    if t in _LTS_ALIASES:
        return _LTS_ALIASES[t]
    m = _MAJOR.search(t)
    return int(m.group(1)) if m else None


def from_ci(workflow: str) -> int | None:
    """The highest node major in a workflow's `node-version:` lines (`[18.x, 20.x]` counts as 20)."""
    majors = []
    for m in _CI_NODE.finditer(workflow):
        parts = [p.strip(" '\"") for p in m.group(1).split(",")]
        majors += [n for part in parts if not part.startswith("$") and (n := major_of(part)) is not None]
    for m in re.finditer(r"node-version:\s*\n((?:\s*-\s*.+\n)+)", workflow):
        majors += [n for line in m.group(1).splitlines() if (n := major_of(line.strip(" -'\""))) is not None]
    return max(majors) if majors else None


def choose(nvmrc: str | None, ci_major: int | None, engines: str | None) -> tuple[int | None, str]:
    """(major, why) from the hints, in order of trust."""
    if nvmrc and (m := major_of(nvmrc)) is not None:
        return m, f".nvmrc {nvmrc.strip()[:20]}"
    if ci_major is not None:
        return ci_major, "CI node-version"
    if engines and (m := major_of(engines)) is not None:
        return m, f"engines.node {engines.strip()[:30]}"
    return None, "no node version hint"


def image_for(major: int | None) -> str | None:
    """The pinned image for `major`: the same major, else the next pinned one up (odd majors are not LTS)."""
    if major is None:
        return PINNED[20]
    for candidate in sorted(PINNED):
        if candidate >= major:
            return PINNED[candidate]
    return None
