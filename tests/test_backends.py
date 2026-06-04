"""Unit tests for error classification and the retry helper.

These exercise the retry/backoff logic in isolation (no real SDK, no real time)
so the production retry path is covered without an API key.
"""
from __future__ import annotations

import asyncio

import pytest

from orchestra.backends import classify_error, retry_async


# Stand-ins whose names mimic the SDK's exception classes.
class RateLimitError(Exception):
    pass


class APIConnectionError(Exception):
    pass


class AuthenticationError(Exception):
    pass


async def _nosleep(_: float) -> None:
    return None


def test_classify_error_buckets():
    assert classify_error(RateLimitError("429 too many"))[1] is True
    assert classify_error(APIConnectionError("connection reset"))[1] is True
    assert classify_error(TimeoutError()) == ("timeout", True)
    assert classify_error(asyncio.TimeoutError())[0] == "timeout"
    assert classify_error(AuthenticationError("401"))[1] is False
    assert classify_error(ValueError("nope")) == ("unknown", False)


@pytest.mark.asyncio
async def test_retry_eventually_succeeds():
    calls = {"n": 0}

    async def fn() -> str:
        calls["n"] += 1
        if calls["n"] < 3:
            raise RateLimitError("429")
        return "ok"

    out = await retry_async(fn, max_attempts=3, sleep=_nosleep, rng=lambda: 0.0)
    assert out == "ok"
    assert calls["n"] == 3


@pytest.mark.asyncio
async def test_retry_gives_up_after_max_attempts():
    calls = {"n": 0}

    async def fn() -> str:
        calls["n"] += 1
        raise RateLimitError("429")

    with pytest.raises(RateLimitError):
        await retry_async(fn, max_attempts=3, sleep=_nosleep, rng=lambda: 0.0)
    assert calls["n"] == 3


@pytest.mark.asyncio
async def test_non_retryable_error_raises_immediately():
    calls = {"n": 0}

    async def fn() -> str:
        calls["n"] += 1
        raise AuthenticationError("401")

    with pytest.raises(AuthenticationError):
        await retry_async(fn, max_attempts=5, sleep=_nosleep, rng=lambda: 0.0)
    assert calls["n"] == 1  # never retried
