"""Pluggable LLM backends.

``LLMBackend`` is the only surface the orchestrator depends on. ``AnthropicBackend``
talks to the real API (with bounded retries on transient errors); ``FakeBackend``
is a deterministic, dependency-free stand-in so the whole system runs (and is
tested) offline.
"""
from __future__ import annotations

import asyncio
import os
import random
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol, TypeVar

from .config import DEFAULT_MODEL
from .types import TokenUsage

T = TypeVar("T")


def count_tokens(text: str) -> int:
    """Cheap, deterministic token estimate (~4 chars/token). Good enough for the
    Fake backend and for sanity in tests; real usage comes from the API."""
    return max(1, len(text) // 4)


@dataclass
class Completion:
    text: str
    usage: TokenUsage


class LLMBackend(Protocol):
    model: str

    async def complete(self, *, system: str, prompt: str, max_tokens: int) -> Completion:
        """Return a :class:`Completion` for ``system``/``prompt``, capped at
        ``max_tokens`` output tokens. The single method the orchestrator needs."""
        ...


# --------------------------------------------------------------------------- #
# Error classification + retry (shared, SDK-agnostic)
# --------------------------------------------------------------------------- #
def classify_error(exc: BaseException) -> tuple[str, bool]:
    """Map an exception to ``(error_type, retryable)`` using type/message
    heuristics — no hard dependency on the Anthropic SDK's exception classes.

    Transient classes (rate limit, overload, connection, timeout) are retryable;
    auth and bad-request fail fast.
    """
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)) or "timeout" in name:
        return ("timeout", True)
    if "ratelimit" in name or "429" in msg or "rate limit" in msg:
        return ("rate_limit", True)
    if "overload" in name or "overloaded" in msg or "503" in msg or "529" in msg:
        return ("overloaded", True)
    if "connection" in name or "connection" in msg:
        return ("connection", True)
    if "authentication" in name or "permission" in name or "401" in msg or "403" in msg:
        return ("auth", False)
    if "badrequest" in name or "invalidrequest" in name or "400" in msg:
        return ("bad_request", False)
    return ("unknown", False)


async def retry_async(
    fn: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    base_delay: float = 1.0,
    max_delay: float = 8.0,
    sleep: Callable[[float], Awaitable[None]] | None = None,
    rng: Callable[[], float] | None = None,
) -> T:
    """Call ``fn`` with bounded exponential backoff + jitter, retrying only when
    :func:`classify_error` deems the error retryable. Injectable ``sleep``/``rng``
    keep it unit-testable without real time or the SDK.
    """
    _sleep = sleep or asyncio.sleep
    _rng = rng or random.random
    attempt = 0
    while True:
        try:
            return await fn()
        except Exception as exc:  # noqa: BLE001 - re-raised below if not retryable
            attempt += 1
            _etype, retryable = classify_error(exc)
            if not retryable or attempt >= max_attempts:
                raise
            delay = min(max_delay, base_delay * (2 ** (attempt - 1)))
            delay += _rng() * base_delay * 0.1  # small jitter
            await _sleep(delay)


