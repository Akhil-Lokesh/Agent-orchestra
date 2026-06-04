"""Tracing.

"If you can't show the trace, you can't show the bug." Every orchestrator
decision and every child call becomes a span in a tree. Spans take their parent
explicitly (no global stack) so concurrent fan-out is safe under asyncio.gather.
"""
from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from .types import new_id


@dataclass
class Span:
    id: str
    name: str
    parent_id: str | None
    start: float
    end: float | None = None
    status: str = "running"
    attributes: dict[str, Any] = field(default_factory=dict)
    children: list[Span] = field(default_factory=list)

    @property
    def elapsed_s(self) -> float | None:
        return None if self.end is None else self.end - self.start

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status,
            "elapsed_s": round(self.elapsed_s, 4) if self.elapsed_s is not None else None,
            "attributes": self.attributes,
            "children": [c.to_dict() for c in self.children],
        }


class Tracer:
    def __init__(self, run_id: str) -> None:
        self.run_id = run_id
        self.root = Span(id=new_id("span"), name="orchestrator", parent_id=None, start=time.time())

    @contextmanager
    def span(self, name: str, parent: Span, **attributes: Any) -> Iterator[Span]:
        s = Span(
            id=new_id("span"),
            name=name,
            parent_id=parent.id,
            start=time.time(),
            attributes=dict(attributes),
        )
        parent.children.append(s)  # asyncio is single-threaded: append between awaits is safe
        try:
            yield s
            if s.status == "running":
                s.status = "ok"
        except Exception as exc:  # noqa: BLE001 - record then re-raise
            s.status = "error"
            s.attributes.setdefault("error", repr(exc))
            raise
        finally:
            s.end = time.time()

    def finish(self, status: str = "ok") -> None:
        if self.root.end is None:
            self.root.end = time.time()
        self.root.status = status


def render_trace(span: Span, indent: int = 0) -> str:
    """ASCII tree of the trace, handy for logs and the CLI demo."""
    pad = "  " * indent
    elapsed = f"{span.elapsed_s * 1000:.0f}ms" if span.elapsed_s is not None else "…"
    toks = span.attributes.get("tokens")
    tok = f" · {toks}tok" if toks is not None else ""
    extra = ""
    if "status" in span.attributes and span.attributes["status"] != span.status:
        extra = f" ({span.attributes['status']})"
    lines = [f"{pad}{span.name} [{span.status}{extra}] {elapsed}{tok}"]
    lines += [render_trace(c, indent + 1) for c in span.children]
    return "\n".join(lines)


__all__ = ["Span", "Tracer", "render_trace"]
