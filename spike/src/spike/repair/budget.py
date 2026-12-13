"""Hard limits enforced in code, outside the model. A call is refused before it is made."""

from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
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
    calls: list[dict[str, object]] = field(default_factory=list)

    def reserve_llm_call(self) -> None:
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceeded(f"LLM call limit {self.max_llm_calls} reached")
        if self.spent_usd + self.worst_case_call_usd > self.max_usd:
            raise BudgetExceeded(f"next call could exceed ${self.max_usd:.2f} (spent ${self.spent_usd:.4f})")
        self.llm_calls += 1

    def record_llm_call(self, record: dict[str, object], usd: float) -> None:
        self.spent_usd += usd
        self.calls.append({**record, "usd": round(usd, 5)})

    def reserve_tool_call(self) -> None:
        if self.tool_calls >= self.max_tool_calls:
            raise BudgetExceeded(f"tool call limit {self.max_tool_calls} reached")
        self.tool_calls += 1