# --------------------------------------------------------------------------- #
# Real backend
# --------------------------------------------------------------------------- #
class AnthropicBackend:
    """Thin wrapper over the Anthropic Messages API.

    The ``anthropic`` package is imported lazily so this module imports fine even
    when the SDK isn't installed (the Fake backend has zero deps). Transient API
    errors are retried with backoff; auth / bad-request errors fail fast.
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        *,
        max_retries: int = 3,
    ) -> None:
        from anthropic import AsyncAnthropic  # lazy import

        # Model is configurable via env so you're never pinned to a stale string.
        self.model = model or os.getenv("ORCHESTRA_MODEL") or DEFAULT_MODEL
        self.max_retries = max_retries
        self._client = AsyncAnthropic(api_key=api_key)  # reads ANTHROPIC_API_KEY if None

    async def complete(self, *, system: str, prompt: str, max_tokens: int) -> Completion:
        async def _call():
            return await self._client.messages.create(
                model=self.model,
                max_tokens=max(16, max_tokens),
                system=system,
                messages=[{"role": "user", "content": prompt}],
            )

        msg = await retry_async(_call, max_attempts=self.max_retries)
        text = "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")
        usage = TokenUsage(prompt=msg.usage.input_tokens, completion=msg.usage.output_tokens)
        return Completion(text=text, usage=usage)


# --------------------------------------------------------------------------- #
# Offline backend (deterministic)
# --------------------------------------------------------------------------- #
# These markers live in the orchestrator's system prompts; the Fake backend
# branches on them instead of guessing from user text.
PLAN_MARKER = "decompose tasks into a json plan"
WORKER_MARKER = "you are a worker agent"
COMPOSE_MARKER = "you compose sub-results"


class FakeBackend:
    """Deterministic backend for offline demos and tests.

    Optional knobs let tests drive specific behaviours:
      - latency:   sleep per call (to demonstrate parallel fan-out / timeouts)
      - plan_json: force a specific plan instead of the generic one
      - fail_on:   raise inside a worker whose objective contains any of these substrings
      - work_fn:   custom worker text generator, work_fn(objective) -> str
      - record:    list to which every (system, prompt) seen is appended
    """

    model = "fake-1"

    def __init__(
        self,
        *,
        latency: float = 0.0,
        plan_json: dict | None = None,
        fail_on: tuple[str, ...] = (),
        work_fn: Callable[[str], str] | None = None,
        record: list[tuple[str, str]] | None = None,
    ) -> None:
        self.latency = latency
        self.plan_json = plan_json
        self.fail_on = tuple(fail_on)
        self.work_fn = work_fn
        self.record = record

    async def complete(self, *, system: str, prompt: str, max_tokens: int) -> Completion:
        if self.record is not None:
            self.record.append((system, prompt))
        if self.latency:
            await asyncio.sleep(self.latency)

        s = system.lower()
        if PLAN_MARKER in s:
            text = self._plan(prompt)
        elif COMPOSE_MARKER in s:
            text = self._compose(prompt)
        elif WORKER_MARKER in s:
            text = self._work(prompt)
        else:  # pragma: no cover - defensive
            text = "ok"

        # Respect the caller's cap so per-child budgeting can actually bite.
        text = text[: max_tokens * 4]
        usage = TokenUsage(prompt=count_tokens(system + prompt), completion=count_tokens(text))
        return Completion(text=text, usage=usage)

    # -- generators ------------------------------------------------------- #
    def _plan(self, prompt: str) -> str:
        if self.plan_json is not None:
            import json

            return json.dumps(self.plan_json)
        obj = _extract(prompt, r"Task:\s*(.+)") or "the task"
        subtasks = [
            {"objective": f"Gather background facts and definitions relevant to: {obj}", "tools": ["search"], "depends_on": []},
            {"objective": f"Analyze the main trade-offs and considerations for: {obj}", "tools": [], "depends_on": []},
            {"objective": f"Identify risks, edge cases, and open questions for: {obj}", "tools": [], "depends_on": []},
        ]
        import json

        return json.dumps({"subtasks": subtasks})

    def _work(self, prompt: str) -> str:
        obj = _extract(prompt, r"Objective:\s*(.+)") or "the objective"
        if self.work_fn is not None:
            return self.work_fn(obj)
        for needle in self.fail_on:
            if needle.lower() in obj.lower():
                raise RuntimeError(f"simulated worker failure for: {obj}")
        return (
            f"Findings for '{obj}'. "
            "First, the core concept and how it is typically applied in practice. "
            "Second, the conditions under which it works well versus poorly. "
            "Third, a concrete example illustrating the main point."
        )

    def _compose(self, prompt: str) -> str:
        obj = _extract(prompt, r"Original objective:\s*(.+)") or "your request"
        headings = re.findall(r"###\s*(.+)", prompt)
        gaps_m = re.search(r"Known gaps.*?:\s*(.+)", prompt)
        gaps = gaps_m.group(1).strip() if gaps_m else "none"
        lines = [f"## {obj}", "", f"Synthesis integrating {len(headings)} subtask result(s):"]
        lines += [f"- {h.strip()}: incorporated." for h in headings]
        if gaps and gaps != "none":
            lines += ["", f"Gaps (missing/over-budget subtasks): {gaps}."]
        return "\n".join(lines)


def _extract(text: str, pattern: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(1).strip() if m else None


def make_default_backend() -> LLMBackend:
    """AnthropicBackend if a key is present, else the offline FakeBackend."""
    if os.getenv("ANTHROPIC_API_KEY"):
        return AnthropicBackend()
    return FakeBackend(latency=0.25)  # small latency makes streaming visibly progressive


__all__ = [
    "Completion",
    "LLMBackend",
    "AnthropicBackend",
    "FakeBackend",
    "make_default_backend",
    "classify_error",
    "retry_async",
    "count_tokens",
]
