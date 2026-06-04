"""Server-level tests via FastAPI's TestClient. Runs on the offline FakeBackend
(no ANTHROPIC_API_KEY), so these are deterministic and need no network."""
from __future__ import annotations

import json

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

client = TestClient(app)


def test_healthz_reports_metadata():
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "version" in body and "backend" in body
    assert "git_sha" in body and "build_time" in body


@pytest.mark.parametrize(
    "payload",
    [
        {"objective": ""},                       # too short
        {"objective": "ok", "budget": 0},        # below ge=1
        {"objective": "ok", "budget": 10**9},    # above le ceiling
        {"objective": "ok", "max_subtasks": -1}, # below ge=1
        {"objective": "x" * 20000},              # above max_length
    ],
)
def test_invalid_requests_are_rejected_422(payload):
    r = client.post("/run", json=payload)
    assert r.status_code == 422


def test_run_streams_full_lifecycle():
    r = client.post("/run", json={"objective": "Compare A vs B", "budget": 4000})
    assert r.status_code == 200
    assert "X-Request-ID" in r.headers

    events = []
    for line in r.text.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: ") :]))

    types = [e["type"] for e in events]
    assert types[0] == "run.start"
    assert "plan.done" in types
    assert types.count("worker.done") >= 1
    assert "run.done" in types
    assert types[-1] == "trace"
    # request correlation propagated to the stream
    assert all(e.get("request_id") for e in events if e["type"] != "trace")
    run_done = next(e for e in events if e["type"] == "run.done")
    assert "over_budget" in run_done and "budget" in run_done
