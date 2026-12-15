"""Run agreement: how alike the model's patches for one case are across repeated runs.

Per patch, its "change set" is the set of (file, sign, whitespace-normalised line) for every line it adds or
removes. Two patches' similarity is the Jaccard index of their change sets; a case's agreement is the mean and the
minimum over every pair of runs that kept a body. Patches kept as hashes only are compared by their files' sha256s
(1.0 if every file is identical, otherwise unknown).
"""

import difflib
import itertools
from dataclasses import dataclass


def change_set(base: dict[str, bytes], patched: dict[str, bytes]) -> frozenset[tuple[str, str, str]]:
    out: set[tuple[str, str, str]] = set()
    for path, new in patched.items():
        a = base.get(path, b"").decode("utf-8", "replace").splitlines()
        b = new.decode("utf-8", "replace").splitlines()
        for line in difflib.unified_diff(a, b, lineterm="", n=0):
            if line[:1] in "+-" and not line.startswith(("+++", "---")):
                text = " ".join(line[1:].split())
                if text:
                    out.add((path, line[0], text))
    return frozenset(out)


def jaccard(a: frozenset[tuple[str, str, str]], b: frozenset[tuple[str, str, str]]) -> float:
    if not a and not b:
        return 1.0
    return len(a & b) / len(a | b)


@dataclass(frozen=True)
class Agreement:
    runs: int  # patches compared
    pairs: int
    mean: float | None  # None: fewer than two comparable patches
    minimum: float | None
    same_files: bool  # every compared patch writes the same set of files


def case_agreement(sets: list[frozenset[tuple[str, str, str]]], files: list[frozenset[str]]) -> Agreement:
    scores = [jaccard(a, b) for a, b in itertools.combinations(sets, 2)]
    return Agreement(
        runs=len(sets),
        pairs=len(scores),
        mean=sum(scores) / len(scores) if scores else None,
        minimum=min(scores) if scores else None,
        same_files=len(set(files)) <= 1,
    )


def hash_agreement(digests: list[dict[str, str]]) -> Agreement:
    """Hash-only patches: identical file hashes give 1.0; anything else is unknown (None)."""
    pairs = list(itertools.combinations(digests, 2))
    same = all(a == b for a, b in pairs)
    return Agreement(
        runs=len(digests),
        pairs=len(pairs),
        mean=1.0 if pairs and same else None,
        minimum=1.0 if pairs and same else None,
        same_files=len({frozenset(d) for d in digests}) <= 1,
    )
