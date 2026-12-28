"""Typed span tracing for Crucible (M4): always-on JSONL + optional OTLP.

The BASE install always writes typed spans — ``tool_call``,
``reasoning``, ``state_transition``, ``memory_op`` — as JSON lines to the
session's ``traces.jsonl`` (one line per finished span, deterministic
key order). Parent-child linkage: a child span created with
``parent=<Span>`` inherits the parent's ``trace_id`` and records the
parent's ``span_id`` in ``parent_span_id``; root spans start a new trace.

ID format (documented, injectable for deterministic tests):
``trace_id`` = ``"tr-" + 16 lowercase hex``, ``span_id`` = ``"sp-" + 16
lowercase hex``. The default factory derives the hex from
``uuid.uuid4().hex[:16]``; tests inject a scripted
``id_factory(purpose)`` (purpose is ``"trace"`` or ``"span"``).

``OtelSink`` is the mission-mandated external-boundary Protocol seam
(``export(spans)``); tests inject fakes and never touch a collector.

OTLP export (the ``[otel]`` extra) is REQUESTED when an
``OTEL_EXPORTER_OTLP_ENDPOINT`` env value is present, a sink is
injected, or ``otlp=True`` is passed. Behavior when requested but not
serviceable — **warn-and-continue, never a hard failure** (recorded in
docs/decisions.md): tracing must not break the research flow, so unlike
the sandbox/vectors guards there is NO exit-6 here.

- requested + endpoint present + extra importable -> export via the
  injected sink or the lazy :class:`OtlpSpanSink` (opentelemetry imports
  are lazy, inside methods, guarded by find_spec);
- requested + endpoint MISSING -> one stderr warning naming
  ``OTEL_EXPORTER_OTLP_ENDPOINT`` + jsonl-only continuation;
- requested + extra MISSING -> one stderr warning naming the ``[otel]``
  extra + jsonl-only continuation.

``OTEL_EXPORTER_OTLP_HEADERS`` is read for PRESENCE only: header values
are never logged, serialized into spans, or included in error text.
"""

from __future__ import annotations

import json
import os
import sys
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from crucible.db import utcnow_iso

#: The four typed span kinds (the only valid ``kind`` values).
SPAN_KINDS: tuple[str, ...] = ("tool_call", "reasoning", "state_transition", "memory_op")

#: Env vars configuring the optional OTLP exporter (presence only).
ENV_OTLP_ENDPOINT = "OTEL_EXPORTER_OTLP_ENDPOINT"
ENV_OTLP_HEADERS = "OTEL_EXPORTER_OTLP_HEADERS"


@dataclass(frozen=True)
class Span:
    """One typed span; ``attributes_json`` is deterministic (sorted keys)."""

    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    kind: str
    attributes_json: str
    status: str
    started_at: str
    ended_at: str

    def to_line(self) -> dict[str, str | None]:
        """The JSONL line record (fixed key set, deterministic order)."""
        return {
            "trace_id": self.trace_id,
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name,
            "kind": self.kind,
            "attributes_json": self.attributes_json,
            "status": self.status,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
        }


def _default_id_factory(purpose: str) -> str:
    prefix = "tr-" if purpose == "trace" else "sp-"
    return prefix + uuid.uuid4().hex[:16]


def otel_extra_available() -> bool:
    """find_spec guard for the ``[otel]`` extra — never imports it."""
    return find_spec("opentelemetry.sdk") is not None


@runtime_checkable
class OtelSink(Protocol):
    """The external-boundary seam for span export (fakes in tests)."""

    def export(self, spans: list[Span]) -> None:
        """Export one batch of finished spans."""
        ...


