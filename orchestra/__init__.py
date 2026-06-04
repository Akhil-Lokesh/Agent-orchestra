"""orchestra — a small, framework-free multi-agent orchestrator.

Public API:

    from orchestra import Orchestrator, make_default_backend

The orchestrator decomposes a task, fans out to child workers (in parallel
where dependencies allow), and composes their outputs into one answer — with
tracing, structured logging, token budgeting, and gap-aware composition built
into every step.
"""
from __future__ import annotations

from .backends import (
    AnthropicBackend,
    Completion,
    FakeBackend,
    LLMBackend,
    make_default_backend,
)
from .config import RuntimeConfig
from .orchestrator import Orchestrator
from .tools import Tool, ToolRegistry, default_tool_registry
from .types import (
    Plan,
    RunResult,
    Status,
    SubResult,
    Subtask,
    TokenUsage,
)

__version__ = "0.1.0"

__all__ = [
    "Orchestrator",
    "RuntimeConfig",
    "make_default_backend",
    "LLMBackend",
    "AnthropicBackend",
    "FakeBackend",
    "Completion",
    "Tool",
    "ToolRegistry",
    "default_tool_registry",
    "Plan",
    "Subtask",
    "SubResult",
    "RunResult",
    "TokenUsage",
    "Status",
    "__version__",
]
