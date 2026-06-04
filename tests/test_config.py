"""Tests for the env-driven RuntimeConfig."""
from __future__ import annotations

from orchestra.config import DEFAULT_MODEL, RuntimeConfig


def test_defaults():
    c = RuntimeConfig()
    assert c.model == DEFAULT_MODEL
    assert c.total_budget == 8000
    assert c.max_subtasks == 5
    assert c.max_concurrency == 5
    assert c.worker_timeout_s == 60.0
    assert c.log_level == "INFO"
    assert c.git_sha == "unknown"


def test_from_env_reads_all_levers(monkeypatch):
    monkeypatch.setenv("ORCHESTRA_MODEL", "claude-x")
    monkeypatch.setenv("ORCHESTRA_TOTAL_BUDGET", "1234")
    monkeypatch.setenv("ORCHESTRA_MAX_SUBTASKS", "7")
    monkeypatch.setenv("ORCHESTRA_MAX_CONCURRENCY", "2")
    monkeypatch.setenv("ORCHESTRA_WORKER_TIMEOUT_S", "5.5")
    monkeypatch.setenv("ORCHESTRA_COMPOSE_RESERVE_FRAC", "0.3")
    monkeypatch.setenv("LOG_LEVEL", "debug")
    monkeypatch.setenv("GIT_SHA", "abc123")

    c = RuntimeConfig.from_env()
    assert c.model == "claude-x"
    assert c.total_budget == 1234
    assert c.max_subtasks == 7
    assert c.max_concurrency == 2
    assert c.worker_timeout_s == 5.5
    assert c.compose_reserve_frac == 0.3
    assert c.log_level == "DEBUG"  # normalized to upper
    assert c.git_sha == "abc123"


def test_from_env_falls_back_on_garbage(monkeypatch):
    monkeypatch.setenv("ORCHESTRA_TOTAL_BUDGET", "not-a-number")
    monkeypatch.setenv("ORCHESTRA_WORKER_TIMEOUT_S", "")
    c = RuntimeConfig.from_env()
    assert c.total_budget == 8000
    assert c.worker_timeout_s == 60.0


def test_config_is_frozen():
    c = RuntimeConfig()
    try:
        c.total_budget = 1  # type: ignore[misc]
    except Exception as exc:  # noqa: BLE001
        assert "FrozenInstance" in type(exc).__name__ or "frozen" in str(exc).lower()
    else:
        raise AssertionError("RuntimeConfig should be frozen")
