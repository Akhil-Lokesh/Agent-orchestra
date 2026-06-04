"""FastAPI surface. Streams orchestrator events over Server-Sent Events so a UI
can watch the plan, each child finishing, and the final composed answer live.

    uvicorn app.main:app --reload
    curl -N -X POST localhost:8000/run -H 'content-type: application/json' \
         -d '{"objective":"Compare REST vs GraphQL for a mobile backend","budget":6000}'

Without ANTHROPIC_API_KEY it streams from the deterministic FakeBackend. Every
event and log line carries a per-request ``request_id`` plus the orchestrator's
``run_id`` for end-to-end correlation.
"""
from __future__ import annotations

import asyncio
import json

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from orchestra import Orchestrator, RuntimeConfig, __version__
from orchestra.backends import classify_error, make_default_backend
from orchestra.logging_setup import event, get_logger
from orchestra.types import new_id

CONFIG = RuntimeConfig.from_env()
LOGGER = get_logger(level=CONFIG.log_level)
app = FastAPI(title="multi-agent orchestrator", version=__version__)

# Absolute request ceilings (reject obvious abuse); per-deployment limits come
# from CONFIG and are clamped server-side below.
_MAX_OBJECTIVE_CHARS = 16_000
_MAX_BUDGET = 1_000_000
_MAX_SUBTASKS = 50


class RunRequest(BaseModel):
    objective: str = Field(min_length=1, max_length=_MAX_OBJECTIVE_CHARS)
    budget: int | None = Field(default=None, ge=1, le=_MAX_BUDGET)
    max_subtasks: int | None = Field(default=None, ge=1, le=_MAX_SUBTASKS)


@app.get("/healthz")
async def healthz() -> dict:
    """Liveness + deploy metadata. Backend model is read without billing an API call."""
    return {
        "ok": True,
        "backend": make_default_backend().model,
        "version": __version__,
        "git_sha": CONFIG.git_sha,
        "build_time": CONFIG.build_time,
    }


@app.post("/run")
async def run(req: RunRequest) -> StreamingResponse:
    request_id = new_id("req")
    queue: asyncio.Queue = asyncio.Queue()

    async def emit(ev: dict) -> None:
        await queue.put(ev)

    # Clamp per-request overrides to the deployment's configured ceilings.
    total_budget = min(req.budget or CONFIG.total_budget, CONFIG.total_budget)
    max_subtasks = min(req.max_subtasks or CONFIG.max_subtasks, CONFIG.max_subtasks)

    orch = Orchestrator(
        make_default_backend(),
        total_budget=total_budget,
        max_subtasks=max_subtasks,
        compose_reserve_frac=CONFIG.compose_reserve_frac,
        max_concurrency=CONFIG.max_concurrency,
        worker_timeout_s=CONFIG.worker_timeout_s,
        logger=LOGGER,
        emit=emit,
        request_id=request_id,
    )

    async def runner() -> None:
        try:
            result = await orch.run(req.objective)
            await queue.put({"type": "trace", "trace": result.trace})
        except Exception as exc:  # noqa: BLE001 - surface a SAFE summary to the stream
            error_type, _retryable = classify_error(exc)
            # Full detail stays server-side; the client gets a classified summary.
            event(LOGGER, "run.error", request_id=request_id, error=repr(exc), error_type=error_type)
            await queue.put({"type": "error", "error_type": error_type, "message": "run failed"})
        finally:
            await queue.put(None)  # sentinel

    async def event_stream():
        task = asyncio.create_task(runner())
        try:
            while True:
                ev = await queue.get()
                if ev is None:
                    break
                yield f"data: {json.dumps(ev)}\n\n"
        finally:
            task.cancel()

    headers = {"X-Request-ID": request_id}
    return StreamingResponse(event_stream(), media_type="text/event-stream", headers=headers)
