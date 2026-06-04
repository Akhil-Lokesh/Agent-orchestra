.PHONY: install-dev lint fmt type-check test all demo serve clean

install-dev:
	pip install -e ".[dev,server,anthropic]"

lint:
	ruff check orchestra app examples tests

fmt:
	ruff format orchestra app examples tests

type-check:
	mypy orchestra app

test:
	pytest -q

all: lint type-check test

demo:
	python -m examples.run_demo "Should a seed-stage startup adopt Kubernetes?"

serve:
	uvicorn app.main:app --reload

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache *.egg-info
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
