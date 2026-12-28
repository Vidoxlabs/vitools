"""Tests for crucible.otel (M4): typed span tracing with the OTLP seam.

Covers the always-on JSONL span sink (line schema, parent-child linkage,
ordering, deterministic id factory), the OtelSink Protocol seam (fake
sink captures export calls), the warn-and-continue OTLP fallback
(missing endpoint / missing extra -> stderr warning + jsonl-only, never
an exit-6), headers presence-only hygiene, and the zero-network booby
trap.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import pytest
from crucible.otel import (
    SPAN_KINDS,
    JsonlSpanSink,
    OtelSink,
    Span,
    Tracer,
    otel_extra_available,
)


def _tracer(tmp_path: Path, **kwargs: Any) -> Tracer:
    kwargs.setdefault("jsonl_path", tmp_path / "traces.jsonl")
    return Tracer(**kwargs)


def _read_lines(path: Path) -> list[dict[str, Any]]:
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


class FakeSink:
    """The OtelSink Protocol fake: captures export calls, zero network."""

    def __init__(self) -> None:
        self.calls: list[list[Span]] = []

    def export(self, spans: list[Span]) -> None:
        self.calls.append(list(spans))


def test_span_kinds_are_the_four_typed_kinds() -> None:
    assert set(SPAN_KINDS) == {"tool_call", "reasoning", "state_transition", "memory_op"}


def test_jsonl_line_schema(tmp_path: Path) -> None:
    tracer = _tracer(tmp_path)
    span = tracer.start_span("search", "tool_call", attributes={"provider": "exa"})
    tracer.finish_span(span)
    lines = _read_lines(tmp_path / "traces.jsonl")
    assert len(lines) == 1
    line = lines[0]
    assert set(line) == {
        "trace_id",
        "span_id",
        "parent_span_id",
        "name",
        "kind",
        "attributes_json",
        "status",
        "started_at",
        "ended_at",
    }
    assert line["kind"] == "tool_call"
    assert line["name"] == "search"
    assert line["status"] == "ok"
    assert line["parent_span_id"] is None
    assert line["trace_id"].startswith("tr-")
    assert line["span_id"].startswith("sp-")
    assert len(line["trace_id"]) == 3 + 16
    assert len(line["span_id"]) == 3 + 16
    assert json.loads(line["attributes_json"]) == {"provider": "exa"}


def test_invalid_kind_rejected(tmp_path: Path) -> None:
    tracer = _tracer(tmp_path)
    with pytest.raises(ValueError, match="kind"):
        tracer.start_span("x", "vibes")


def test_parent_child_linkage_and_ordering(tmp_path: Path) -> None:
    tracer = _tracer(tmp_path)
    root = tracer.start_span("session", "state_transition")
    child = tracer.start_span("search", "tool_call", parent=root)
    grandchild = tracer.start_span("chunk_read", "memory_op", parent=child)
    for span in (root, child, grandchild):
        tracer.finish_span(span)
    lines = _read_lines(tmp_path / "traces.jsonl")
    assert [line["name"] for line in lines] == ["session", "search", "chunk_read"]
    assert lines[0]["parent_span_id"] is None
    assert lines[1]["parent_span_id"] == lines[0]["span_id"]
    assert lines[2]["parent_span_id"] == lines[1]["span_id"]
    # Children share the root's trace_id.
    assert lines[1]["trace_id"] == lines[0]["trace_id"]
    assert lines[2]["trace_id"] == lines[0]["trace_id"]
    # Span ids are distinct.
    assert len({line["span_id"] for line in lines}) == 3


def test_injectable_id_factory_deterministic(tmp_path: Path) -> None:
    def make_factory() -> Any:
        counter = {"n": 0}

        def factory(purpose: str) -> str:
            counter["n"] += 1
            prefix = "tr-" if purpose == "trace" else "sp-"
            return f"{prefix}{counter['n']:016x}"

        return factory

    fixed_now = lambda: "2026-12-28T12:00:00.000000+00:00"  # noqa: E731
    first = _tracer(tmp_path / "a", id_factory=make_factory(), now=fixed_now)
    root = first.start_span("session", "state_transition")
    first.finish_span(root)
    second = _tracer(tmp_path / "b", id_factory=make_factory(), now=fixed_now)
    root2 = second.start_span("session", "state_transition")
    second.finish_span(root2)
    lines_a = _read_lines(tmp_path / "a" / "traces.jsonl")
    lines_b = _read_lines(tmp_path / "b" / "traces.jsonl")
    assert lines_a == lines_b  # byte-identical span records
    assert lines_a[0]["trace_id"] == "tr-0000000000000001"
    assert lines_a[0]["span_id"] == "sp-0000000000000002"


def test_fake_sink_captures_export_calls(tmp_path: Path) -> None:
    """The OtelSink seam: a fake captures exactly what would be exported."""
    fake = FakeSink()
    assert isinstance(fake, OtelSink)
    tracer = _tracer(
        tmp_path,
        sink=fake,
        env={"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid:4318"},
        otel_available=True,
    )
    span = tracer.start_span("search", "tool_call")
    tracer.finish_span(span)
    assert len(fake.calls) == 1
    assert [s.name for s in fake.calls[0]] == ["search"]
    assert fake.calls[0][0].span_id == span.span_id
    # The JSONL sink still wrote the line (jsonl is always-on).
    assert len(_read_lines(tmp_path / "traces.jsonl")) == 1


def test_otlp_requested_without_endpoint_warns_and_continues(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """OTLP explicitly requested but no endpoint: warning + jsonl-only, no error."""
    tracer = _tracer(tmp_path, env={}, otel_available=True, otlp=True)
    span = tracer.start_span("search", "tool_call")
    tracer.finish_span(span)
    captured = capsys.readouterr()
    assert "OTEL_EXPORTER_OTLP_ENDPOINT" in captured.err
    assert len(_read_lines(tmp_path / "traces.jsonl")) == 1


def test_otlp_requested_without_extra_warns_and_continues(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Endpoint set but extra missing: stderr warning + jsonl-only, NO exit-6."""
    tracer = _tracer(
        tmp_path,
        env={"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid:4318"},
        otel_available=False,
    )
    span = tracer.start_span("search", "tool_call")
    tracer.finish_span(span)  # must NOT raise MissingPrerequisiteError
    captured = capsys.readouterr()
    assert "opentelemetry" in captured.err.lower() or "extra" in captured.err.lower()
    assert len(_read_lines(tmp_path / "traces.jsonl")) == 1


