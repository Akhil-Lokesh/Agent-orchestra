# Contributing

Thanks for your interest in improving **orchestra**. The codebase is small on
purpose — the orchestration loop is meant to be read end to end — so changes
should keep it tight and well tested.

## Dev setup

```bash
python -m venv .venv && source .venv/bin/activate
make install-dev          # pip install -e ".[dev,server,anthropic]"
```

## The gates (run before every PR)

```bash
make lint                 # ruff check
make type-check           # mypy orchestra app
make test                 # pytest -q  (all offline, deterministic)
# or simply:
make all
```

CI runs the exact same three gates on Python 3.10 / 3.11 / 3.12. Keep the suite
**green and offline** — tests must not require an API key or network. Drive new
behaviour through `FakeBackend`'s knobs (`latency`, `plan_json`, `fail_on`,
`work_fn`, `record`).

## Conventions

- Format with `make fmt` (ruff format); 4-space indent, LF, final newline.
- Prefer the standard library; new runtime dependencies need a clear reason.
- Every new behaviour gets a test in the same PR.
- Keep `__all__` and the `orchestra/__init__.py` public surface in sync.

## PR checklist

- [ ] `make all` passes locally
- [ ] New/changed behaviour is covered by a deterministic test
- [ ] Public API changes are reflected in `__init__.py` and the README
