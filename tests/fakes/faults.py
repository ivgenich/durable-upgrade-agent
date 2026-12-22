"""Fault rules applied per request, matched by route name (fnmatch pattern, e.g. "graphql.*")."""

import random
from dataclasses import dataclass
from enum import StrEnum
from fnmatch import fnmatchcase


class FaultKind(StrEnum):
    DROP_RESPONSE_AFTER_APPLY = "drop_response_after_apply"  # write happens, client sees a transport error
    FAIL_BEFORE_APPLY = "fail_before_apply"  # 5xx, nothing written
    QUIET_RATE_LIMIT = "quiet_rate_limit"  # secondary limit: a 403 with no rate-limit header, only the message
    RATE_LIMIT = "rate_limit"  # secondary limit: 403/429 with Retry-After, nothing written
    PRIMARY_RATE_LIMIT = "primary_rate_limit"  # hourly quota used up: 403/429, x-ratelimit-remaining 0, no Retry-After


@dataclass
class FaultRule:
    kind: FaultKind
    route: str
    times: int | None = 1  # how many times it may fire; None = every match
    at_match: int | None = None  # fire only on the k-th match (1-based); overrides `times`
    probability: float = 1.0  # drawn from the seeded RNG, for deterministic chaos runs
    status: int = 502
    retry_after: int = 60
    reset_in: int = 60  # PRIMARY_RATE_LIMIT: x-ratelimit-reset is now + reset_in (epoch seconds)
    error: str = "timeout"  # for DROP_RESPONSE_AFTER_APPLY: "timeout" | "connect"
    hang_seconds: float = 30.0  # out of process (asgi.py): how long to hold the applied request before a 504
    matches: int = 0
    fired: int = 0

    def exhausted(self) -> bool:
        if self.at_match is not None:
            return self.matches >= self.at_match
        return self.times is not None and self.fired >= self.times


class Faults:
    def __init__(self, seed: int = 0) -> None:
        self.rules: list[FaultRule] = []
        self._rng = random.Random(seed)  # noqa: S311 - determinism, not security

    def add(self, rule: FaultRule) -> FaultRule:
        self.rules.append(rule)
        return rule

    def drop_response_after_apply(
        self,
        route: str,
        *,
        times: int | None = 1,
        at_match: int | None = None,
        error: str = "timeout",
        hang_seconds: float = 30.0,
    ) -> FaultRule:
        if error not in {"timeout", "connect"}:
            raise ValueError(f"error must be 'timeout' or 'connect', not {error!r}")
        kind = FaultKind.DROP_RESPONSE_AFTER_APPLY
        return self.add(FaultRule(kind, route, times, at_match, error=error, hang_seconds=hang_seconds))

    def fail_before_apply(
        self, route: str, *, status: int = 502, times: int | None = 1, at_match: int | None = None
    ) -> FaultRule:
        return self.add(FaultRule(FaultKind.FAIL_BEFORE_APPLY, route, times, at_match, status=status))

    def rate_limit(
        self,
        route: str,
        *,
        status: int = 403,
        retry_after: int = 60,
        times: int | None = 1,
        at_match: int | None = None,
    ) -> FaultRule:
        if status not in {403, 429}:
            raise ValueError("GitHub rate limits answer 403 or 429")
        rule = FaultRule(FaultKind.RATE_LIMIT, route, times, at_match, status=status, retry_after=retry_after)
        return self.add(rule)

    def primary_rate_limit(
        self,
        route: str,
        *,
        status: int = 403,
        reset_in: int = 60,
        times: int | None = 1,
        at_match: int | None = None,
    ) -> FaultRule:
        """The hourly quota is used up: GitHub sends no Retry-After, only x-ratelimit-remaining 0 and the reset time."""
        if status not in {403, 429}:
            raise ValueError("GitHub rate limits answer 403 or 429")
        rule = FaultRule(FaultKind.PRIMARY_RATE_LIMIT, route, times, at_match, status=status, reset_in=reset_in)
        return self.add(rule)

    def clear(self) -> None:
        self.rules.clear()

    def pick(self, route: str) -> FaultRule | None:
        """The first rule that fires for this request. Every matching live rule counts the match."""
        chosen: FaultRule | None = None
        for rule in self.rules:
            if rule.exhausted() or not fnmatchcase(route, rule.route):
                continue
            rule.matches += 1
            if chosen is not None:
                continue
            if rule.at_match is not None and rule.matches != rule.at_match:
                continue
            if rule.probability < 1.0 and self._rng.random() >= rule.probability:
                continue
            rule.fired += 1
            chosen = rule
        return chosen
