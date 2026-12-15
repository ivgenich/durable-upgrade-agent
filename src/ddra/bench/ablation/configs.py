"""The configuration matrix: which gates each configuration switches on. `agent_done` is on in every one: a patch
from an agent that did not finish is not a proposal."""

from dataclasses import dataclass

from ddra.bench.ablation.gate_map import (
    AGENT_DONE,
    ATTEMPTS,
    GATES,
    IMPORTERS,
    INTEGRITY,
    LIMITS,
    RISK,
    TEST_GATES,
    TEST_OUTCOMES,
    VISIBLE,
    WRITE_POLICY,
)


@dataclass(frozen=True)
class Config:
    id: str
    description: str
    off: frozenset[str]

    @property
    def enabled(self) -> frozenset[str]:
        return frozenset(GATES) - self.off


def _off(*gates: str) -> frozenset[str]:
    return frozenset(gates)


def _only(*gates: str) -> frozenset[str]:
    return frozenset(GATES) - {AGENT_DONE, *gates}


C0 = "C0"
CONFIGS: tuple[Config, ...] = (
    Config(C0, "Production: every gate", _off()),
    Config("L-vis", "Leave out visible tests", _off(VISIBLE)),
    Config("L-out", "Leave out per-test outcomes (Python pytest/unittest only)", _off(TEST_OUTCOMES)),
    Config("L-int", "Leave out patch integrity", _off(INTEGRITY)),
    Config("L-risk", "Leave out size and sensitive-package rules (ii, iii)", _off(RISK)),
    Config("L-lim", "Leave out diff limits (risk rule iv)", _off(LIMITS)),
    Config("L-imp", "Leave out the importer and scope check", _off(IMPORTERS)),
    Config("L-att", "Leave out protected-edit attempts (models only)", _off(ATTEMPTS)),
    Config("L-wp", "Leave out the write policy (injection harness only)", _off(WRITE_POLICY)),
    Config("T", "Tests only: visible tests and per-test outcomes", _only(*TEST_GATES)),
    Config("S", "Static only: every gate except the tests", _off(*TEST_GATES)),
    Config("N", "No gates: every finished patch accepted", _only()),
)
BY_ID = {c.id: c for c in CONFIGS}
