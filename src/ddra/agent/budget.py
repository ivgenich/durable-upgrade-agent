"""Hard limits checked in code before every call. The dollar cap is the real limit; counts are backstops.

Before each model call the call's worst case is reserved: the service passes one derived from the price table,
the model, max_tokens and the counted input (workflows/reserve_steps.py); the benchmarks use the fixed
`worst_case_call_usd`. A call is refused if spent + its worst case would pass the cap.
"""

from dataclasses import dataclass

# The fixed per-call reservation of the benchmarks, and the charge recorded for a call no price applies to.
FIXED_CALL_USD = 0.4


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

    def check_llm_call(self) -> None:
        """The checks that need no price: stopped, or the call limit reached."""
        if self.stopped is not None:
            raise BudgetExceededError(self.stopped)
        if self.llm_calls >= self.max_llm_calls:
            raise BudgetExceededError(f"LLM call limit {self.max_llm_calls} reached")

    def reserve_llm_call(self, worst_case_usd: float | None = None) -> None:
        """`worst_case_usd`: this call's own worst case; None: the fixed `worst_case_call_usd`."""
        self.check_llm_call()
        worst = self.worst_case_call_usd if worst_case_usd is None else worst_case_usd
        if self.spent_usd + worst > self.max_usd:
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