def test_no_otlp_requested_means_no_warning(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tracer = _tracer(tmp_path, env={})
    span = tracer.start_span("search", "tool_call")
    tracer.finish_span(span)
    captured = capsys.readouterr()
    assert captured.err == ""


def test_headers_presence_only_never_serialized(tmp_path: Path) -> None:
    """OTEL_EXPORTER_OTLP_HEADERS values never appear in spans, jsonl, or errors."""
    sentinel = "authorization=Bearer super-secret-header-value"
    fake = FakeSink()
    tracer = _tracer(
        tmp_path,
        sink=fake,
        env={
            "OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid:4318",
            "OTEL_EXPORTER_OTLP_HEADERS": sentinel,
        },
        otel_available=True,
    )
    span = tracer.start_span("search", "tool_call")
    tracer.finish_span(span)
    jsonl_text = (tmp_path / "traces.jsonl").read_text(encoding="utf-8")
    assert "super-secret-header-value" not in jsonl_text
    for call in fake.calls:
        for span in call:
            assert "super-secret-header-value" not in span.attributes_json
            assert "super-secret-header-value" not in span.name


def test_otel_extra_available_uses_find_spec_without_import() -> None:
    """The guard is a find_spec check; it never imports opentelemetry."""
    import sys

    before = set(sys.modules)
    result = otel_extra_available()
    assert isinstance(result, bool)
    assert not any(name.startswith("opentelemetry") for name in set(sys.modules) - before)


def test_jsonl_sink_appends_one_line_per_span(tmp_path: Path) -> None:
    sink = JsonlSpanSink(tmp_path / "traces.jsonl")
    tracer = Tracer(jsonl_path=tmp_path / "traces.jsonl", jsonl_sink=sink)
    for index in range(3):
        span = tracer.start_span(f"op-{index}", "reasoning")
        tracer.finish_span(span)
    lines = _read_lines(tmp_path / "traces.jsonl")
    assert [line["name"] for line in lines] == ["op-0", "op-1", "op-2"]


# --- Offline booby trap ---------------------------------------------------------


@pytest.fixture()
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Raise on any real socket activity (mirrors test_crucible_offline.py)."""

    def blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("REAL NETWORK I/O ATTEMPTED during an offline test")

    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


def test_booby_trap_negative_control(no_network: None) -> None:
    with pytest.raises(AssertionError, match="REAL NETWORK I/O"):
        socket.create_connection(("127.0.0.1", 9), timeout=1)


def test_tracer_flows_are_offline(tmp_path: Path, no_network: None) -> None:
    """jsonl + fake-sink + warn-and-continue flows: zero network I/O."""
    fake = FakeSink()
    tracer = _tracer(
        tmp_path,
        sink=fake,
        env={"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid:4318"},
        otel_available=True,
    )
    root = tracer.start_span("session", "state_transition")
    child = tracer.start_span("search", "tool_call", parent=root)
    tracer.finish_span(child)
    tracer.finish_span(root)
    assert len(fake.calls) == 2
    # The warn-and-continue path (extra missing) is offline too.
    quiet = _tracer(
        tmp_path / "quiet",
        env={"OTEL_EXPORTER_OTLP_ENDPOINT": "http://collector.invalid:4318"},
        otel_available=False,
    )
    span = quiet.start_span("search", "tool_call")
    quiet.finish_span(span)
    assert len(_read_lines(tmp_path / "quiet" / "traces.jsonl")) == 1
