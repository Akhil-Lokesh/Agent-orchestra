"""Offline demo. Runs with the deterministic FakeBackend — no API key needed.

    python -m examples.run_demo "Should a seed-stage startup adopt Kubernetes?"

Set ANTHROPIC_API_KEY (and optionally ORCHESTRA_MODEL) to run against the real API:

    python -m examples.run_demo --live "..."
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from orchestra import Orchestrator, make_default_backend
from orchestra.backends import FakeBackend


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("objective", nargs="?", default="Explain how to choose a vector database for a RAG system.")
    parser.add_argument("--live", action="store_true", help="use the real backend if a key is configured")
    parser.add_argument("--budget", type=int, default=8000)
    args = parser.parse_args()

    backend = make_default_backend() if args.live else FakeBackend()
    orch = Orchestrator(backend, total_budget=args.budget)
    result = await orch.run(args.objective)

    bar = "=" * 70
    print(f"\n{bar}\nOBJECTIVE: {result.objective}\nbackend={backend.model}  run_id={result.run_id}\n{bar}")
    print("\nTRACE")
    print(render_trace_from_dict(result.trace))

    print("\nBUDGET")
    print(f"  total budget : {args.budget}")
    print(f"  spent        : {result.usage.total}  (prompt {result.usage.prompt} + completion {result.usage.completion})")
    for s in result.sub_results:
        print(f"    {s.subtask_id:6s} {s.status.value:16s} {s.usage.total:>5} tok  {s.elapsed_s*1000:>5.0f}ms")

    print(f"\nSTATUS: {result.status.value}   elapsed: {result.elapsed_s*1000:.0f}ms")
    print(f"\nANSWER\n{'-'*70}\n{result.answer}\n")


def render_trace_from_dict(node: dict, indent: int = 0) -> str:
    pad = "  " * indent
    el = f"{node['elapsed_s']*1000:.0f}ms" if node.get("elapsed_s") is not None else "…"
    toks = node["attributes"].get("tokens")
    tok = f" · {toks}tok" if toks is not None else ""
    sub = node["attributes"].get("status")
    extra = f" ({sub})" if sub and sub != node["status"] else ""
    lines = [f"{pad}{node['name']} [{node['status']}{extra}] {el}{tok}"]
    for c in node["children"]:
        lines.append(render_trace_from_dict(c, indent + 1))
    return "\n".join(lines)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
