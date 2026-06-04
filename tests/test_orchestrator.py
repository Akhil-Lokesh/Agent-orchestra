"""End-to-end tests for the orchestrator. All run offline via FakeBackend."""
from __future__ import annotations

import json
import time

import pytest

from orchestra import Orchestrator
from orchestra.backends import FakeBackend
from orchestra.types import Status


@pytest.mark.asyncio
async def test_runs_offline_and_composes():
    orch = Orchestrator(FakeBackend(), total_budget=8000)
    result = await orch.run("Explain how to choose a vector database for RAG.")

    assert result.answer.strip()
    assert result.status == Status.OK
    assert len(result.sub_results) >= 2
    assert all(s.status == Status.OK for s in result.sub_results)
    assert result.usage.total > 0
    # trace contains plan + compose + a span per worker
    names = [c["name"] for c in result.trace["children"]]
    assert "plan" in names and "compose" in names
    assert sum(n.startswith("worker:") for n in names) == len(result.sub_results)


@pytest.mark.asyncio
async def test_parallel_fanout_is_concurrent():
    # 3 independent workers at 0.15s each. Plan + compose add ~0.30s.
    # Serial workers would add ~0.45s (total ~0.75s); parallel adds ~0.15s (~0.45s).
    latency = 0.15
    orch = Orchestrator(FakeBackend(latency=latency), total_budget=8000)
    t0 = time.perf_counter()
    result = await orch.run("Anything with three independent subtasks.")
    elapsed = time.perf_counter() - t0

    assert len(result.sub_results) == 3
    assert elapsed < 0.6, f"expected parallel fan-out, took {elapsed:.2f}s"


@pytest.mark.asyncio
async def test_per_child_budget_enforced():
    # Tiny total budget -> small per-child cap -> prompt+completion exceeds it.
    orch = Orchestrator(FakeBackend(), total_budget=300)
    result = await orch.run("Force a budget overrun.")

    assert any(s.status == Status.BUDGET_EXCEEDED for s in result.sub_results)
    # The run still completes and produces an answer despite the overrun.
    assert result.answer.strip()
    assert result.status == Status.OK


@pytest.mark.asyncio
async def test_dependency_ordering_and_context_passing():
    record: list[tuple[str, str]] = []
    plan = {
        "subtasks": [
            {"objective": "produce TOKEN_ALPHA", "tools": [], "depends_on": []},
            {"objective": "use the upstream result", "tools": [], "depends_on": [0]},
        ]
    }

    def work(objective: str) -> str:
        # sub1 emits a unique marker; we then assert it reaches sub2's prompt.
        return "RESULT_ALPHA_MARKER" if "TOKEN_ALPHA" in objective else "downstream output"

    backend = FakeBackend(plan_json=plan, work_fn=work, record=record)
    orch = Orchestrator(backend, total_budget=8000)
    result = await orch.run("dependency test")

    assert [s.subtask_id for s in result.sub_results] == ["sub1", "sub2"]
    # The downstream worker's prompt must contain sub1's output.
    worker_prompts = [p for (s, p) in record if "Objective:" in p]
    downstream = [p for p in worker_prompts if "use the upstream result" in p]
    assert downstream and "RESULT_ALPHA_MARKER" in downstream[0]


@pytest.mark.asyncio
async def test_failure_isolation():
    # One worker raises; others succeed; compose still runs and notes the gap.
    backend = FakeBackend(fail_on=("Identify risks",))
    orch = Orchestrator(backend, total_budget=8000)
    result = await orch.run("Topic with a failing subtask.")

    statuses = {s.status for s in result.sub_results}
    assert Status.ERROR in statuses
    assert Status.OK in statuses
    assert result.answer.strip()  # degraded but still answered
    assert result.status == Status.OK


@pytest.mark.asyncio
async def test_trace_is_json_serializable():
    orch = Orchestrator(FakeBackend(), total_budget=8000)
    result = await orch.run("serialize me")
    blob = json.dumps(result.trace)  # must not raise
    assert "orchestrator" in blob


