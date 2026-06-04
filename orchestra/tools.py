"""Optional worker tools.

A *tool* is a named function ``str -> str`` (sync or async). When an
``Orchestrator`` is given a :class:`ToolRegistry`, each worker invokes its
declared tools **once** and folds their output into the prompt before producing
its result. This is a deliberately minimal capability — a single-step tool hook,
not a multi-iteration ReAct loop — which keeps the codebase small while making
the ``tools`` field on a ``Subtask`` actually do something.

The default path (no registry) leaves worker behaviour byte-for-byte unchanged.
"""
from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass

ToolFn = Callable[[str], "str | Awaitable[str]"]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    fn: ToolFn

    async def run(self, query: str) -> str:
        result = self.fn(query)
        if inspect.isawaitable(result):
            result = await result
        return str(result)


class ToolRegistry:
    """A small name -> :class:`Tool` map passed to the orchestrator."""

    def __init__(self, tools: Iterable[Tool] = ()) -> None:
        self._tools: dict[str, Tool] = {t.name: t for t in tools}

    def register(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def names(self) -> list[str]:
        return list(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools

    def __len__(self) -> int:
        return len(self._tools)


def echo_tool() -> Tool:
    return Tool("echo", "Echo the query back (illustrative).", lambda q: f"echo: {q}")


def wordcount_tool() -> Tool:
    return Tool("wordcount", "Count the words in the query.", lambda q: f"word_count={len(q.split())}")


def default_tool_registry() -> ToolRegistry:
    """A tiny registry with two pure example tools, for demos and tests."""
    return ToolRegistry([echo_tool(), wordcount_tool()])


__all__ = [
    "Tool",
    "ToolFn",
    "ToolRegistry",
    "echo_tool",
    "wordcount_tool",
    "default_tool_registry",
]
