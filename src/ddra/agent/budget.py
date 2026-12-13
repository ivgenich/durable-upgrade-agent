"""Hard limits checked in code before every call. The dollar cap is the real limit; counts are backstops."""

from dataclasses import dataclass


class BudgetExceededError(RuntimeError):
    pass


@dataclass
class Budget:
    max_usd: float
    max_llm_calls: int
    max_tool_calls: int
    worst_case_call_usd: float
    spent_usd: float = 0.0
    llm_calls: int = 0
    tool_calls: int = 0
    stopped: str | None = None  # set by stop(): every later reservation fails with this reason

    def reserve_llm_call(self) -> None:
        if self.stopped is not None:
            raise BudgetExceededError(self.stopped)
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceededError(f"LLM call limit {self.max_llm_calls} reached")
        if self.spent_usd + self.worst_case_call_usd > self.max_usd:
            raise BudgetExceededError(f"next call could pass ${self.max_usd:.2f} (spent ${self.spent_usd:.4f})")
        self.llm_calls += 1

    def charge(self, usd: float) -> None:
        self.spent_usd += usd

    def stop(self, reason: str) -> None:
        self.stopped = reason

    def reserve_tool_call(self) -> None:
        if self.stopped is not None:
            raise BudgetExceededError(self.stopped)
        if self.tool_calls >= self.max_tool_calls:
            raise BudgetExceededError(f"tool call limit {self.max_tool_calls} reached")
        self.tool_calls += 1
