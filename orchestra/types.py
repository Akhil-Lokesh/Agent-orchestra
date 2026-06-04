"""Core data types shared across the orchestrator.

Keep these dependency-free so the orchestration logic stays portable and
trivially testable.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


class Status(str, Enum):
    OK = "ok"
    ERROR = "error"
    BUDGET_EXCEEDED = "budget_exceeded"
    SKIPPED = "skipped"


@dataclass
class TokenUsage:
    prompt: int = 0
    completion: int = 0

    @property
    def total(self) -> int:
        return self.prompt + self.completion

    def __add__(self, other: TokenUsage) -> TokenUsage:
        return TokenUsage(self.prompt + other.prompt, self.completion + other.completion)

    def as_dict(self) -> dict[str, int]:
        return {"prompt": self.prompt, "completion": self.completion, "total": self.total}


@dataclass
class Subtask:
    """One unit of work handed to a child agent."""
    id: str
    objective: str
    tools: list[str] = field(default_factory=list)
    budget: int = 0                       # per-child token budget (set by orchestrator)
    depends_on: list[str] = field(default_factory=list)  # ids that must finish first


@dataclass
class Plan:
    objective: str
    subtasks: list[Subtask]


@dataclass
class SubResult:
    """What a child agent returns to the orchestrator."""
    subtask_id: str
    objective: str
    status: Status
    output: str = ""
    error: str | None = None
    usage: TokenUsage = field(default_factory=TokenUsage)
    elapsed_s: float = 0.0


@dataclass
class RunResult:
    run_id: str
    objective: str
    answer: str
    sub_results: list[SubResult]
    usage: TokenUsage
    status: Status
    elapsed_s: float
    trace: dict[str, Any]


__all__ = [
    "new_id",
    "Status",
    "TokenUsage",
    "Subtask",
    "Plan",
    "SubResult",
    "RunResult",
]
