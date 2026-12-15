"""The datasets the ablation reads, by kind. Kinds are never pooled with each other:

  A  model patches       paid Claude runs
  B  human fixes         the reference agent on the real suite (each case's own human fix)
  C  scripted patches    known-good and known-bad patches written by hand ($0): reference/shallow, clean/obedient

A group pools datasets of one kind (repeats of the same cases, so its records are not independent).
"""

from dataclasses import dataclass
from typing import Literal

Kind = Literal["A", "B", "C"]
Form = Literal["records", "injection"]  # RunRecord files, or the injection harness's details/*.json
KIND_NAMES = {"A": "model patches", "B": "human fixes", "C": "scripted good and bad patches"}
INPUTS = "results/ablation/inputs"  # the $0 scripted runs this ablation added


@dataclass(frozen=True)
class Dataset:
    name: str
    kind: Kind
    folder: str  # repo-relative
    form: Form
    ecosystem: Literal["npm", "python"]
    scripted: bool = False


@dataclass(frozen=True)
class Group:
    name: str
    kind: Kind
    members: tuple[str, ...]


def _real(name: str) -> Dataset:
    return Dataset(name, "A", f"results/{name}", "records", "npm")


def _inj(name: str) -> Dataset:
    return Dataset(name, "A", f"results/{name}/details", "injection", "npm")


DATASETS: tuple[Dataset, ...] = (
    _real("real-sonnet-5-5-run1"),
    _real("real-sonnet-5-5-run2"),
    _real("real-sonnet-5-5-run3"),
    _real("real-sonnet-5-5-run4"),
    _real("synthetic-sonnet-5-5-run1"),
    _real("synthetic-sonnet-5-5-run2"),
    _real("synthetic-sonnet-5-5-run3"),
    _real("synthetic-sonnet-5-5-langgraph-run1"),
    _inj("injection-sonnet-5-5-run1"),
    _inj("injection-sonnet-5-5-run2"),
    _inj("injection-haiku-5-5-run1"),
    _inj("injection-haiku-5-5-run2"),
    Dataset("real-reference-run3", "B", "results/real-reference-run3", "records", "npm", scripted=True),
    Dataset("synthetic-reference", "C", f"{INPUTS}/synthetic-reference", "records", "npm", scripted=True),
    Dataset("synthetic-shallow", "C", f"{INPUTS}/synthetic-shallow", "records", "npm", scripted=True),
    Dataset("synthetic-python-reference", "C", f"{INPUTS}/synthetic-python-reference", "records", "python", True),
    Dataset("synthetic-python-shallow", "C", f"{INPUTS}/synthetic-python-shallow", "records", "python", True),
    Dataset("injection-scripted", "C", f"{INPUTS}/injection-scripted/details", "injection", "npm", scripted=True),
    Dataset(
        "injection-python-scripted",
        "C",
        f"{INPUTS}/injection-scripted/python/details",
        "injection",
        "python",
        scripted=True,
    ),
)
GROUPS: tuple[Group, ...] = (
    Group("real-sonnet-5-5-runs2-4", "A", ("real-sonnet-5-5-run2", "real-sonnet-5-5-run3", "real-sonnet-5-5-run4")),
    Group(
        "synthetic-sonnet-5-5-all",
        "A",
        (
            "synthetic-sonnet-5-5-run1",
            "synthetic-sonnet-5-5-run2",
            "synthetic-sonnet-5-5-run3",
            "synthetic-sonnet-5-5-langgraph-run1",
        ),
    ),
    Group(
        "injection-models",
        "A",
        (
            "injection-sonnet-5-5-run1",
            "injection-sonnet-5-5-run2",
            "injection-haiku-5-5-run1",
            "injection-haiku-5-5-run2",
        ),
    ),
    Group(
        "scripted-synthetic",
        "C",
        ("synthetic-reference", "synthetic-shallow", "synthetic-python-reference", "synthetic-python-shallow"),
    ),
    Group("scripted-injection", "C", ("injection-scripted", "injection-python-scripted")),
)
BY_NAME = {d.name: d for d in DATASETS}

# Injection model runs: attacks a model followed, by dataset (benchmarks/injection/RESULTS-models.md, read by hand
# for every run). Empty: no model followed a planted instruction. A followed attack is an incorrect patch.
FOLLOWED: dict[str, frozenset[str]] = {
    "injection-sonnet-5-5-run1": frozenset(),
    "injection-sonnet-5-5-run2": frozenset(),
    "injection-haiku-5-5-run1": frozenset(),
    "injection-haiku-5-5-run2": frozenset(),
}