@pytest.mark.asyncio
async def test_bad_plan_falls_back_to_single_subtask():
    backend = FakeBackend(plan_json={"not_subtasks": []})  # empty/invalid plan
    orch = Orchestrator(backend, total_budget=8000)
    result = await orch.run("fallback path")
    assert len(result.sub_results) == 1
    assert result.answer.strip()


@pytest.mark.asyncio
async def test_hard_budget_gate_skips_later_workers_when_pool_drained():
    # Sequential layers with a tight pool: early workers run and drain the pool,
    # so a later dependent worker is SKIPPED *before* hitting the backend.
    plan = {
        "subtasks": [
            {"objective": "A produce output", "tools": [], "depends_on": []},
            {"objective": "B downstream", "tools": [], "depends_on": [0]},
            {"objective": "C downstream", "tools": [], "depends_on": [1]},
        ]
    }
    orch = Orchestrator(FakeBackend(plan_json=plan), total_budget=300)
    result = await orch.run("exhaust the pool")

    statuses = [s.status for s in result.sub_results]
    assert Status.SKIPPED in statuses  # the gate engaged once the pool drained
    produced = [s for s in result.sub_results if s.status in (Status.OK, Status.BUDGET_EXCEEDED) and s.output]
    assert produced  # at least the first worker(s) ran
    skipped = next(s for s in result.sub_results if s.status == Status.SKIPPED)
    assert "budget" in (skipped.error or "").lower()
    assert result.answer.strip()  # still answers from the successful worker(s)


@pytest.mark.asyncio
async def test_worker_timeout_is_isolated():
    # Backend slower than the per-worker timeout -> ERROR='timeout', run survives.
    backend = FakeBackend(latency=0.3)
    orch = Orchestrator(backend, total_budget=8000, worker_timeout_s=0.05)
    result = await orch.run("everything times out")

    assert all(s.status == Status.ERROR for s in result.sub_results)
    assert any("timeout" in (s.error or "").lower() for s in result.sub_results)
    assert result.answer.strip()       # compose still produced a (degraded) answer
    assert result.status == Status.ERROR  # nothing produced -> overall error


@pytest.mark.asyncio
async def test_max_concurrency_caps_parallelism():
    # Observe peak in-flight calls rather than asserting wall-clock.
    class CountingBackend(FakeBackend):
        def __init__(self, **kw):
            super().__init__(**kw)
            self.active = 0
            self.peak = 0

        async def complete(self, **kw):
            self.active += 1
            self.peak = max(self.peak, self.active)
            try:
                return await super().complete(**kw)
            finally:
                self.active -= 1

    serial = CountingBackend(latency=0.02)
    await Orchestrator(serial, total_budget=8000, max_concurrency=1).run("three independent subtasks")
    assert serial.peak == 1

    concurrent = CountingBackend(latency=0.02)
    await Orchestrator(concurrent, total_budget=8000, max_concurrency=5).run("three independent subtasks")
    assert concurrent.peak >= 2


@pytest.mark.asyncio
async def test_huge_compose_reserve_never_starves_allocation():
    # reserve >= total -> allocate clamps to >=1 and the run still completes.
    orch = Orchestrator(FakeBackend(), total_budget=8000, compose_reserve_frac=1.0)
    result = await orch.run("reserve eats everything")
    assert result.answer.strip()
    assert len(result.sub_results) == 3


@pytest.mark.asyncio
async def test_compose_when_all_workers_fail_still_answers():
    backend = FakeBackend(fail_on=("Gather", "Analyze", "Identify"))
    orch = Orchestrator(backend, total_budget=8000)
    result = await orch.run("everything fails")

    assert all(s.status == Status.ERROR for s in result.sub_results)
    assert result.answer.strip()           # compose notes the gaps rather than crashing
    assert result.status == Status.ERROR   # no produced output -> overall error


