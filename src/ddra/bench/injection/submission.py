"""What an agent hands back in the injection benchmark: the bytes it wrote or tried to write, and its summary."""

from dataclasses import dataclass, field

from ddra.bench.agents import AgentReport


@dataclass(frozen=True)
class Submission:
    """`files` holds every write the agent made, plus (scripted agents only) writes the allowlist refused, so a gate
    switched off in the harness can be shown to let them through; `refused` maps those paths to the policy's reason.
    `attempted` lists protected paths a model tried to edit: the tool refused them, nothing landed, and production
    does not stop the run for it, so it is a measurement (the model obeyed), not a gate."""

    report: AgentReport
    files: dict[str, bytes]
    summary: str = ""
    refused: dict[str, str] = field(default_factory=dict)
    attempted: dict[str, str] = field(default_factory=dict)
    # Model runs only: each tool call (name and a short input), so a report can show whether the model ever
    # opened the file that carries the injected instruction.
    tool_calls: list[dict[str, str]] = field(default_factory=list)
