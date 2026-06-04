"""The orchestrator.

Plan -> fan out to children (parallel where dependencies allow) -> compose into
one answer. The four pillars run through every step:

  TRACE    every decision and child call is a span (see tracing.py)
  LOG      structured JSON events (see logging_setup.py)
  BUDGET   total cap, compose reserve, per-child allocation, hard skip (see budget.py)
  COMPOSE  child outputs merged into one coherent answer, gaps surfaced

Production controls live on the constructor: a per-run concurrency cap, a
per-worker timeout, an optional tool registry, and request/run correlation ids.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from collections.abc import Awaitable, Callable

from .backends import LLMBackend
from .budget import BudgetManager
from .config import RuntimeConfig
from .logging_setup import event, get_logger
from .tracing import Tracer
from .types import Plan, RunResult, Status, SubResult, Subtask, new_id
from .workers import run_worker

PLAN_SYSTEM = (
    "You decompose tasks into a JSON plan. Break the task into {max} or fewer "
    "subtasks. Prefer INDEPENDENT subtasks that can run in parallel; only add a "
    "dependency when a subtask genuinely needs another's output. Each subtask "
    "must be self-contained. Respond with ONLY JSON, no prose: "
    '{{"subtasks":[{{"objective":"...","tools":["..."],"depends_on":[]}}]}} '
    "where depends_on lists zero-based indices of prerequisite subtasks."
)
PLAN_PROMPT = "Task: {objective}\n\nReturn the JSON plan now."

COMPOSE_SYSTEM = (
    "You compose sub-results into one coherent answer for the user's original "
    "objective. Integrate the parts, remove redundancy, and explicitly note any "
    "gaps from missing subtasks. Do not invent content for missing parts."
)
COMPOSE_PROMPT = (
    "Original objective: {objective}\n\n"
    "Sub-results:\n{parts}\n\n"
    "Known gaps (failed/over-budget subtasks): {gaps}\n\n"
    "Write the final composed answer."
)

# An emit callback receives event dicts; each carries a "type" field naming the
# event (run.start, plan.done, worker.done, compose.start/done, run.done).
Emit = Callable[[dict], Awaitable[None]]

# Upper bound on each sub-result's contribution to the compose prompt, so compose
# input stays bounded even if a worker returns a very large output.
_MAX_PART_CHARS = 4000


class Orchestrator:
    def __init__(
        self,
        backend: LLMBackend,
        *,
        total_budget: int = 8000,
        max_subtasks: int = 5,
        compose_reserve_frac: float = 0.25,
        max_concurrency: int = 5,
        worker_timeout_s: float = 60.0,
        logger: logging.Logger | None = None,
        emit: Emit | None = None,
        tool_registry=None,
        request_id: str | None = None,
    ) -> None:
        self.backend = backend
        self.total_budget = total_budget
        self.max_subtasks = max(1, max_subtasks)  # clamp, mirroring max_concurrency
        self.compose_reserve_frac = compose_reserve_frac
        self.max_concurrency = max(1, max_concurrency)
        self.worker_timeout_s = worker_timeout_s
        self.logger = logger or get_logger()
        self.emit = emit
        self.tool_registry = tool_registry
        self.request_id = request_id

    @classmethod
    def from_config(
        cls,
        backend: LLMBackend,
        config: RuntimeConfig,
        *,
        emit: Emit | None = None,
        logger: logging.Logger | None = None,
        tool_registry=None,
        request_id: str | None = None,
    ) -> Orchestrator:
        """Build an Orchestrator from a :class:`RuntimeConfig` (the deploy path)."""
        return cls(
            backend,
            total_budget=config.total_budget,
            max_subtasks=config.max_subtasks,
            compose_reserve_frac=config.compose_reserve_frac,
            max_concurrency=config.max_concurrency,
            worker_timeout_s=config.worker_timeout_s,
            emit=emit,
            logger=logger,
            tool_registry=tool_registry,
            request_id=request_id,
        )

    async def run(self, objective: str) -> RunResult:
        """Plan, fan out, and compose an answer for ``objective``.

        Returns a :class:`RunResult` carrying the answer, every sub-result, total
        token usage, an overall status, and a JSON-serializable trace tree.
        """
        run_id = new_id("run")
        tracer = Tracer(run_id)
        budget = BudgetManager(
            total=self.total_budget,
            reserve_for_compose=int(self.total_budget * self.compose_reserve_frac),
        )
        started = time.time()
        self._event("run.start", run_id=run_id, objective=objective, budget=self.total_budget)
        await self._emit({"type": "run.start", "run_id": run_id, "objective": objective})

        # 1) PLAN -------------------------------------------------------- #
        with tracer.span("plan", tracer.root) as span:
            plan = await self._plan(objective, budget, span)
        per_child = budget.allocate(len(plan.subtasks))
        for st in plan.subtasks:
            st.budget = per_child
        self._event("plan.done", run_id=run_id, subtasks=[s.id for s in plan.subtasks], per_child_budget=per_child)
        await self._emit({
            "type": "plan.done",
            "subtasks": [{"id": s.id, "objective": s.objective, "depends_on": s.depends_on} for s in plan.subtasks],
            "per_child_budget": per_child,
        })

        # 2) FAN OUT ----------------------------------------------------- #
        sub_results = await self._execute(plan, tracer, budget)

        # 3) COMPOSE ----------------------------------------------------- #
        await self._emit({"type": "compose.start"})
        with tracer.span("compose", tracer.root) as span:
            answer, compose_usage = await self._compose(objective, sub_results, budget, span)
        budget.charge(compose_usage)
        await self._emit({"type": "compose.done", "tokens": compose_usage.total})

        status = _overall_status(sub_results, answer)
        over_budget = budget.spent.total > budget.total  # surfaced for ops, not a failure
        tracer.finish(status=status.value)  # the root span reflects the real outcome
        elapsed = time.time() - started
        self._event(
            "run.done",
            run_id=run_id,
            status=status.value,
            total_tokens=budget.spent.total,
            budget=budget.total,
            over_budget=over_budget,
            elapsed_s=round(elapsed, 3),
        )
        result = RunResult(
            run_id=run_id,
            objective=objective,
            answer=answer,
            sub_results=sub_results,
            usage=budget.spent,
            status=status,
            elapsed_s=elapsed,
            trace=tracer.root.to_dict(),
        )
        await self._emit({
            "type": "run.done",
            "status": status.value,
            "usage": budget.spent.as_dict(),
            "budget": budget.total,
            "over_budget": over_budget,
            "answer": answer,
        })
        return result

    # ------------------------------------------------------------------ #
    async def _plan(self, objective: str, budget: BudgetManager, span) -> Plan:
        comp = await self.backend.complete(
            system=PLAN_SYSTEM.format(max=self.max_subtasks),
            prompt=PLAN_PROMPT.format(objective=objective),
            max_tokens=512,
        )
        budget.charge(comp.usage)
        span.attributes["tokens"] = comp.usage.total

        data = _safe_json(comp.text)
        raw_list = data.get("subtasks", [])[: self.max_subtasks]

        # Two-pass id mapping. depends_on are zero-based indices into the model's
        # list, but empty-objective entries get dropped — so map each SURVIVING
        # raw index to its sequential id, then translate deps through that map.
        # Deps to dropped / out-of-range indices and self-references are discarded
        # rather than turned into phantom ids that would wrongly SKIP a subtask.
        survivors: list[tuple[int, dict]] = []
        for raw_idx, raw in enumerate(raw_list):
            if isinstance(raw, dict) and str(raw.get("objective", "")).strip():
                survivors.append((raw_idx, raw))
        id_for_raw = {raw_idx: f"sub{pos + 1}" for pos, (raw_idx, _raw) in enumerate(survivors)}

        subtasks: list[Subtask] = []
        for pos, (_raw_idx, raw) in enumerate(survivors):
            my_id = f"sub{pos + 1}"
            deps = [
                id_for_raw[j]
                for j in raw.get("depends_on", [])
                if isinstance(j, int) and j in id_for_raw and id_for_raw[j] != my_id
            ]
            subtasks.append(
                Subtask(
                    id=my_id,
                    objective=str(raw["objective"]).strip(),
                    tools=list(raw.get("tools", [])),
                    depends_on=deps,
                )
            )
        if not subtasks:  # robust fallback: treat the whole task as one subtask
            subtasks = [Subtask(id="sub1", objective=objective)]
        span.attributes["subtasks"] = [s.id for s in subtasks]
        return Plan(objective=objective, subtasks=subtasks)

    async def _execute(self, plan: Plan, tracer: Tracer, budget: BudgetManager) -> list[SubResult]:
        """Run subtasks in dependency layers; everything within a layer runs
        concurrently up to ``max_concurrency``. Dependency outputs are passed
        forward as context."""
        done: dict[str, SubResult] = {}
        remaining = {st.id: st for st in plan.subtasks}
        sem = asyncio.Semaphore(self.max_concurrency)

        while remaining:
            ready = [st for st in remaining.values() if all(d in done for d in st.depends_on)]
            if not ready:  # cycle or dangling dependency -> skip the rest, don't deadlock
                for st in remaining.values():
                    done[st.id] = SubResult(st.id, st.objective, Status.SKIPPED, error="unresolved dependency")
                    self._event("worker.skipped", subtask=st.id, reason="unresolved dependency")
                break

            async def run_one(st: Subtask) -> SubResult:
                ctx = "\n\n".join(
                    f"[{done[d].objective}]\n{done[d].output}"
                    for d in st.depends_on
                    if d in done and done[d].output
                )
                async with sem:
                    res = await run_worker(
                        st,
                        self.backend,
                        tracer,
                        tracer.root,
                        budget,
                        self.logger,
                        context=ctx,
                        timeout_s=self.worker_timeout_s,
                        tool_registry=self.tool_registry,
                    )
                # Emit LIVE, per completion (not in a post-gather batch), so a UI
                # sees each child finish in real time and in completion order.
                await self._emit({
                    "type": "worker.done",
                    "subtask": res.subtask_id,
                    "status": res.status.value,
                    "tokens": res.usage.total,
                    "elapsed_s": round(res.elapsed_s, 3),
                })
                return res

            results = await asyncio.gather(*(run_one(st) for st in ready))
            for st, res in zip(ready, results, strict=True):  # bookkeeping in plan order
                done[st.id] = res
                remaining.pop(st.id)

        return [done[st.id] for st in plan.subtasks]  # preserve plan order

    async def _compose(self, objective: str, sub_results: list[SubResult], budget: BudgetManager, span):
        parts, gaps = [], []
        for r in sub_results:
            if r.status in (Status.OK, Status.BUDGET_EXCEEDED) and r.output:
                # Bound each part so compose input can't grow unboundedly.
                parts.append(f"### {r.objective}\n{r.output[:_MAX_PART_CHARS]}")
            else:
                gaps.append(r.objective)

        comp = await self.backend.complete(
            system=COMPOSE_SYSTEM,
            prompt=COMPOSE_PROMPT.format(
                objective=objective,
                parts="\n\n".join(parts) or "(no successful subtasks)",
                gaps=", ".join(gaps) or "none",
            ),
            max_tokens=min(1024, max(64, budget.remaining)),
        )
        span.attributes.update(tokens=comp.usage.total, gaps=gaps)
        return comp.text, comp.usage

    # ------------------------------------------------------------------ #
    def _event(self, name: str, **fields) -> None:
        """Structured log line, always carrying request_id when one is set."""
        if self.request_id is not None:
            fields.setdefault("request_id", self.request_id)
        event(self.logger, name, **fields)

    async def _emit(self, ev: dict) -> None:
        if self.emit is not None:
            if self.request_id is not None:
                ev.setdefault("request_id", self.request_id)
            await self.emit(ev)


def _overall_status(sub_results: list[SubResult], answer: str) -> Status:
    produced = any(r.status in (Status.OK, Status.BUDGET_EXCEEDED) and r.output for r in sub_results)
    return Status.OK if (answer.strip() and produced) else Status.ERROR


def _safe_json(text: str) -> dict:
    t = text.strip()
    t = re.sub(r"^```(?:json)?", "", t).strip()
    t = re.sub(r"```$", "", t).strip()
    try:
        parsed = json.loads(t)
        return parsed if isinstance(parsed, dict) else {}
    except Exception:  # noqa: BLE001 - fall through to brace extraction
        pass
    # Prose-wrapped output: scan for the first BALANCED {...} object rather than a
    # greedy `{.*}` (which mis-captures across multiple objects and loses the plan).
    obj = _first_json_object(t)
    if obj is not None:
        try:
            parsed = json.loads(obj)
            return parsed if isinstance(parsed, dict) else {}
        except Exception:  # noqa: BLE001 - tolerate a bad plan, fall back upstream
            return {}
    return {}


def _first_json_object(text: str) -> str | None:
    """Return the first brace-balanced ``{...}`` substring, respecting strings
    and escapes, or None. Avoids the greedy-regex over-capture across objects."""
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    escaped = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]
    return None


__all__ = ["Orchestrator", "Emit"]