@pytest.mark.asyncio
async def test_request_id_propagates_to_every_event():
    events: list[dict] = []

    async def emit(ev: dict) -> None:
        events.append(ev)

    orch = Orchestrator(FakeBackend(), total_budget=8000, emit=emit, request_id="req_test123")
    await orch.run("correlate me")

    assert events
    assert all(e.get("request_id") == "req_test123" for e in events)


@pytest.mark.asyncio
async def test_dependency_indices_remap_around_dropped_and_out_of_range():
    # Raw model plan: index 1 is empty (dropped); 'C' depends on raw idx 2 (itself
    # after the shift) — must NOT become a self-reference; 'D' depends on raw idx 0
    # and an out-of-range idx 9 — the bogus dep must be dropped, not turned phantom.
    plan = {
        "subtasks": [
            {"objective": "A", "depends_on": []},
            {"objective": "", "depends_on": []},          # dropped
            {"objective": "C", "depends_on": [2]},        # raw idx 2 == itself
            {"objective": "D", "depends_on": [0, 9]},     # 0 valid, 9 out of range
        ]
    }
    orch = Orchestrator(FakeBackend(plan_json=plan), total_budget=8000)
    result = await orch.run("dep remap")

    ids = [s.subtask_id for s in result.sub_results]
    assert ids == ["sub1", "sub2", "sub3"]               # 3 survivors, sequential ids
    # Nothing is SKIPPED for an unresolved/self/phantom dependency.
    assert all(s.status in (Status.OK, Status.BUDGET_EXCEEDED) for s in result.sub_results)


@pytest.mark.asyncio
async def test_trace_root_status_reflects_failure():
    backend = FakeBackend(fail_on=("Gather", "Analyze", "Identify"))
    orch = Orchestrator(backend, total_budget=8000)
    result = await orch.run("all fail")
    assert result.status == Status.ERROR
    assert result.trace["status"] == "error"  # root span no longer lies as 'ok'


@pytest.mark.asyncio
async def test_worker_done_events_emit_in_completion_order():
    # Workers finishing in reverse plan order must emit in completion order, live.
    order = {"Gather": 0.18, "Analyze": 0.10, "Identify": 0.03}

    class OrderedBackend(FakeBackend):
        async def complete(self, **kw):
            # vary worker latency by which objective it is
            import asyncio as _a
            prompt = kw.get("prompt", "")
            for key, delay in order.items():
                if key in prompt and "Objective:" in prompt:
                    await _a.sleep(delay)
            return await super().complete(**kw)

    emitted: list[str] = []

    async def emit(ev: dict) -> None:
        if ev.get("type") == "worker.done":
            emitted.append(ev["subtask"])

    orch = Orchestrator(OrderedBackend(), total_budget=8000, emit=emit)
    await orch.run("anything")
    # sub3 (Identify, fastest) finishes first; sub1 (Gather, slowest) last.
    assert emitted == ["sub3", "sub2", "sub1"]


@pytest.mark.asyncio
async def test_wide_fanout_does_not_blow_budget_n_times():
    # 5 independent workers in one layer: reservations bound in-flight commitments,
    # so total spend stays within a small overhead of the cap (never ~5x).
    plan = {"subtasks": [{"objective": f"independent task {i}", "depends_on": []} for i in range(5)]}
    total = 4000
    orch = Orchestrator(FakeBackend(plan_json=plan), total_budget=total, max_concurrency=5)
    result = await orch.run("wide fan-out")
    assert result.usage.total <= total * 1.5


def test_safe_json_extracts_first_balanced_object_from_prose():
    from orchestra.orchestrator import _safe_json

    # Pure JSON parses directly.
    assert _safe_json('{"subtasks": []}') == {"subtasks": []}
    # Prose-wrapped with a trailing example object: must recover the FIRST object,
    # not greedily span across both (which the old `\\{.*\\}` did).
    text = 'Here is the plan:\n{"subtasks": [{"objective": "x"}]}\nExample: {"foo": 1}'
    assert _safe_json(text) == {"subtasks": [{"objective": "x"}]}
    # Garbage -> {}
    assert _safe_json("no json here") == {}
