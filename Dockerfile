# Minimal production image for the streaming SSE server.
#   docker build -t orchestra .
#   docker run -p 8000:8000 -e ANTHROPIC_API_KEY=sk-ant-... orchestra
# With no key it serves the deterministic FakeBackend.
FROM python:3.11-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    LOG_LEVEL=INFO

WORKDIR /app

COPY pyproject.toml README.md ./
COPY orchestra ./orchestra
COPY app ./app

RUN pip install --no-cache-dir ".[server,anthropic]"

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/healthz').status==200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
