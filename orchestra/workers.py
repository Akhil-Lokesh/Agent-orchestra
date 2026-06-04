"""Child worker.

A worker runs exactly one subtask, capped by its token budget, with optional
context from upstream subtasks and optional single-step tool use. Production
guarantees baked in here:

  * **Atomic budget gate** — the worker reserves its output budget from the
    shared pool before calling the backend (no await between the read and the
    reserve), so concurrent siblings can't all pass a stale reading; a worker the
    pool can't cover is SKIPPED before the backend is ever called. (Prompt tokens
    are charged but not pre-reserved, so a single call's own input can still nudge
    the pool slightly negative — the gate is what bounds total spend.)
  * **Timeout** — a hung backend call can't hang the whole run.
  * **Failure isolation** — any error returns an ERROR SubResult (classified by
    type / retryability) rather than crashing the run.
"""
from __future__ import annotations

import asyncio
import logging
import time

from .backends import LLMBackend, classify_error
from .budget import BudgetManager
from .logging_setup import event
from .tracing import Span, Tracer
from .types import Status, SubResult, Subtask

# Below this many tokens remaining, a worker can't do meaningful work -> skip it.
MIN_WORKER_TOKENS = 16

WORKER_SYSTEM = (
    "You are a worker agent. You are given ONE objective and optional context "
    "from prior subtasks. Available tools: {tools}. Produce a focused, factual "
    "result for your objective only. Be concise."
)
WORKER_PROMPT = (
    "Objective: {objective}\n\n"
    "Context from prior subtasks:\n{context}\n\n"
    "Produce your result."
)


async def _run_tools(subtask: Subtask, tool_registry, logger: logging.Logger, span: Span) -> str:
    """Invoke each declared, registered tool once; return their concatenated
    output as extra context. Unknown tools are ignored; a failing tool degrades
    to an inline note rather than failing the worker."""
    outputs: list[str] = []
    used: list[str] = []
    for name in subtask.tools:
        tool = tool_registry.get(name)
        if tool is None:
            continue
        try:
            result = await tool.run(subtask.objective)
        except Exception as exc:  # noqa: BLE001 - a tool failure must not kill the worker
            result = f"(tool {name!r} failed: {exc!r})"
        outputs.append(f"[tool:{name}]\n{result}")
        used.append(name)
    if used:
        span.attributes["tools_used"] = used
        event(logger, "worker.tools", subtask=subtask.id, tools=used)
    return "\n\n".join(outputs)


async def run_worker(
    subtask: Subtask,
    backend: LLMBackend,
    tracer: Tracer,
    parent: Span,
    budget: BudgetManager,
    logger: logging.Logger,
    context: str = "",
    *,
    timeout_s: float = 0.0,
    tool_registry=None,
) -> SubResult:
    with tracer.span(
        f"worker:{subtask.id}",
        parent,
        objective=subtask.objective,
        tools=subtask.tools,
        budget=subtask.budget,
    ) as span:
        started = time.time()
        event(logger, "worker.start", subtask=subtask.id, budget=subtask.budget)

        # Hard, ATOMIC budget gate. Reserve this worker's output budget up front —
        # there is no await between reading the free pool and reserving it — so
        # concurrent workers in the same fan-out layer can't all pass a stale
        # reading and collectively overspend. A worker that can't be covered is
        # SKIPPED before the backend is ever called.
        effective_max = max(MIN_WORKER_TOKENS, min(subtask.budget or budget.available, budget.available))
        if not budget.try_reserve(effective_max):
            span.status = "skipped"
            span.attributes["status"] = Status.SKIPPED.value
            event(logger, "worker.skipped", subtask=subtask.id, reason="budget exhausted")
            return SubResult(
                subtask_id=subtask.id,
                objective=subtask.objective,
                status=Status.SKIPPED,
                error="budget exhausted",
                elapsed_s=time.time() - started,
            )

        try:
            # Optional single-step tool use, folded into the context.
            if tool_registry is not None and subtask.tools:
                tool_context = await _run_tools(subtask, tool_registry, logger, span)
                context = "\n\n".join(c for c in (context, tool_context) if c)

            system = WORKER_SYSTEM.format(tools=", ".join(subtask.tools) or "none")
            prompt = WORKER_PROMPT.format(objective=subtask.objective, context=context or "(none)")
            try:
                call = backend.complete(system=system, prompt=prompt, max_tokens=effective_max)
                comp = await (asyncio.wait_for(call, timeout=timeout_s) if timeout_s and timeout_s > 0 else call)
            except Exception as exc:  # noqa: BLE001 - isolate failure
                error_type, retryable = classify_error(exc)
                span.status = "error"
                # Full repr stays server-side (log); the span is streamed to clients,
                # so it carries only a classified, non-sensitive summary.
                safe = f"{error_type}: {type(exc).__name__}"
                span.attributes.update(error=safe, error_type=error_type, retryable=retryable)
                event(
                    logger,
                    "worker.error",
                    subtask=subtask.id,
                    error=repr(exc),
                    error_type=error_type,
                    retryable=retryable,
                )
                return SubResult(
                    subtask_id=subtask.id,
                    objective=subtask.objective,
                    status=Status.ERROR,
                    error=safe,
                    elapsed_s=time.time() - started,
                )
        finally:
            budget.release(effective_max)  # reservation reconciled; charge real usage below

        budget.charge(comp.usage)
        status = Status.OK
        if subtask.budget and comp.usage.total > subtask.budget:
            status = Status.BUDGET_EXCEEDED

        span.attributes.update(tokens=comp.usage.total, status=status.value)
        event(
            logger,
            "worker.done",
            subtask=subtask.id,
            tokens=comp.usage.total,
            status=status.value,
        )
        return SubResult(
            subtask_id=subtask.id,
            objective=subtask.objective,
            status=status,
            output=comp.text,
            usage=comp.usage,
            elapsed_s=time.time() - started,
        )


__all__ = ["run_worker", "MIN_WORKER_TOKENS"]
