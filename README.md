<div align="center">

# 🪄 orchestra

### A small, framework-free **multi-agent orchestrator** you can read end to end.

*Spawning sub-agents is easy. Orchestrating them — with budgets, traces, timeouts, and graceful degradation — is the job.*

![python](https://img.shields.io/badge/python-3.10%2B-blue)
![license](https://img.shields.io/badge/license-MIT-green)
![tests](https://img.shields.io/badge/tests-47%20passing-brightgreen)
![typing](https://img.shields.io/badge/mypy-clean-blue)
![lint](https://img.shields.io/badge/ruff-clean-black)
![deps](https://img.shields.io/badge/core%20deps-0-success)

</div>

---

A parent agent **decomposes** a task, **fans out** to child workers (in parallel where
dependencies allow), and **composes** their outputs into one coherent answer. The
interesting part isn't the fan-out — it's the **orchestrator-side rigor**. This
codebase is built around four pillars, then hardened for production:

| Pillar      | Lives in                     | What it gives you |
|-------------|------------------------------|-------------------|
| **TRACE**   | `orchestra/tracing.py`       | A tree of spans for every decision and child call — timing, tokens, status. If you can't show the trace, you can't show the bug. |
| **LOG**     | `orchestra/logging_setup.py` | One structured JSON event per line, correlated by `run_id` / `request_id`. |
| **BUDGET**  | `orchestra/budget.py`        | A total token cap, a compose reserve, an even per-child allocation, and an **atomic reservation gate** so concurrent workers skip rather than collectively overspend the pool. |
| **COMPOSE** | `orchestra/orchestrator.py`  | Child outputs merged into one answer, with gaps from failed / over-budget / skipped children surfaced rather than hidden. |

It runs fully **offline** with a deterministic fake backend (so the logic is
testable without spending a token) and against the **real Anthropic API** by
setting a key. **No agent framework** — the orchestration loop is ~200 lines that
are yours to read and explain.

```
              ┌────────────────────┐
              │    orchestrator    │   trace · log · budget · compose
              └─────────┬──────────┘
            ┌─────┬─────┼─────┬─────┐
          sub1  sub2  sub3  sub4  sub5      ← parallel where deps allow (capped)
          [▓░]  [▓▓]  [▓▓░] [▓░]  [skip]    ← per-child budgets · hard gate
                      │
                      └──────────►  composed answer  (+ explicit gaps)
```

## ✨ Features at a glance

| Capability | Where | Notes |
|---|---|---|
| Plan → fan-out → compose | `orchestrator.py` | Dependency layers, parallel within a layer |
| Pluggable backend (1-method protocol) | `backends.py` | `AnthropicBackend` ⇄ `FakeBackend`, interchangeable |
| Deterministic offline mode | `backends.py` | Demos + the entire test suite run with **no key** |
| Concurrency-safe span tree | `tracing.py` | Parent passed explicitly — safe under `asyncio.gather` |
| Structured JSON logging | `logging_setup.py` | `LOG_LEVEL`-driven; every line correlated |
| Atomic token budgeting | `budget.py` + `workers.py` | Per-child cap **and** an atomic reservation gate (no concurrent-overspend) |
| Per-worker timeout | `workers.py` | A hung call can't hang the run |
| Concurrency cap | `orchestrator.py` | Per-run `asyncio.Semaphore` |
| Retries + error classification | `backends.py` | Backoff + jitter on transient API errors only |
| Failure isolation | `workers.py` | A raising worker returns `ERROR`, never crashes the run |
| Request correlation | `app/main.py` | `request_id` threaded through logs **and** SSE events |
| Streaming server (SSE) | `app/main.py` | Watch a run unfold live |
| Optional tool-using workers | `tools.py` | Single-step tool hook, opt-in |
| Typed config | `config.py` | One env-driven `RuntimeConfig` for every lever |

## 🚀 Quickstart (offline, no key)

```bash
python -m venv .venv && source .venv/bin/activate
make install-dev                  # pip install -e ".[dev,server,anthropic]"
make test                         # 47 tests, all offline & deterministic
python -m examples.run_demo "Should a seed-stage startup adopt Kubernetes?"
```

The demo prints the **trace tree**, the **per-child budget breakdown**, and the
final composed answer:

```
TRACE
orchestrator [ok] 2ms
  plan        [ok] 0ms · 236tok
  worker:sub1 [ok] 1ms · 164tok
  worker:sub2 [ok] 1ms · 163tok
  worker:sub3 [ok] 0ms · 163tok
  compose     [ok] 0ms · 504tok

BUDGET
  total budget : 8000
  spent        : 1230  (prompt 782 + completion 448)
STATUS: ok
```

## 🔌 Run against the real API

```bash
export ANTHROPIC_API_KEY=sk-ant-...
export ORCHESTRA_MODEL=claude-sonnet-4-6      # whatever is current for you
python -m examples.run_demo --live "Compare REST vs GraphQL for a mobile backend"
```

## 📡 Streaming server (SSE)

```bash
make serve                        # uvicorn app.main:app --reload
curl -N -X POST localhost:8000/run \
  -H 'content-type: application/json' \
  -d '{"objective":"Compare REST vs GraphQL for a mobile backend","budget":6000}'
```

You watch the run unfold in real time — every event carries a `request_id` so a
UI (or your logs) can follow one request from ingress to answer:

```text
data: {"type": "run.start",   "run_id": "run_fc20", "request_id": "req_387f", ...}
data: {"type": "plan.done",   "subtasks": [...], "per_child_budget": 1500, ...}
data: {"type": "worker.done", "subtask": "sub1", "status": "ok", "tokens": 164, ...}
data: {"type": "worker.done", "subtask": "sub2", "status": "ok", "tokens": 163, ...}
data: {"type": "worker.done", "subtask": "sub3", "status": "ok", "tokens": 163, ...}
data: {"type": "compose.done","tokens": 504, ...}
data: {"type": "run.done",    "status": "ok", "usage": {"total": 1230}, "answer": "..."}
data: {"type": "trace",       "trace": { ...full span tree... }}
```

`GET /healthz` returns liveness + deploy metadata:

```json
{"ok": true, "backend": "claude-sonnet-4-6", "version": "0.1.0", "git_sha": "abc123", "build_time": "2026-06-02"}
```

## ⚙️ Configuration

Every operational lever lives in one typed, env-driven object
(`orchestra/config.py::RuntimeConfig`):

| Env var | Default | Meaning |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | If set, uses the real API; otherwise the offline `FakeBackend` |
| `ORCHESTRA_MODEL` | `claude-sonnet-4-6` | Model id (never pinned in code) |
| `ORCHESTRA_TOTAL_BUDGET` | `8000` | Total token cap for a run |
| `ORCHESTRA_MAX_SUBTASKS` | `5` | Plan size ceiling |
| `ORCHESTRA_COMPOSE_RESERVE_FRAC` | `0.25` | Fraction of budget held back for compose |
| `ORCHESTRA_MAX_CONCURRENCY` | `5` | Max workers in flight at once |
| `ORCHESTRA_WORKER_TIMEOUT_S` | `60` | Per-worker timeout |
| `LOG_LEVEL` | `INFO` | Log verbosity |
| `GIT_SHA` / `BUILD_TIME` | `unknown` | Deploy metadata surfaced by `/healthz` |

```python
from orchestra import Orchestrator, RuntimeConfig, make_default_backend

orch = Orchestrator.from_config(make_default_backend(), RuntimeConfig.from_env())
result = await orch.run("Design a launch checklist for a new mobile app.")
print(result.answer, result.status, result.usage.total)
```

## 🔭 How a run flows

1. **Plan** — the orchestrator asks the model for a JSON plan of ≤ `max_subtasks`
   subtasks, each with optional `tools` and `depends_on`. A malformed plan falls
   back to a single subtask (the run never dies on bad JSON).
2. **Allocate** — total budget minus a compose reserve, split evenly per child
   (never rounds to zero).
3. **Fan out** — subtasks run in dependency **layers**; everything in a layer runs
   concurrently up to `max_concurrency`. A dependency's output is passed forward
   as context. Each worker is **budget-gated, timed, and failure-isolated**.
4. **Compose** — successful outputs are merged into one answer; failed,
   over-budget, and skipped subtasks are listed as explicit gaps.

Every step is a span on the trace and a line in the structured log.

## 🛡️ Production hardening

This started as a clean teaching loop; the following make it deployable:

- **Atomic budget gate** — a worker *reserves* its output budget from the shared
  pool before calling the backend (no `await` between reading the pool and
  reserving it), so concurrent siblings in a layer can't all pass a stale reading
  and overspend. A worker the pool can't cover is `SKIPPED` before any API call.
- **Per-worker timeout** — `asyncio.wait_for` bounds every child call; a timeout
  becomes an isolated `ERROR`, the rest of the run proceeds.
- **Concurrency cap** — a per-run semaphore bounds in-flight calls.
- **Retries with backoff + jitter** — transient API errors (rate-limit, overload,
  connection, timeout) are retried; auth / bad-request fail fast. Errors are
  **classified** (`error_type`, `retryable`) onto the span and the log.
- **Graceful degradation** — failed / skipped children never crash the run; the
  answer is composed from what succeeded, with gaps named.
- **Correlation** — `request_id` (HTTP edge) + `run_id` (orchestrator) on every
  log line and SSE event.

## 🧰 Tool-using workers (optional)

The `tools` field on a `Subtask` can actually *do* something. Pass a
`ToolRegistry` and each worker invokes its declared tools once, folding the
output into its prompt — a deliberately minimal single-step hook, not a heavy
ReAct subsystem. The default path (no registry) is byte-for-byte unchanged.

```python
from orchestra import Orchestrator, default_tool_registry, Tool, ToolRegistry

registry = ToolRegistry([Tool("now", "returns a timestamp", lambda _: "2026-06-02")])
orch = Orchestrator(make_default_backend(), tool_registry=registry)
```

## 🗂️ Layout

```
orchestra/
  config.py           RuntimeConfig — one env-driven, typed config object
  types.py            dataclasses: Subtask, SubResult, Plan, RunResult, TokenUsage, Status
  backends.py         LLMBackend protocol · AnthropicBackend (+retries) · FakeBackend (offline)
  budget.py           BudgetManager — allocate / charge / can_afford / remaining
  tracing.py          Tracer + Span tree (concurrency-safe), render_trace()
  logging_setup.py    JSON structured logging (LOG_LEVEL-driven)
  tools.py            optional single-step tool registry
  workers.py          run_worker(): budget-gated, timed, traced, failure-isolated
  orchestrator.py     plan → fan out → compose; streaming hook; correlation
app/main.py           FastAPI + SSE, request_id, /healthz with deploy metadata
examples/run_demo.py  offline CLI demo
tests/                47 tests (run, parallelism, budget reservation, timeout,
                      deps remap, failure, retries, tools, config, trace, server)
Dockerfile            minimal production image for the SSE server
```

## 🧪 Develop & test

```bash
make install-dev     # editable install with dev + server + anthropic extras
make lint            # ruff
make type-check      # mypy (clean)
make test            # pytest -q  (47 tests, offline, deterministic)
make all             # all three gates — exactly what CI runs
```

CI (`.github/workflows/ci.yml`) runs lint + type-check + test on Python
**3.10 / 3.11 / 3.12**. The suite never needs an API key or network — new
behaviour is driven through `FakeBackend`'s knobs (`latency`, `plan_json`,
`fail_on`, `work_fn`, `record`).

## 🐳 Docker

```bash
docker build -t orchestra .
docker run -p 8000:8000 -e ANTHROPIC_API_KEY=sk-ant-... orchestra
# no key? it serves the deterministic FakeBackend, with a /healthz HEALTHCHECK
```

## 🧭 Design notes

- **No framework on purpose.** The orchestration loop is a couple hundred lines
  you can walk through; tracing, budgeting, and composition aren't hidden behind
  a graph DSL.
- **Backend is a one-method protocol** (`complete`), so the real API and the
  offline fake are interchangeable and the whole system is testable without a key.
- **Spans take their parent explicitly** (no global current-span stack), which is
  what makes concurrent fan-out safe.
- **Zero core dependencies.** The library imports with nothing installed; the
  server and SDK are optional extras.

## 🪜 Extending

- **Multi-step tool loops** — `tools.py` is single-step today; grow it into a
  per-child ReAct / function-calling loop (the `tools` field already carries the
  allowed set).
- **Persistence / resumability** — checkpoint `RunResult` + per-subtask state to
  make runs durable and resumable.
- **Eval harness** — score plans (right subtasks?) and answers (LLM-as-judge).
- **OpenTelemetry export** — the span tree maps cleanly onto OTel spans.

## 📄 License

MIT — see [LICENSE](LICENSE).
