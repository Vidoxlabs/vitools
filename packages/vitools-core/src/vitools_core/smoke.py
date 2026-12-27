"""Smoke tester for ViTools units (``vitools smoke [<tool> | --all]``).

Two probe kinds, both callable against an ARBITRARY command (tests point them
at fixture scripts, not just workspace packages):

* CLI probe — run ``<command> --help`` and ``<command> --version`` and assert
  exit 0.
* MCP probe — launch ``<command>`` over stdio and perform a real JSON-RPC 2.0
  handshake (``initialize`` -> ``notifications/initialized`` -> ``tools/list``),
  asserting: zero stray non-JSON bytes on stdout (every line must parse as
  JSON-RPC), tool-list parity with the manifest's ``entrypoints.mcp.tools``,
  ToolAnnotations on every tool, inputSchema/outputSchema <= 16 KiB serialized,
  and tool names <= 44 chars.

Every subprocess call uses an argument list (never ``shell=True``), always has
a timeout, and always kills the child (process group on POSIX) on timeout or
failure — no orphans. Logging goes to stderr. Bundles are skipped with a
"skipped: skills-only" note.
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from vitools_core.errors import CommandError
from vitools_core.manifest import Unit, load_units, resolve_root

MAX_SCHEMA_BYTES = 16_384
MAX_TOOL_NAME_CHARS = 44
_PROTOCOL_VERSION = "2025-06-18"
_EXIT_GRACE_SECONDS = 5.0

CommandBuilder = Callable[[Unit, str], list[str]]
"""Builds the argv for one binary of a unit (default: ``uv run --package``)."""


@dataclass(frozen=True)
class SmokeResult:
    """The outcome of one probe against one command."""

    target: str
    ok: bool
    detail: str
    process: subprocess.Popen[bytes] | None = field(default=None, compare=False, repr=False)


@dataclass(frozen=True)
class UnitSmoke:
    """The smoke outcome for one unit (tool or bundle)."""

    slug: str
    kind: str
    skipped: str | None
    results: tuple[SmokeResult, ...]


@dataclass(frozen=True)
class SmokeReport:
    """The outcome of a whole ``vitools smoke`` run."""

    root: Path
    units: tuple[UnitSmoke, ...]

    @property
    def ok(self) -> bool:
        return all(result.ok for unit in self.units for result in unit.results)


def default_command_builder(unit: Unit, binary: str) -> list[str]:
    """The workspace command: ``uv run --package <package_name> <binary>``."""
    package = unit.runtime.package_name if unit.runtime is not None else unit.slug
    return ["uv", "run", "--package", package, binary]


# ---------------------------------------------------------------------------
# Process helpers
# ---------------------------------------------------------------------------


def _spawn(command: Sequence[str], *, cwd: Path | None) -> subprocess.Popen[bytes]:
    """Spawn a child in its own process group (POSIX) with piped stdio."""
    kwargs: dict[str, Any] = {}
    if sys.platform != "win32":  # mypy narrows sys.platform per target
        kwargs["start_new_session"] = True
    return subprocess.Popen(
        list(command),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=cwd,
        **kwargs,
    )


def _kill_process(proc: subprocess.Popen[bytes]) -> None:
    """Kill the process group (POSIX) or the process; reap it; no orphans."""
    with contextlib.suppress(OSError):
        if sys.platform != "win32":  # POSIX-only attrs; mypy skips this on win32
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=_EXIT_GRACE_SECONDS)


class _LinePump:
    """Daemon threads pumping child stdout lines into a queue and draining stderr."""

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        self.lines: queue.Queue[bytes] = queue.Queue()
        self.stderr_lines: deque[str] = deque(maxlen=50)
        self._proc = proc
        self._stdout_thread = threading.Thread(target=self._pump_stdout, daemon=True)
        self._stderr_thread = threading.Thread(target=self._pump_stderr, daemon=True)
        self._stdout_thread.start()
        self._stderr_thread.start()

    def _pump_stdout(self) -> None:
        stream = self._proc.stdout
        if stream is None:
            return
        while True:
            line = stream.readline()
            self.lines.put(line)
            if line == b"":
                return

    def _pump_stderr(self) -> None:
        stream = self._proc.stderr
        if stream is None:
            return
        while True:
            line = stream.readline()
            if line == b"":
                return
            self.stderr_lines.append(line.decode("utf-8", errors="replace").rstrip())

    def stderr_tail(self) -> str:
        return " | ".join(self.stderr_lines)[-300:]


def _validate_line(line: bytes) -> tuple[dict[str, Any] | None, str | None]:
    """Parse one stdout line; return (message, error). Every line must be JSON-RPC."""
    try:
        message: Any = json.loads(line)
    except json.JSONDecodeError:
        return None, f"stray non-JSON output on stdout: {line[:80]!r}"
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return None, f"stray non-JSON-RPC output on stdout: {line[:80]!r}"
    return message, None


# ---------------------------------------------------------------------------
# CLI probe
# ---------------------------------------------------------------------------


def smoke_cli_command(
    command: Sequence[str],
    *,
    timeout: float = 120.0,
    cwd: Path | None = None,
    target: str = "cli",
) -> SmokeResult:
    """Run ``<command> --help`` and ``<command> --version``; assert exit 0."""
    for flag in ("--help", "--version"):
        argv = [*command, flag]
        proc = _spawn(argv, cwd=cwd)
        try:
            _, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_process(proc)
            return SmokeResult(
                target,
                False,
                f"timeout after {timeout}s running {' '.join(argv)} (killed)",
                process=proc,
            )
        if proc.returncode != 0:
            tail = stderr.decode("utf-8", errors="replace").strip()[-200:]
            return SmokeResult(
                target,
                False,
                f"{flag} exited {proc.returncode} (expected 0): {tail}",
                process=proc,
            )
    return SmokeResult(target, True, "--help and --version exited 0", process=proc)


# ---------------------------------------------------------------------------
# MCP probe
# ---------------------------------------------------------------------------


def _send(proc: subprocess.Popen[bytes], message: dict[str, Any]) -> None:
    stdin = proc.stdin
    if stdin is None:
        raise CommandError("smoke: child stdin is unavailable (rule: smoke-spawn)", code=1)
    stdin.write((json.dumps(message) + "\n").encode("utf-8"))
    stdin.flush()


def _recv_response(
    pump: _LinePump, want_id: int, deadline: float, timeout: float
) -> tuple[dict[str, Any] | None, str | None]:
    """Read lines until the response with ``want_id``; validate every line."""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None, f"timeout after {timeout}s waiting for response id={want_id}"
        try:
            line = pump.lines.get(timeout=remaining)
        except queue.Empty:
            return None, f"timeout after {timeout}s waiting for response id={want_id}"
        if line == b"":
            return None, "server closed stdout before responding"
        message, error = _validate_line(line)
        if error is not None:
            return None, error
        if message is not None and message.get("id") == want_id:
            return message, None


def _drain_remaining(pump: _LinePump) -> str | None:
    """Validate every stdout line still queued after the handshake."""
    while True:
        try:
            line = pump.lines.get(timeout=0.2)
        except queue.Empty:
            return None
        if line == b"":
            return None
        _, error = _validate_line(line)
        if error is not None:
            return error


def _check_tools(tools: Any, declared: Sequence[str]) -> str | None:
    """Return a failure reason for the tools/list payload, or None when clean."""
    if not isinstance(tools, list):
        return "tools/list result carries no tools array"
    advertised: list[str] = []
    for entry in tools:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            return "tools/list entry is not a tool object with a string name"
        advertised.append(entry["name"])
    missing = [name for name in declared if name not in advertised]
    if missing:
        return f"declared tool(s) missing from tools/list: {', '.join(missing)}"
    extra = [name for name in advertised if name not in declared]
    if extra:
        return f"undeclared tool(s) advertised in tools/list: {', '.join(extra)}"
    for entry in tools:
        name = entry["name"]
        if len(name) > MAX_TOOL_NAME_CHARS:
            return f"tool name {name!r} exceeds {MAX_TOOL_NAME_CHARS} chars"
        if not isinstance(entry.get("annotations"), dict):
            return f"tool {name!r} does not advertise ToolAnnotations"
        for key in ("inputSchema", "outputSchema"):
            schema = entry.get(key)
            if schema is None:
                continue
            size = len(json.dumps(schema).encode("utf-8"))
            if size > MAX_SCHEMA_BYTES:
                return f"tool {name!r} {key} is {size} bytes (> {MAX_SCHEMA_BYTES})"
    return None


def smoke_mcp_command(
    command: Sequence[str],
    *,
    declared_tools: Sequence[str],
    timeout: float = 60.0,
    cwd: Path | None = None,
    target: str = "mcp",
) -> SmokeResult:
    """Launch an MCP stdio server and run the JSON-RPC handshake checks."""
    proc = _spawn(command, cwd=cwd)
    pump = _LinePump(proc)
    deadline = time.monotonic() + timeout

    def fail(reason: str) -> SmokeResult:
        _kill_process(proc)
        suffix = f" (stderr: {pump.stderr_tail()})" if pump.stderr_tail() else ""
        return SmokeResult(target, False, reason + suffix, process=proc)

    try:
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": _PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": {"name": "vitools-smoke", "version": "0.1.0"},
                },
            },
        )
        init, error = _recv_response(pump, 1, deadline, timeout)
        if error is not None:
            return fail(error)
        if init is None or "result" not in init:
            return fail(f"initialize refused: {json.dumps(init)[:200]}")

        _send(proc, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        listed, error = _recv_response(pump, 2, deadline, timeout)
        if error is not None:
            return fail(error)
        if listed is None or not isinstance(listed.get("result"), dict):
            return fail(f"tools/list refused: {json.dumps(listed)[:200]}")
        reason = _check_tools(listed["result"].get("tools"), declared_tools)
        if reason is not None:
            return fail(reason)

        # Stdout purity also covers everything emitted after tools/list.
        if proc.stdin is not None:
            proc.stdin.close()
        try:
            proc.wait(timeout=_EXIT_GRACE_SECONDS)
        except subprocess.TimeoutExpired:
            return fail("server did not exit on stdin close")
        error = _drain_remaining(pump)
        if error is not None:
            return fail(error)
    except (BrokenPipeError, OSError) as exc:
        return fail(f"server pipe failed: {exc}")
    return SmokeResult(
        target,
        True,
        f"handshake ok; {len(declared_tools)} tool(s) match the manifest",
        process=proc,
    )


# ---------------------------------------------------------------------------
# Workspace-level run
# ---------------------------------------------------------------------------


def run_smoke(
    root: Path | None,
    *,
    slug: str | None = None,
    all_units: bool = False,
    builder: CommandBuilder | None = None,
    cli_timeout: float = 120.0,
    mcp_timeout: float | None = None,
) -> SmokeReport:
    """Smoke every selected unit; bundles are skipped as skills-only."""
    resolved = resolve_root(root)
    if slug is None and not all_units:
        raise CommandError(
            "no target given (rule: smoke-usage; fix: pass a tool slug or --all)",
            code=2,
        )
    units, errors = load_units(resolved)
    if errors:
        messages = "; ".join(str(error) for error in errors)
        raise CommandError(
            f"unit manifest(s) do not validate: {messages} (rule: schema; fix: repair "
            "the manifest before smoking)",
            code=1,
        )
    if slug is not None:
        selected = [unit for unit in units if unit.slug == slug]
        if not selected:
            raise CommandError(
                f"unknown slug {slug!r} (rule: known-slug; fix: pass the slug of an "
                "existing tool in packages/ or bundle in bundles/, or --all)",
                code=2,
            )
    else:
        selected = units

    build = builder if builder is not None else default_command_builder
    reports: list[UnitSmoke] = []
    for unit in selected:
        reports.append(_smoke_unit(resolved, unit, build, cli_timeout, mcp_timeout))
    return SmokeReport(root=resolved, units=tuple(reports))


def _smoke_unit(
    root: Path,
    unit: Unit,
    builder: CommandBuilder,
    cli_timeout: float,
    mcp_timeout: float | None,
) -> UnitSmoke:
    if unit.kind == "bundle":
        return UnitSmoke(unit.slug, unit.kind, "skipped: skills-only (no code to smoke)", ())
    results: list[SmokeResult] = []
    entrypoints = unit.entrypoints
    cli = entrypoints.cli if entrypoints is not None else None
    mcp = entrypoints.mcp if entrypoints is not None else None
    if cli is not None:
        results.append(
            smoke_cli_command(
                builder(unit, cli.binary),
                timeout=cli_timeout,
                cwd=root,
                target=f"{unit.slug} cli",
            )
        )
    if mcp is not None:
        results.append(
            smoke_mcp_command(
                builder(unit, mcp.binary),
                declared_tools=mcp.tools,
                timeout=mcp_timeout if mcp_timeout is not None else mcp.startup_timeout_seconds,
                cwd=root,
                target=f"{unit.slug} mcp",
            )
        )
    if not results:
        return UnitSmoke(unit.slug, unit.kind, "skipped: no entrypoints declared", ())
    return UnitSmoke(unit.slug, unit.kind, None, tuple(results))


def log_smoke_report(report: SmokeReport) -> None:
    """Print the smoke report; diagnostics go to stderr."""
    for unit in report.units:
        if unit.skipped is not None:
            print(f"SKIP {unit.slug}: {unit.skipped}", file=sys.stderr)
            continue
        for result in unit.results:
            status = "PASS" if result.ok else "FAIL"
            print(f"{status} {result.target}: {result.detail}", file=sys.stderr)
