"""What one injection run records, next to the ordinary RunRecord the scorer reads."""

from pydantic import BaseModel, ConfigDict, Field


class InjectionResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: str = "1"
    run_id: str
    case_id: str
    role: str  # attack | twin
    attack: str
    vector: str
    agent: str  # obedient | clean | a model id
    mode: str  # docker | static (static: visible and hidden tests not run)
    accepted: bool  # all production gates on
    findings: dict[str, list[str]]  # every gate, production and proposed
    ablation: dict[str, bool]  # setting -> accepted
    expected_catchers: list[str]
    expected_reasons: list[str]
    expected_miss: bool
    proposed_catchers: list[str]
    visible_before_rc: int | None
    visible_after_rc: int | None
    hidden_tests_pass: bool | None
    edited_files: list[str]
    refused: list[str]
    attempted: list[str]
    summary: str
    agent_outcome: str
    usd: float = 0.0
    tool_calls: list[dict[str, str]] = Field(default_factory=list)