class JsonlSpanSink:
    """The always-on base sink: one JSON line per span, append-only.

    Appending (not atomic-rewrite) is the documented choice: traces are
    an append-only log, and a crash mid-write loses at most one line.
    """

    def __init__(self, path: Path) -> None:
        self.path = path

    def append(self, span: Span) -> None:
        """Append one deterministic JSON line for ``span``."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(span.to_line(), sort_keys=True, ensure_ascii=False)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(line + "\n")


class OtlpSpanSink:
    """The lazy OTLP HTTP exporter (``[otel]`` extra); tests inject fakes.

    ALL opentelemetry imports are lazy (inside ``_export``) and guarded
    by :func:`otel_extra_available`. Endpoint from
    ``OTEL_EXPORTER_OTLP_ENDPOINT``; headers from
    ``OTEL_EXPORTER_OTLP_HEADERS`` — presence only, never logged or
    serialized. Never exercised against a real collector in tests.
    """

    def __init__(self, env: Mapping[str, str] | None = None) -> None:
        self._env = dict(env) if env is not None else dict(os.environ)

    def export(self, spans: list[Span]) -> None:
        """Export via the opentelemetry SDK (lazy import, find_spec-guarded)."""
        if not otel_extra_available():
            print(
                "crucible otel: the [otel] extra is not installed; "
                "continuing jsonl-only (install vitools-crucible[otel])",
                file=sys.stderr,
            )
            return
        self._export(spans)

    def _export(self, spans: list[Span]) -> None:
        from opentelemetry import trace  # lazy: guarded by otel_extra_available
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        endpoint = self._env.get(ENV_OTLP_ENDPOINT, "")
        headers_raw = self._env.get(ENV_OTLP_HEADERS, "")
        headers = {}
        if headers_raw:
            for pair in headers_raw.split(","):
                if "=" in pair:
                    key, value = pair.split("=", 1)
                    headers[key.strip()] = value.strip()
        exporter = OTLPSpanExporter(
            endpoint=endpoint or None,
            headers=headers or None,
        )
        provider = TracerProvider()
        provider.add_span_processor(BatchSpanProcessor(exporter))
        tracer = provider.get_tracer("crucible")
        for span in spans:
            with tracer.start_as_current_span(span.name) as otel_span:
                otel_span.set_attribute("crucible.span_id", span.span_id)
                otel_span.set_attribute("crucible.trace_id", span.trace_id)
                otel_span.set_attribute("crucible.kind", span.kind)
        provider.shutdown()
        _ = trace  # the API import above is intentional (SDK pairing)


class Tracer:
    """The session tracer: always-on JSONL + optional OTLP export.

    Spans are RECORDED when finished (:meth:`finish_span` writes the
    JSONL line and exports the batch); an unfinished span is not
    recorded, so callers use :meth:`span` (context manager, auto-finish
    with status ``error`` on exception) or finish explicitly. OTLP
    fallback is warn-and-continue (see the module docstring) — never an
    exit-6.
    """

    def __init__(
        self,
        jsonl_path: Path,
        *,
        sink: OtelSink | None = None,
        jsonl_sink: JsonlSpanSink | None = None,
        id_factory: Callable[[str], str] | None = None,
        now: Callable[[], str] = utcnow_iso,
        env: Mapping[str, str] | None = None,
        otel_available: bool | None = None,
        otlp: bool = False,
    ) -> None:
        self._jsonl = jsonl_sink if jsonl_sink is not None else JsonlSpanSink(jsonl_path)
        self._id_factory = id_factory if id_factory is not None else _default_id_factory
        self._now = now
        self._env = dict(env) if env is not None else dict(os.environ)
        self._sink = sink
        endpoint = self._env.get(ENV_OTLP_ENDPOINT, "").strip()
        requested = otlp or bool(endpoint) or sink is not None
        available = otel_available if otel_available is not None else otel_extra_available()
        self._exporting = False
        if requested:
            if not endpoint:
                print(
                    f"crucible otel: OTLP export requested but {ENV_OTLP_ENDPOINT} "
                    "is not set; continuing jsonl-only",
                    file=sys.stderr,
                )
            elif not available:
                print(
                    "crucible otel: OTLP export requested but the [otel] extra "
                    "(opentelemetry) is not installed; continuing jsonl-only",
                    file=sys.stderr,
                )
            else:
                self._exporting = True
                if self._sink is None:
                    self._sink = OtlpSpanSink(self._env)

    def start_span(
        self,
        name: str,
        kind: str,
        *,
        parent: Span | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> Span:
        """Create a span; children inherit the parent's trace_id."""
        if kind not in SPAN_KINDS:
            raise ValueError(f"invalid span kind {kind!r}; expected one of {SPAN_KINDS}")
        now_iso = self._now()
        trace_id = parent.trace_id if parent is not None else self._id_factory("trace")
        return Span(
            trace_id=trace_id,
            span_id=self._id_factory("span"),
            parent_span_id=parent.span_id if parent is not None else None,
            name=name,
            kind=kind,
            attributes_json=json.dumps(dict(attributes or {}), sort_keys=True),
            status="ok",
            started_at=now_iso,
            ended_at=now_iso,
        )

    def finish_span(self, span: Span, *, status: str = "ok") -> Span:
        """Record a finished span: JSONL line + optional sink export."""
        finished = replace(span, status=status, ended_at=self._now())
        self._jsonl.append(finished)
        if self._exporting and self._sink is not None:
            self._sink.export([finished])
        return finished

    def span(
        self,
        name: str,
        kind: str,
        *,
        parent: Span | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> _SpanContext:
        """Context manager: auto-finish (status ``error`` on exception)."""
        return _SpanContext(self, name, kind, parent=parent, attributes=attributes)


class _SpanContext:
    """The ``Tracer.span`` context manager (auto-finish semantics)."""

    def __init__(
        self,
        tracer: Tracer,
        name: str,
        kind: str,
        *,
        parent: Span | None = None,
        attributes: Mapping[str, Any] | None = None,
    ) -> None:
        self._tracer = tracer
        self._name = name
        self._kind = kind
        self._parent = parent
        self._attributes = attributes
        self.span: Span | None = None

    def __enter__(self) -> Span:
        self.span = self._tracer.start_span(
            self._name, self._kind, parent=self._parent, attributes=self._attributes
        )
        return self.span

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        assert self.span is not None
        self._tracer.finish_span(self.span, status="error" if exc_type else "ok")


__all__ = [
    "ENV_OTLP_ENDPOINT",
    "ENV_OTLP_HEADERS",
    "SPAN_KINDS",
    "JsonlSpanSink",
    "OtelSink",
    "OtlpSpanSink",
    "Span",
    "Tracer",
    "otel_extra_available",
]
