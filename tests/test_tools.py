"""Tests for the optional single-step tool hook. All offline."""
from __future__ import annotations

import pytest

from orchestra import Orchestrator, Tool, default_tool_registry
from orchestra.backends import FakeBackend


def test_registry_basics():
    r = default_tool_registry()
    assert "echo" in r and "wordcount" in r
    assert len(r) == 2
    assert set(r.names()) == {"echo", "wordcount"}
    assert r.get("missing") is None


@pytest.mark.asyncio
async def test_tool_run_supports_sync_and_async_fns():
    sync = Tool("s", "d", lambda q: f"S:{q}")
    assert await sync.run("x") == "S:x"

    async def af(q: str) -> str:
        return f"A:{q}"

    asy = Tool("a", "d", af)
    assert await asy.run("y") == "A:y"


@pytest.mark.asyncio
async def test_tool_output_is_folded_into_worker_prompt():
    record: list[tuple[str, str]] = []
    plan = {"subtasks": [{"objective": "use echo", "tools": ["echo"], "depends_on": []}]}
    backend = FakeBackend(plan_json=plan, record=record)
    orch = Orchestrator(backend, total_budget=8000, tool_registry=default_tool_registry())
    await orch.run("tool test")

    worker_prompts = [p for (s, p) in record if "Objective:" in p]
    assert any("[tool:echo]" in p and "echo: use echo" in p for p in worker_prompts)


@pytest.mark.asyncio
async def test_tools_are_ignored_without_a_registry():
    record: list[tuple[str, str]] = []
    plan = {"subtasks": [{"objective": "use echo", "tools": ["echo"], "depends_on": []}]}
    backend = FakeBackend(plan_json=plan, record=record)
    orch = Orchestrator(backend, total_budget=8000)  # no registry -> default path unchanged
    await orch.run("tool test")

    worker_prompts = [p for (s, p) in record if "Objective:" in p]
    assert worker_prompts and all("[tool:echo]" not in p for p in worker_prompts)


@pytest.mark.asyncio
async def test_failing_tool_degrades_without_killing_worker():
    def boom(_: str) -> str:
        raise RuntimeError("tool exploded")

    registry = default_tool_registry()
    registry.register(Tool("boom", "always fails", boom))
    record: list[tuple[str, str]] = []
    plan = {"subtasks": [{"objective": "use boom", "tools": ["boom"], "depends_on": []}]}
    backend = FakeBackend(plan_json=plan, record=record)
    orch = Orchestrator(backend, total_budget=8000, tool_registry=registry)
    result = await orch.run("tool failure test")

    # Worker still completed; tool failure shows up as an inline note.
    assert result.sub_results[0].status.value in ("ok", "budget_exceeded")
    assert any("tool 'boom' failed" in p for (s, p) in record if "Objective:" in p)
