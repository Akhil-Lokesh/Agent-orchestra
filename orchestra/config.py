"""Runtime configuration.

A single typed, env-driven config object so every operational lever — model,
budgets, concurrency, timeouts, log level — is discoverable in one place and
testable without scattering ``os.getenv`` calls across the codebase.

    from orchestra.config import RuntimeConfig
    cfg = RuntimeConfig.from_env()
"""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_MODEL = "claude-sonnet-4-6"


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if not raw or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if not raw or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class RuntimeConfig:
    """Immutable, env-driven configuration for a deployment.

    Every field maps to an environment variable via :meth:`from_env`, so the
    full operational surface is greppable in one place. ``git_sha`` and
    ``build_time`` default to ``"unknown"`` on a plain checkout and are meant to
    be injected at build time for traceable deploys.
    """

    model: str = DEFAULT_MODEL
    total_budget: int = 8000
    max_subtasks: int = 5
    compose_reserve_frac: float = 0.25
    max_concurrency: int = 5
    worker_timeout_s: float = 60.0
    log_level: str = "INFO"
    git_sha: str = "unknown"
    build_time: str = "unknown"

    @classmethod
    def from_env(cls) -> RuntimeConfig:
        return cls(
            model=os.getenv("ORCHESTRA_MODEL", DEFAULT_MODEL),
            total_budget=_env_int("ORCHESTRA_TOTAL_BUDGET", 8000),
            max_subtasks=_env_int("ORCHESTRA_MAX_SUBTASKS", 5),
            compose_reserve_frac=_env_float("ORCHESTRA_COMPOSE_RESERVE_FRAC", 0.25),
            max_concurrency=_env_int("ORCHESTRA_MAX_CONCURRENCY", 5),
            worker_timeout_s=_env_float("ORCHESTRA_WORKER_TIMEOUT_S", 60.0),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
            git_sha=os.getenv("GIT_SHA", "unknown"),
            build_time=os.getenv("BUILD_TIME", "unknown"),
        )


__all__ = ["RuntimeConfig", "DEFAULT_MODEL"]
