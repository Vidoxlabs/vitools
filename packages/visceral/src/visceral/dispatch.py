"""Headless CLI worker dispatch, cross-lab verifier, and waterfall runner.

Provides concrete subprocess-backed :data:`visceral.orchestrator.WorkerFn` and
:data:`visceral.orchestrator.VerifierFn` implementations over
:mod:`visceral.providers`:

- :func:`build_clean_child_env` — strips ambient harness-detection markers
  (``CLAUDECODE``, ``CLAUDE_CODE_ENTRYPOINT``, ``CODEX_HOME``,
  ``CURSOR_AGENT``, ``VIBE_HOME``, ``ANTIGRAVITY_AGENT``, ``OPENCODE``) when
  spawning child CLIs unless explicitly listed in ``spec.preserve_env``, while
  preserving ``PATH``, ``HOME``, ``USER``, ``LANG``, ``TMPDIR``, and OAuth/XDG
  environment variables.
- :func:`build_provider_command` — headless non-interactive argv builder for
  ``claude-code``, ``codex`` (``--sandbox read-only`` for ``recon``/``verify``
  and read-only ``spec`` advisory passes, ``--sandbox workspace-write`` for
  writable worker tasks), ``mistral-vibe``, ``antigravity``
  (``-p --mode accept-edits``, never ``--mode plan``), ``grok-build``, and
  ``opencode``.
- :class:`SubprocessWorker` — executes a :class:`HandoffPacket` with optional
  ``task_stage_resolver`` and ``full_swarm`` ``spec``/contract synthesis
  escalation, automatic HTTP 429 / quota-exhaustion cooldown recording and
  fallback across eligible providers, plus a git-porcelain lease-containment
  guard that fails tasks modifying unleased paths while leaving the working tree
  untouched.
- :func:`run_spec_advisory` — strictly read-only Stage 2 ``spec`` synthesis
  pre-pass with 429 cooldown fallback across ``stage="spec"`` providers.
- :class:`CrossLabVerifier` — verifies completed tasks using a provider whose
  ``vendor`` differs from the task worker's ``vendor`` whenever a second lab is
  available, combined with optional ``shlex.split`` (``shell=False``) check
  commands.
- :func:`dispatch_waterfall` — runs the full 4-stage Visceral waterfall
  (``recon`` -> ``plan`` -> optional Stage 2 ``spec`` pre-pass -> ``run`` ->
  ``verify`` -> ``learn``) and returns a structured :class:`DispatchReceipt`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field

from visceral import db
from visceral.errors import VisceralError
from visceral.orchestrator import (
    VerificationOutcome,
    WorkerOutcome,
    _match_pattern,
    learn,
    noop_verifier,
    noop_worker,
    plan,
    recon,
    run,
    verify,
)
from visceral.paths import fold_folder_name
from visceral.planner import HandoffPacket, TaskSpec
from visceral.providers import (
    PROVIDER_STAGES,
    BinaryResolver,
    ProviderHarness,
    ProviderSpec,
    ProviderStage,
    RoutingPolicy,
    inspect_providers,
    load_routing_policy,
    record_provider_attempt,
    select_provider,
)

#: Alias for worker task handoff packets passed to stage resolvers.
TaskPacket = HandoffPacket

#: Optional per-task stage resolver seam for :class:`SubprocessWorker`.
type TaskStageResolver = Callable[[HandoffPacket], ProviderStage]

#: Execution backend choices shared by CLI and MCP surfaces.
DispatchBackend = Literal["noop", "subprocess"]
BACKEND_MODES: tuple[DispatchBackend, ...] = ("noop", "subprocess")

#: Ambient harness-detection environment markers stripped from child CLI envs.
HARNESS_DETECTION_ENV_VARS: frozenset[str] = frozenset(
    {
        "CLAUDECODE",
        "CLAUDE_CODE_ENTRYPOINT",
        "CODEX_HOME",
        "CURSOR_AGENT",
        "VIBE_HOME",
        "ANTIGRAVITY_AGENT",
        "OPENCODE",
    }
)

#: Documented rate-limit / quota-exhaustion substrings detected in CLI output.
RATE_LIMIT_PATTERNS: tuple[str, ...] = (
    "rate limit",
    "rate_limit",
    "quota",
    "429",
    "usage limit",
    "too many requests",
    "resource_exhausted",
)

_RATE_LIMIT_RE = re.compile(
    r"(?:rate[\s_-]?limit|quota|(?<![0-9])429(?![0-9])"
    r"|usage[\s_-]?limit|too\s+many\s+requests|resource_exhausted)",
    re.IGNORECASE,
)

_VERDICT_FAIL_RE = re.compile(r"^\s*VERDICT\s*:\s*FAIL(?:ED)?\b", re.IGNORECASE | re.MULTILINE)
_FENCED_JSON_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.DOTALL | re.IGNORECASE)

_SPEC_TAG_PREFIX_RE = re.compile(
    r"^\s*(?:\[\s*(?:spec|specification|contract)\s*\]|(?:spec|specification|contract)\s*:)",
    re.IGNORECASE,
)
_SPEC_NOUN_RE = re.compile(
    r"\b(?:spec|specs|specification|specifications|contract|contracts)\b",
    re.IGNORECASE,
)
_SPEC_INTENT_RE = re.compile(
    r"\b(?:synthesi[sz]\w*|draft\w*|design\w*|defin\w*|author\w*|architect\w*"
    r"|interface\w*|schema\w*|boundary|boundaries|protocol\w*|rfc|adr|formaliz\w*)\b",
    re.IGNORECASE,
)
_SPEC_WRITE_VERB_RE = re.compile(
    r"^\s*(?:write|create|produce|document|build|outline)\b",
    re.IGNORECASE,
)
_SPEC_REFERENCE_ONLY_RE = re.compile(
    r"\b(?:per|from|against|according\s+to|matching)\s+(?:the\s+)?(?:spec|specification|contract)s?\b",
    re.IGNORECASE,
)
_SPEC_META_VALUES: frozenset[str] = frozenset(
    {
        "spec",
        "contract",
        "specification",
        "spec_synthesis",
        "contract_synthesis",
        "architecture_spec",
    }
)

_GIT_TIMEOUT_SECONDS = 30.0
_EXIT_GRACE_SECONDS = 5.0
_MAX_HASH_FILE_BYTES = 10 * 1024 * 1024
_MAX_DIFF_CHARS = 8_000
_MAX_SUMMARY_CHARS = 400

_IGNORED_SNAPSHOT_ROOTS_FOLDED: frozenset[str] = frozenset(
    {fold_folder_name(db.STATE_DIR_NAME), fold_folder_name(".git")}
)


@dataclass(frozen=True)
class SubprocessResult:
    """Raw outcome of one spawned headless CLI or check subprocess."""

    argv: tuple[str, ...]
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    last_message: str = ""


class CommandRunner(Protocol):
    """Injectable subprocess execution seam (zero network/LLM calls in tests)."""

    def __call__(
        self,
        argv: Sequence[str],
        *,
        cwd: Path,
        env: Mapping[str, str],
        timeout_seconds: float,
    ) -> SubprocessResult: ...


@dataclass(frozen=True)
class CheckCommandOutcome:
    """Outcome of an optional deterministic check command (``shell=False``)."""

    argv: tuple[str, ...]
    passed: bool
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False


@dataclass(frozen=True)
class FileSnapshot:
    """Content and porcelain state fingerprint for one workspace path."""

    status_xy: str
    exists: bool
    size: int
    sha256: str


@dataclass(frozen=True)
class WorkspaceSnapshot:
    """Pre/post worker workspace snapshot for lease-containment verification."""

    method: Literal["git_porcelain_z", "filesystem"]
    files: dict[str, FileSnapshot]


class TaskProviderAssignment(BaseModel):
    """Provider assignment recorded for one task stage execution."""

    model_config = ConfigDict(frozen=True)

    task_id: str
    stage: ProviderStage
    provider_id: str
    vendor: str
    harness: ProviderHarness
    model: str | None = None
    status: str
    cross_lab: bool | None = None
    attempts: list[str] = Field(default_factory=list)


class SpecAdvisoryOutcome(BaseModel):
    """Outcome of a strictly read-only Stage 2 ``spec`` advisory pass."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    task_id: str = "spec-advisory"
    stage: Literal["spec"] = "spec"
    status: Literal["completed", "failed"]
    provider_id: str | None = None
    vendor: str | None = None
    harness: ProviderHarness | None = None
    model: str | None = None
    exit_code: int | None = None
    summary: str = ""
    attempts: list[str] = Field(default_factory=list)
    lease_violation: bool = False
    offending_paths: list[str] = Field(default_factory=list)
    assignment: TaskProviderAssignment | None = None


class LeaseViolationRecord(BaseModel):
    """Record of unleased file modifications caught after a worker run."""

    model_config = ConfigDict(frozen=True)

    task_id: str
    provider_id: str | None = None
    leased_patterns: list[str] = Field(default_factory=list)
    offending_paths: list[str] = Field(default_factory=list)


class DispatchReceipt(BaseModel):
    """Structured receipt emitted by :func:`dispatch_waterfall` / ``visceral dispatch``."""

    model_config = ConfigDict(frozen=True)

    run_id: str
    backend: DispatchBackend
    mode: str
    score: int
    files_scanned: int
    waves: int
    executed: list[str]
    verified: list[str]
    failed: list[str]
    skipped: list[str]
    learnings_recorded: int
    learnings_export_path: str | None = None
    provider_assignments: list[TaskProviderAssignment] = Field(default_factory=list)
    cooldowns: dict[str, str] = Field(default_factory=dict)
    lease_violations: list[LeaseViolationRecord] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Child environment scrubbing
# ---------------------------------------------------------------------------


def build_clean_child_env(
    base_env: Mapping[str, str] | None = None,
    *,
    spec: ProviderSpec | None = None,
    preserve_env: Collection[str] = (),
) -> dict[str, str]:
    """Build a child CLI environment stripped of harness-detection markers.

    Removes :data:`HARNESS_DETECTION_ENV_VARS` (``CLAUDECODE``,
    ``CLAUDE_CODE_ENTRYPOINT``, ``CODEX_HOME``, ``CURSOR_AGENT``,
    ``VIBE_HOME``, ``ANTIGRAVITY_AGENT``, ``OPENCODE``) unless explicitly
    listed in ``spec.preserve_env`` or ``preserve_env``. Preserves ``PATH``,
    ``HOME``, ``USER``, ``LANG``, ``TMPDIR``, and OAuth/XDG home variables.
    """
    source = os.environ if base_env is None else base_env
    preserved: set[str] = set(preserve_env)
    if spec is not None:
        preserved.update(spec.preserve_env)
    clean = {str(k): str(v) for k, v in source.items()}
    for marker in HARNESS_DETECTION_ENV_VARS:
        if marker not in preserved:
            clean.pop(marker, None)
    return clean


# ---------------------------------------------------------------------------
# Headless CLI command builders & prompts
# ---------------------------------------------------------------------------


def _reject_antigravity_plan_mode(extra_args: Sequence[str]) -> None:
    """Forbid ``--mode plan`` / ``--mode=plan`` on headless Antigravity runs."""
    for idx, token in enumerate(extra_args):
        normalized = token.strip().lower()
        if normalized == "--mode=plan":
            raise VisceralError.config_invalid(
                "antigravity headless dispatch forbids '--mode=plan'; use '--mode accept-edits'"
            )
        if normalized == "--mode" and idx + 1 < len(extra_args):
            next_token = extra_args[idx + 1].strip().lower()
            if next_token == "plan":
                raise VisceralError.config_invalid(
                    "antigravity headless dispatch forbids '--mode plan'; use '--mode accept-edits'"
                )


def build_provider_command(
    spec: ProviderSpec,
    prompt: str,
    *,
    stage: ProviderStage = "implement",
    output_last_message_path: Path | None = None,
    read_only: bool | None = None,
) -> list[str]:
    """Build the non-interactive CLI argument vector for ``spec``.

    Grounded in live CLI ``--help`` contracts:
    - ``claude-code``: ``claude -p <prompt> --output-format json`` (+ ``--model``)
    - ``codex``: ``codex exec --sandbox <mode> --json [-o <file>] [--model <m>] <prompt>``
    - ``mistral-vibe``: ``vibe --prompt <prompt>``
    - ``antigravity``: ``agy -p --mode accept-edits [--model <m>] <prompt>`` (never ``--mode plan``)
    - ``grok-build``: ``grok -p <prompt>``
    - ``opencode``: ``opencode run [--model <m>] <prompt>``
    """
    harness = spec.harness
    if harness == "claude-code":
        cmd = [spec.binary, "-p", prompt, "--output-format", "json"]
        if spec.model:
            cmd.extend(["--model", spec.model])
        if spec.extra_args:
            cmd.extend(spec.extra_args)
        return cmd

    if harness == "codex":
        is_read_only = stage in ("recon", "verify") if read_only is None else read_only
        sandbox = "read-only" if is_read_only else "workspace-write"
        cmd = [spec.binary, "exec", "--sandbox", sandbox, "--json"]
        if output_last_message_path is not None:
            cmd.extend(["-o", str(output_last_message_path)])
        if spec.model:
            cmd.extend(["--model", spec.model])
        if spec.extra_args:
            cmd.extend(spec.extra_args)
        cmd.append(prompt)
        return cmd

    if harness == "mistral-vibe":
        cmd = [spec.binary, "--prompt", prompt]
        if spec.extra_args:
            cmd.extend(spec.extra_args)
        return cmd

    if harness == "antigravity":
        _reject_antigravity_plan_mode(spec.extra_args)
        cmd = [spec.binary, "-p", "--mode", "accept-edits"]
        if spec.model:
            cmd.extend(["--model", spec.model])
        if spec.extra_args:
            cmd.extend(spec.extra_args)
        cmd.append(prompt)
        return cmd

    if harness == "grok-build":
        cmd = [spec.binary, "-p", prompt]
        if spec.extra_args:
            cmd.extend(spec.extra_args)
        return cmd

    if harness == "opencode":
        cmd = [spec.binary, "run"]
        if spec.model:
            cmd.extend(["--model", spec.model])
        if spec.extra_args:
            cmd.extend(spec.extra_args)
        cmd.append(prompt)
        return cmd

    raise VisceralError.config_invalid(f"unsupported provider harness: {harness!r}")


def build_worker_prompt(packet: HandoffPacket) -> str:
    """Format a deterministic worker prompt from a :class:`HandoffPacket`."""
    patterns = ", ".join(packet.patterns) if packet.patterns else "(none)"
    acceptance_lines = (
        "\n".join(f"- {criterion}" for criterion in packet.acceptance)
        if packet.acceptance
        else "- Complete the task cleanly within leased patterns."
    )
    return (
        f"Visceral Task Execution (run_id={packet.run_id}, task_id={packet.task_id}, "
        f"wave={packet.wave}, mode={packet.mode})\n"
        f"Title: {packet.title}\n"
        f"Allowed leased file patterns (DO NOT touch files outside these globs or .visceral/): "
        f"{patterns}\n"
        f"Acceptance criteria:\n{acceptance_lines}\n"
        "Summarize the changes made when finished."
    )


def build_spec_advisory_prompt(
    *,
    run_id: str,
    tasks: Sequence[TaskSpec] = (),
    ambiguity_level: int = 2,
) -> str:
    """Format a strictly read-only Stage 2 ``spec`` synthesis advisory prompt."""
    task_lines = (
        "\n".join(
            f"- {task.task_id}: {task.title} "
            f"(patterns: {', '.join(task.patterns) if task.patterns else '(none)'})"
            for task in tasks
        )
        if tasks
        else "- (no tasks specified)"
    )
    return (
        f"Visceral Stage 2 Read-Only Spec Synthesis (run_id={run_id}, "
        f"ambiguity_level={ambiguity_level})\n"
        "STRICT READ-ONLY ADVISORY PASS: Do NOT create, modify, or delete any files.\n"
        f"Planned tasks:\n{task_lines}\n"
        "Synthesize interface contracts, boundary invariants, and risk notes for these tasks."
    )


def _metadata_requests_spec_synthesis(meta: Mapping[str, Any]) -> bool:
    """Check whether a task/run metadata mapping explicitly requests ``spec`` synthesis."""
    for bool_key in ("spec_synthesis", "contract_synthesis", "escalate_spec", "is_spec"):
        if meta.get(bool_key) is True:
            return True
    for str_key in ("stage", "phase", "kind", "role", "task_type", "category"):
        raw = meta.get(str_key)
        if isinstance(raw, str) and raw.strip().lower() in _SPEC_META_VALUES:
            return True
    nested = meta.get("metadata")
    if isinstance(nested, Mapping):
        return _metadata_requests_spec_synthesis(nested)
    return False


def _title_requests_spec_synthesis(title: str) -> bool:
    """Check whether a ``full_swarm`` task title requests contract/spec synthesis."""
    if _SPEC_TAG_PREFIX_RE.search(title) is not None:
        return True
    if _SPEC_NOUN_RE.search(title) is None:
        return False
    if _SPEC_REFERENCE_ONLY_RE.search(title) is not None:
        return False
    if _SPEC_INTENT_RE.search(title) is not None:
        return True
    return _SPEC_WRITE_VERB_RE.search(title) is not None


def task_requests_spec_synthesis(
    packet: HandoffPacket,
    *,
    metadata: Mapping[str, Any] | None = None,
) -> bool:
    """Return ``True`` when ``packet`` in ``full_swarm`` mode requests ``spec`` synthesis."""
    if packet.mode != "full_swarm":
        return False
    if metadata is not None and _metadata_requests_spec_synthesis(metadata):
        return True
    packet_meta = getattr(packet, "metadata", None)
    if isinstance(packet_meta, Mapping) and _metadata_requests_spec_synthesis(packet_meta):
        return True
    if packet.model_extra and _metadata_requests_spec_synthesis(packet.model_extra):
        return True
    return _title_requests_spec_synthesis(packet.title)


def build_verifier_prompt(
    packet: HandoffPacket,
    *,
    git_status_summary: str = "",
    git_diff_summary: str = "",
) -> str:
    """Format a read-only cross-lab verification prompt for ``packet``."""
    patterns = ", ".join(packet.patterns) if packet.patterns else "(none)"
    acceptance_lines = (
        "\n".join(f"- {criterion}" for criterion in packet.acceptance)
        if packet.acceptance
        else "- Task changes are consistent and stay within leased patterns."
    )
    status_block = git_status_summary.strip() or "(clean or unavailable)"
    diff_block = git_diff_summary.strip() or "(no tracked diff)"
    return (
        f"Visceral Cross-Lab Read-Only Verification (run_id={packet.run_id}, "
        f"task_id={packet.task_id})\n"
        "STRICT READ-ONLY AUDIT: Do NOT create, modify, or delete any files.\n"
        f"Task title: {packet.title}\n"
        f"Leased file patterns: {patterns}\n"
        f"Acceptance criteria:\n{acceptance_lines}\n\n"
        f"Workspace status:\n{status_block}\n\n"
        f"Diff excerpt:\n{diff_block}\n\n"
        "Audit the changes against every acceptance criterion and leased pattern. "
        'End the response with either "VERDICT: PASS" or "VERDICT: FAIL" '
        '(or JSON {"verdict": "passed"|"failed", "reason": "..."}).'
    )


# ---------------------------------------------------------------------------
# Safe subprocess execution & rate-limit detection
# ---------------------------------------------------------------------------


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate a timed-out subprocess and its process group cleanly."""
    with contextlib.suppress(OSError):
        if sys.platform != "win32":
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        else:
            proc.kill()
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=_EXIT_GRACE_SECONDS)


def run_subprocess_command(
    argv: Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str],
    timeout_seconds: float,
) -> SubprocessResult:
    """Execute ``argv`` with ``shell=False``, timeout, and process-group cleanup."""
    cmd_tuple = tuple(str(part) for part in argv)
    try:
        proc = subprocess.Popen(
            list(cmd_tuple),
            cwd=cwd,
            env=dict(env),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            start_new_session=(sys.platform != "win32"),
        )
    except OSError as exc:
        return SubprocessResult(
            argv=cmd_tuple,
            exit_code=127,
            stdout="",
            stderr=f"failed to spawn {cmd_tuple[0]!r}: {exc}",
            timed_out=False,
        )
    try:
        stdout, stderr = proc.communicate(timeout=timeout_seconds)
    except subprocess.TimeoutExpired:
        _kill_process_tree(proc)
        return SubprocessResult(
            argv=cmd_tuple,
            exit_code=124,
            stdout="",
            stderr=f"command timed out after {timeout_seconds}s",
            timed_out=True,
        )
    return SubprocessResult(
        argv=cmd_tuple,
        exit_code=proc.returncode,
        stdout=stdout or "",
        stderr=stderr or "",
        timed_out=False,
    )


def _compact_text(text: str, *, limit: int = _MAX_SUMMARY_CHARS) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    return collapsed[: limit - 1] + "…"


def _iter_json_objects(text: str) -> list[dict[str, Any]]:
    """Extract top-level JSON objects from single-JSON, JSONL, or fenced blocks."""
    stripped = text.strip()
    if not stripped:
        return []
    found: list[dict[str, Any]] = []
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            found.append(parsed)
            return found
    except json.JSONDecodeError:
        pass
    for line in stripped.splitlines():
        candidate = line.strip()
        if not candidate.startswith("{"):
            continue
        with contextlib.suppress(json.JSONDecodeError):
            item = json.loads(candidate)
            if isinstance(item, dict):
                found.append(item)
    for match in _FENCED_JSON_RE.finditer(stripped):
        with contextlib.suppress(json.JSONDecodeError):
            item = json.loads(match.group(1))
            if isinstance(item, dict):
                found.append(item)
    return found


def _json_object_indicates_error(obj: dict[str, Any]) -> bool:
    if obj.get("is_error") is True:
        return True
    obj_type = str(obj.get("type", "")).lower()
    if obj_type in ("error", "turn.failed"):
        return True
    obj_status = str(obj.get("status", "")).lower()
    if obj_status in ("error", "failed"):
        return True
    err_val = obj.get("error")
    return bool(err_val)


def detect_rate_limit(
    exit_code: int | None,
    stdout: str,
    stderr: str = "",
    last_message: str = "",
) -> tuple[bool, str]:
    """Detect HTTP 429 or quota-exhaustion errors across exit codes, stderr, and JSON."""
    if exit_code == 429:
        detail = _compact_text(stderr or stdout or last_message or "HTTP 429 rate limit")
        return True, detail

    if exit_code is not None and exit_code != 0:
        combined = "\n".join(part for part in (stderr, stdout, last_message) if part)
        match = _RATE_LIMIT_RE.search(combined)
        if match is not None:
            return True, _compact_text(combined)
        return False, ""

    for stream_text in (stdout, last_message):
        for obj in _iter_json_objects(stream_text):
            if _json_object_indicates_error(obj):
                serialized = json.dumps(obj, ensure_ascii=False)
                if _RATE_LIMIT_RE.search(serialized) is not None:
                    return True, _compact_text(serialized)
    return False, ""


def _has_structured_cli_error(result: SubprocessResult) -> tuple[bool, str]:
    """Check whether an exit-0 JSON CLI payload explicitly flagged ``is_error``."""
    for obj in _iter_json_objects(result.stdout):
        if obj.get("is_error") is True:
            msg = str(obj.get("result") or obj.get("error") or json.dumps(obj))
            return True, _compact_text(msg)
    return False, ""


def _extract_response_summary(result: SubprocessResult) -> str:
    """Extract a concise human-readable summary from CLI output."""
    if result.last_message.strip():
        return _compact_text(result.last_message)
    for obj in _iter_json_objects(result.stdout):
        for key in ("result", "message", "summary", "text", "reason"):
            val = obj.get(key)
            if isinstance(val, str) and val.strip():
                return _compact_text(val)
    if result.stdout.strip():
        return _compact_text(result.stdout)
    if result.stderr.strip():
        return _compact_text(result.stderr)
    return f"exit_code={result.exit_code}"


def run_check_command(
    check_cmd: str | Sequence[str],
    *,
    cwd: Path,
    env: Mapping[str, str] | None = None,
    timeout_seconds: float = 300.0,
    runner: CommandRunner | None = None,
) -> CheckCommandOutcome:
    """Run an optional deterministic check command via ``shlex.split`` (``shell=False``)."""
    if isinstance(check_cmd, str):
        stripped = check_cmd.strip()
        if not stripped:
            raise VisceralError.config_invalid("check_cmd must not be empty")
        try:
            argv = tuple(shlex.split(stripped))
        except ValueError as exc:
            raise VisceralError.config_invalid(f"invalid check_cmd quoting: {exc}") from exc
    else:
        argv = tuple(str(part) for part in check_cmd if str(part))
    if not argv:
        raise VisceralError.config_invalid("check_cmd parsed to an empty argument list")

    child_env = build_clean_child_env(env)
    exec_fn = runner if runner is not None else run_subprocess_command
    res = exec_fn(argv, cwd=cwd, env=child_env, timeout_seconds=timeout_seconds)
    passed = res.exit_code == 0 and not res.timed_out
    return CheckCommandOutcome(
        argv=argv,
        passed=passed,
        exit_code=res.exit_code,
        stdout=res.stdout,
        stderr=res.stderr,
        timed_out=res.timed_out,
    )


# ---------------------------------------------------------------------------
# Workspace snapshot & lease-containment guard
# ---------------------------------------------------------------------------


def _is_ignored_snapshot_path(rel_posix_path: str) -> bool:
    """Ignore ``.visceral/**`` and ``.git/**`` during workspace lease checks."""
    cleaned = rel_posix_path.strip("/")
    if not cleaned:
        return True
    first_segment = cleaned.split("/", 1)[0]
    return fold_folder_name(first_segment) in _IGNORED_SNAPSHOT_ROOTS_FOLDED


def _fingerprint_file(path: Path, *, status_xy: str) -> FileSnapshot:
    """Compute a deterministic content fingerprint for one path."""
    try:
        st = path.lstat()
    except OSError:
        return FileSnapshot(status_xy=status_xy, exists=False, size=0, sha256="")
    if path.is_symlink():
        try:
            target = os.readlink(path)
        except OSError:
            target = ""
        digest = hashlib.sha256(f"symlink:{target}".encode()).hexdigest()
        return FileSnapshot(status_xy=status_xy, exists=True, size=st.st_size, sha256=digest)
    if not path.is_file():
        return FileSnapshot(status_xy=status_xy, exists=True, size=st.st_size, sha256="dir")
    if st.st_size > _MAX_HASH_FILE_BYTES:
        digest = f"large:{st.st_size}:{st.st_mtime_ns}"
        return FileSnapshot(status_xy=status_xy, exists=True, size=st.st_size, sha256=digest)
    try:
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        digest = f"unreadable:{st.st_size}:{st.st_mtime_ns}"
    return FileSnapshot(status_xy=status_xy, exists=True, size=st.st_size, sha256=digest)


def _run_git_readonly(
    root: Path,
    git_args: Sequence[str],
    *,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess[str] | None:
    """Run a read-only ``GIT_OPTIONAL_LOCKS=0 git --no-optional-locks`` command."""
    base = dict(os.environ if env is None else env)
    base["GIT_OPTIONAL_LOCKS"] = "0"
    base["GIT_CEILING_DIRECTORIES"] = str(root.parent)
    argv = ["git", "--no-optional-locks", "-C", str(root), *git_args]
    try:
        return subprocess.run(
            argv,
            env=base,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _parse_porcelain_z(output: str) -> list[tuple[str, str]]:
    """Parse ``git status --porcelain=v1 -z -uall`` NUL-delimited output."""
    tokens = output.split("\0")
    index = 0
    entries: list[tuple[str, str]] = []
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if len(token) < 4 or token[2] != " ":
            continue
        xy = token[:2]
        rel_path = token[3:]
        entries.append((xy, rel_path))
        if "R" in xy or "C" in xy:
            if index < len(tokens) and tokens[index]:
                entries.append((xy, tokens[index]))
            index += 1
    return entries


def snapshot_workspace(
    root: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> WorkspaceSnapshot:
    """Snapshot modified and untracked paths under ``root`` without locks.

    Uses ``GIT_OPTIONAL_LOCKS=0 git --no-optional-locks status --porcelain=v1 -z -uall``
    in real Git repositories, falling back to a filesystem walk for synthetic
    test roots that only have an empty ``.git/`` directory.
    """
    resolved_root = root.expanduser().resolve()
    proc = _run_git_readonly(
        resolved_root,
        ["status", "--porcelain=v1", "-z", "-uall"],
        env=env,
    )
    if proc is not None and proc.returncode == 0:
        files: dict[str, FileSnapshot] = {}
        for xy, rel_posix in _parse_porcelain_z(proc.stdout):
            normalized = rel_posix.replace("\\", "/").strip("/")
            if _is_ignored_snapshot_path(normalized):
                continue
            files[normalized] = _fingerprint_file(resolved_root / normalized, status_xy=xy)
        return WorkspaceSnapshot(method="git_porcelain_z", files=files)

    fs_files: dict[str, FileSnapshot] = {}
    for dirpath, dirnames, filenames in os.walk(resolved_root):
        dirnames[:] = sorted(
            d
            for d in dirnames
            if fold_folder_name(d) not in _IGNORED_SNAPSHOT_ROOTS_FOLDED
            and not (Path(dirpath) / d).is_symlink()
        )
        for filename in sorted(filenames):
            full = Path(dirpath) / filename
            rel = full.relative_to(resolved_root).as_posix()
            if _is_ignored_snapshot_path(rel):
                continue
            fs_files[rel] = _fingerprint_file(full, status_xy="FS")
    return WorkspaceSnapshot(method="filesystem", files=fs_files)


def detect_changed_paths(before: WorkspaceSnapshot, after: WorkspaceSnapshot) -> list[str]:
    """Return sorted repo-relative POSIX paths created, modified, or deleted."""
    changed: set[str] = set()
    for rel_path, after_snap in after.files.items():
        if _is_ignored_snapshot_path(rel_path):
            continue
        before_snap = before.files.get(rel_path)
        if before_snap != after_snap:
            changed.add(rel_path)
    if before.method == "filesystem" and after.method == "filesystem":
        for rel_path in before.files:
            if not _is_ignored_snapshot_path(rel_path) and rel_path not in after.files:
                changed.add(rel_path)
    return sorted(changed)


def find_lease_violations(
    changed_paths: Sequence[str],
    patterns: Sequence[str],
) -> list[str]:
    """Return sorted paths from ``changed_paths`` matching zero globs in ``patterns``."""
    offending: list[str] = []
    for rel_path in sorted(set(changed_paths)):
        if _is_ignored_snapshot_path(rel_path):
            continue
        if not patterns or not any(_match_pattern(pattern, rel_path) for pattern in patterns):
            offending.append(rel_path)
    return offending


# ---------------------------------------------------------------------------
# Event helpers & binary resolution
# ---------------------------------------------------------------------------


def _record_dispatch_event(
    conn: sqlite3.Connection,
    *,
    run_id: str,
    kind: str,
    payload: dict[str, object],
    now: datetime | None = None,
) -> None:
    ts = db.utcnow_iso() if now is None else now.isoformat(timespec="microseconds")
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO events (run_id, ts, kind, payload_json) VALUES (?, ?, ?, ?)",
            (run_id, ts, kind, json.dumps(payload, sort_keys=True)),
        )


def _make_binary_resolver(
    which: BinaryResolver | None,
    env: Mapping[str, str] | None,
) -> BinaryResolver:
    if which is not None:
        return which
    if env is not None and "PATH" in env:
        path_val = env.get("PATH")
        return lambda binary: shutil.which(binary, path=path_val)
    return shutil.which


def _filter_policy_excluding_ids(
    policy: RoutingPolicy,
    excluded_ids: set[str],
) -> RoutingPolicy:
    if not excluded_ids:
        return policy
    remaining = tuple(spec for spec in policy.providers if spec.provider_id not in excluded_ids)
    return RoutingPolicy(
        version=policy.version,
        providers=remaining,
        metadata=policy.metadata,
        source=policy.source,
        source_path=policy.source_path,
    )


def _invoke_provider_cli(
    spec: ProviderSpec,
    prompt: str,
    *,
    stage: ProviderStage,
    cwd: Path,
    base_env: Mapping[str, str] | None,
    runner: CommandRunner,
    read_only: bool | None = None,
) -> SubprocessResult:
    """Spawn one provider CLI invocation in a clean child environment."""
    child_env = build_clean_child_env(base_env, spec=spec)
    if spec.harness == "codex":
        with tempfile.TemporaryDirectory(prefix="visceral-codex-") as tmp_dir:
            msg_path = Path(tmp_dir) / "last-message.txt"
            argv = build_provider_command(
                spec,
                prompt,
                stage=stage,
                output_last_message_path=msg_path,
                read_only=read_only,
            )
            res = runner(
                argv,
                cwd=cwd,
                env=child_env,
                timeout_seconds=float(spec.timeout_seconds),
            )
            last_msg = ""
            if msg_path.is_file():
                with contextlib.suppress(OSError):
                    last_msg = msg_path.read_text(encoding="utf-8", errors="replace")
            return SubprocessResult(
                argv=res.argv,
                exit_code=res.exit_code,
                stdout=res.stdout,
                stderr=res.stderr,
                timed_out=res.timed_out,
                last_message=last_msg or res.last_message,
            )

    argv = build_provider_command(spec, prompt, stage=stage, read_only=read_only)
    return runner(
        argv,
        cwd=cwd,
        env=child_env,
        timeout_seconds=float(spec.timeout_seconds),
    )


# ---------------------------------------------------------------------------
# SubprocessWorker (WorkerFn)
# ---------------------------------------------------------------------------


class SubprocessWorker:
    """Real subprocess :data:`WorkerFn` seam with 429 fallback and lease guard."""

    def __init__(
        self,
        root: Path,
        *,
        policy: RoutingPolicy | None = None,
        providers_config: Path | str | None = None,
        stage: ProviderStage = "implement",
        task_stage_resolver: TaskStageResolver | None = None,
        env: Mapping[str, str] | None = None,
        runner: CommandRunner | None = None,
        which: BinaryResolver | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.root = root.expanduser().resolve()
        self._env = dict(env) if env is not None else None
        self._which = _make_binary_resolver(which, self._env)
        self.policy = (
            policy
            if policy is not None
            else load_routing_policy(self.root, config_path=providers_config, which=self._which)
        )
        self.stage: ProviderStage = stage
        self.task_stage_resolver: TaskStageResolver | None = task_stage_resolver
        self._runner: CommandRunner = runner if runner is not None else run_subprocess_command
        self._now_fn = now_fn

    def _now(self) -> datetime | None:
        return self._now_fn() if self._now_fn is not None else None

    def _load_packet_metadata(
        self,
        conn: sqlite3.Connection,
        packet: HandoffPacket,
    ) -> dict[str, Any]:
        """Gather optional task/run metadata persisted alongside ``packet``."""
        merged: dict[str, Any] = {}
        run_row = conn.execute(
            "SELECT meta_json FROM runs WHERE run_id = ?",
            (packet.run_id,),
        ).fetchone()
        if run_row is not None and run_row["meta_json"]:
            with contextlib.suppress(json.JSONDecodeError):
                run_meta = json.loads(cast(str, run_row["meta_json"]))
                if isinstance(run_meta, dict):
                    task_stages = run_meta.get("task_stages")
                    if isinstance(task_stages, Mapping):
                        mapped_stage = task_stages.get(packet.task_id)
                        if isinstance(mapped_stage, str):
                            merged["stage"] = mapped_stage
                    spec_tasks = run_meta.get("spec_tasks")
                    if isinstance(spec_tasks, list) and packet.task_id in spec_tasks:
                        merged["spec_synthesis"] = True
                    task_metadata = run_meta.get("task_metadata")
                    if isinstance(task_metadata, Mapping):
                        per_task = task_metadata.get(packet.task_id)
                        if isinstance(per_task, Mapping):
                            merged.update(per_task)

        task_row = conn.execute(
            "SELECT meta_json FROM tasks WHERE run_id = ? AND task_id = ?",
            (packet.run_id, packet.task_id),
        ).fetchone()
        if task_row is not None and task_row["meta_json"]:
            with contextlib.suppress(json.JSONDecodeError):
                task_meta = json.loads(cast(str, task_row["meta_json"]))
                if isinstance(task_meta, dict):
                    merged.update(task_meta)
        return merged

    def _resolve_packet_stage(
        self,
        conn: sqlite3.Connection,
        packet: HandoffPacket,
    ) -> ProviderStage:
        """Resolve execution stage via ``task_stage_resolver`` or ``full_swarm`` escalation."""
        if self.task_stage_resolver is not None:
            resolved = self.task_stage_resolver(packet)
            if resolved not in PROVIDER_STAGES:
                valid = ", ".join(PROVIDER_STAGES)
                raise VisceralError.config_invalid(
                    f"task_stage_resolver returned unknown stage {resolved!r}; valid: {valid}"
                )
            return resolved
        if self.stage == "implement" and packet.mode == "full_swarm":
            stored_meta = self._load_packet_metadata(conn, packet)
            if task_requests_spec_synthesis(packet, metadata=stored_meta):
                return "spec"
        return self.stage

    def __call__(self, packet: HandoffPacket) -> WorkerOutcome:
        """Execute ``packet`` against the highest-priority eligible CLI provider."""
        before_snapshot = snapshot_workspace(self.root, env=self._env)
        prompt = build_worker_prompt(packet)
        attempted_ids: set[str] = set()
        attempt_chain: list[str] = []
        last_rate_limit_detail = ""

        conn = db.connect(self.root)
        try:
            active_stage = self._resolve_packet_stage(conn, packet)
            read_only = active_stage in ("recon", "verify") or (
                active_stage == "spec" and not packet.patterns
            )
            while True:
                now = self._now()
                candidate_policy = _filter_policy_excluding_ids(self.policy, attempted_ids)
                try:
                    spec = select_provider(
                        conn,
                        candidate_policy,
                        stage=active_stage,
                        which=self._which,
                        now=now,
                    )
                except VisceralError as exc:
                    summary = exc.message
                    if last_rate_limit_detail:
                        summary = (
                            f"{exc.message} (after rate-limit fallback: {last_rate_limit_detail})"
                        )
                    _record_dispatch_event(
                        conn,
                        run_id=packet.run_id,
                        kind="task_dispatched",
                        payload={
                            "task_id": packet.task_id,
                            "stage": active_stage,
                            "provider_id": None,
                            "vendor": None,
                            "harness": None,
                            "model": None,
                            "status": "failed",
                            "error_code": exc.code,
                            "attempts": attempt_chain,
                            "lease_violation": False,
                            "offending_paths": [],
                        },
                        now=now,
                    )
                    return WorkerOutcome(
                        task_id=packet.task_id,
                        status="failed",
                        summary=f"[{exc.code}] {summary}",
                        details={
                            "stage": active_stage,
                            "error_code": exc.code,
                            "attempts": list(attempt_chain),
                            "lease_violation": False,
                        },
                    )

                attempted_ids.add(spec.provider_id)
                attempt_chain.append(spec.provider_id)

                result = _invoke_provider_cli(
                    spec,
                    prompt,
                    stage=active_stage,
                    cwd=self.root,
                    base_env=self._env,
                    runner=self._runner,
                    read_only=read_only,
                )

                now_after = self._now()
                rate_limited, rl_detail = detect_rate_limit(
                    result.exit_code,
                    result.stdout,
                    result.stderr,
                    result.last_message,
                )
                if rate_limited:
                    last_rate_limit_detail = f"{spec.provider_id}: {rl_detail}"
                    record_provider_attempt(
                        conn,
                        provider_id=spec.provider_id,
                        vendor=spec.vendor,
                        succeeded=False,
                        rate_limited=True,
                        exit_code=result.exit_code,
                        error_summary=rl_detail,
                        cooldown_seconds=spec.cooldown_seconds_on_limit,
                        now=now_after,
                    )
                    _record_dispatch_event(
                        conn,
                        run_id=packet.run_id,
                        kind="provider_fallback",
                        payload={
                            "task_id": packet.task_id,
                            "stage": active_stage,
                            "from_provider_id": spec.provider_id,
                            "from_vendor": spec.vendor,
                            "reason": "rate_limited",
                            "exit_code": result.exit_code,
                            "detail": rl_detail,
                        },
                        now=now_after,
                    )
                    continue

                structured_err, structured_msg = _has_structured_cli_error(result)
                transport_ok = result.exit_code == 0 and not result.timed_out and not structured_err
                err_summary = ""
                if not transport_ok:
                    err_summary = (
                        structured_msg
                        or _compact_text(result.stderr or result.stdout)
                        or f"exit_code={result.exit_code}"
                    )

                record_provider_attempt(
                    conn,
                    provider_id=spec.provider_id,
                    vendor=spec.vendor,
                    succeeded=transport_ok,
                    rate_limited=False,
                    exit_code=result.exit_code,
                    error_summary=err_summary,
                    cooldown_seconds=spec.cooldown_seconds_on_limit,
                    now=now_after,
                )

                after_snapshot = snapshot_workspace(self.root, env=self._env)
                changed_paths = detect_changed_paths(before_snapshot, after_snapshot)
                offending_paths = find_lease_violations(changed_paths, packet.patterns)

                if offending_paths:
                    violation_summary = (
                        f"lease_violation: task {packet.task_id!r} modified unleased path(s): "
                        f"{', '.join(offending_paths)}"
                    )
                    _record_dispatch_event(
                        conn,
                        run_id=packet.run_id,
                        kind="lease_violation",
                        payload={
                            "task_id": packet.task_id,
                            "provider_id": spec.provider_id,
                            "vendor": spec.vendor,
                            "leased_patterns": list(packet.patterns),
                            "offending_paths": offending_paths,
                        },
                        now=now_after,
                    )
                    _record_dispatch_event(
                        conn,
                        run_id=packet.run_id,
                        kind="task_dispatched",
                        payload={
                            "task_id": packet.task_id,
                            "stage": active_stage,
                            "provider_id": spec.provider_id,
                            "vendor": spec.vendor,
                            "harness": spec.harness,
                            "model": spec.model,
                            "status": "failed",
                            "exit_code": result.exit_code,
                            "attempts": attempt_chain,
                            "changed_paths": changed_paths,
                            "lease_violation": True,
                            "offending_paths": offending_paths,
                        },
                        now=now_after,
                    )
                    return WorkerOutcome(
                        task_id=packet.task_id,
                        status="failed",
                        summary=violation_summary,
                        details={
                            "stage": active_stage,
                            "provider_id": spec.provider_id,
                            "vendor": spec.vendor,
                            "harness": spec.harness,
                            "model": spec.model,
                            "attempts": list(attempt_chain),
                            "changed_paths": changed_paths,
                            "lease_violation": True,
                            "leased_patterns": list(packet.patterns),
                            "offending_paths": offending_paths,
                        },
                    )

                final_status: Literal["completed", "failed"] = (
                    "completed" if transport_ok else "failed"
                )
                summary = (
                    f"{spec.provider_id} ({spec.vendor}/{spec.harness}): "
                    f"{_extract_response_summary(result)}"
                    if transport_ok
                    else f"{spec.provider_id} failed (exit {result.exit_code}): {err_summary}"
                )
                _record_dispatch_event(
                    conn,
                    run_id=packet.run_id,
                    kind="task_dispatched",
                    payload={
                        "task_id": packet.task_id,
                        "stage": active_stage,
                        "provider_id": spec.provider_id,
                        "vendor": spec.vendor,
                        "harness": spec.harness,
                        "model": spec.model,
                        "status": final_status,
                        "exit_code": result.exit_code,
                        "attempts": attempt_chain,
                        "changed_paths": changed_paths,
                        "lease_violation": False,
                        "offending_paths": [],
                    },
                    now=now_after,
                )
                return WorkerOutcome(
                    task_id=packet.task_id,
                    status=final_status,
                    summary=summary,
                    details={
                        "stage": active_stage,
                        "provider_id": spec.provider_id,
                        "vendor": spec.vendor,
                        "harness": spec.harness,
                        "model": spec.model,
                        "exit_code": result.exit_code,
                        "attempts": list(attempt_chain),
                        "changed_paths": changed_paths,
                        "lease_violation": False,
                        "offending_paths": [],
                    },
                )
        finally:
            conn.close()


def run_spec_advisory(
    root: Path,
    *,
    run_id: str,
    tasks: Sequence[TaskSpec] = (),
    prompt: str | None = None,
    policy: RoutingPolicy | None = None,
    providers_config: Path | str | None = None,
    ambiguity_level: int = 2,
    task_id: str = "spec-advisory",
    env: Mapping[str, str] | None = None,
    runner: CommandRunner | None = None,
    which: BinaryResolver | None = None,
    now: datetime | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> SpecAdvisoryOutcome:
    """Run a strictly read-only Stage 2 ``spec`` provider pass with 429 fallback."""
    resolved_root = root.expanduser().resolve()
    clean_env = dict(env) if env is not None else None
    resolver = _make_binary_resolver(which, clean_env)
    resolved_policy = (
        policy
        if policy is not None
        else load_routing_policy(resolved_root, config_path=providers_config, which=resolver)
    )
    exec_runner: CommandRunner = runner if runner is not None else run_subprocess_command
    advisory_prompt = (
        prompt
        if prompt is not None
        else build_spec_advisory_prompt(
            run_id=run_id,
            tasks=tasks,
            ambiguity_level=ambiguity_level,
        )
    )

    def resolve_ts() -> datetime | None:
        if now_fn is not None:
            return now_fn()
        return now

    before_snapshot = snapshot_workspace(resolved_root, env=clean_env)
    attempted_ids: set[str] = set()
    attempt_chain: list[str] = []
    last_rate_limit_detail = ""

    conn = db.connect(resolved_root)
    try:
        while True:
            ts_before = resolve_ts()
            candidate_policy = _filter_policy_excluding_ids(resolved_policy, attempted_ids)
            try:
                spec = select_provider(
                    conn,
                    candidate_policy,
                    stage="spec",
                    which=resolver,
                    now=ts_before,
                )
            except VisceralError as exc:
                summary = exc.message
                if last_rate_limit_detail:
                    summary = f"{exc.message} (after rate-limit fallback: {last_rate_limit_detail})"
                _record_dispatch_event(
                    conn,
                    run_id=run_id,
                    kind="spec_dispatched",
                    payload={
                        "task_id": task_id,
                        "stage": "spec",
                        "provider_id": None,
                        "vendor": None,
                        "harness": None,
                        "model": None,
                        "status": "failed",
                        "error_code": exc.code,
                        "attempts": attempt_chain,
                        "lease_violation": False,
                        "offending_paths": [],
                    },
                    now=ts_before,
                )
                return SpecAdvisoryOutcome(
                    run_id=run_id,
                    task_id=task_id,
                    status="failed",
                    summary=f"[{exc.code}] {summary}",
                    attempts=list(attempt_chain),
                )

            attempted_ids.add(spec.provider_id)
            attempt_chain.append(spec.provider_id)

            result = _invoke_provider_cli(
                spec,
                advisory_prompt,
                stage="spec",
                cwd=resolved_root,
                base_env=clean_env,
                runner=exec_runner,
                read_only=True,
            )

            ts_after = resolve_ts()
            rate_limited, rl_detail = detect_rate_limit(
                result.exit_code,
                result.stdout,
                result.stderr,
                result.last_message,
            )
            if rate_limited:
                last_rate_limit_detail = f"{spec.provider_id}: {rl_detail}"
                record_provider_attempt(
                    conn,
                    provider_id=spec.provider_id,
                    vendor=spec.vendor,
                    succeeded=False,
                    rate_limited=True,
                    exit_code=result.exit_code,
                    error_summary=rl_detail,
                    cooldown_seconds=spec.cooldown_seconds_on_limit,
                    now=ts_after,
                )
                _record_dispatch_event(
                    conn,
                    run_id=run_id,
                    kind="provider_fallback",
                    payload={
                        "task_id": task_id,
                        "stage": "spec",
                        "from_provider_id": spec.provider_id,
                        "from_vendor": spec.vendor,
                        "reason": "rate_limited",
                        "exit_code": result.exit_code,
                        "detail": rl_detail,
                    },
                    now=ts_after,
                )
                continue

            structured_err, structured_msg = _has_structured_cli_error(result)
            transport_ok = result.exit_code == 0 and not result.timed_out and not structured_err
            err_summary = ""
            if not transport_ok:
                err_summary = (
                    structured_msg
                    or _compact_text(result.stderr or result.stdout)
                    or f"exit_code={result.exit_code}"
                )

            record_provider_attempt(
                conn,
                provider_id=spec.provider_id,
                vendor=spec.vendor,
                succeeded=transport_ok,
                rate_limited=False,
                exit_code=result.exit_code,
                error_summary=err_summary,
                cooldown_seconds=spec.cooldown_seconds_on_limit,
                now=ts_after,
            )

            after_snapshot = snapshot_workspace(resolved_root, env=clean_env)
            changed_paths = detect_changed_paths(before_snapshot, after_snapshot)
            offending_paths = find_lease_violations(changed_paths, ())

            if offending_paths:
                violation_summary = (
                    f"lease_violation: read-only spec advisory {task_id!r} modified path(s): "
                    f"{', '.join(offending_paths)}"
                )
                _record_dispatch_event(
                    conn,
                    run_id=run_id,
                    kind="lease_violation",
                    payload={
                        "task_id": task_id,
                        "provider_id": spec.provider_id,
                        "vendor": spec.vendor,
                        "leased_patterns": [],
                        "offending_paths": offending_paths,
                    },
                    now=ts_after,
                )
                _record_dispatch_event(
                    conn,
                    run_id=run_id,
                    kind="spec_dispatched",
                    payload={
                        "task_id": task_id,
                        "stage": "spec",
                        "provider_id": spec.provider_id,
                        "vendor": spec.vendor,
                        "harness": spec.harness,
                        "model": spec.model,
                        "status": "failed",
                        "exit_code": result.exit_code,
                        "attempts": attempt_chain,
                        "summary": violation_summary,
                        "lease_violation": True,
                        "offending_paths": offending_paths,
                    },
                    now=ts_after,
                )
                failed_assignment = TaskProviderAssignment(
                    task_id=task_id,
                    stage="spec",
                    provider_id=spec.provider_id,
                    vendor=spec.vendor,
                    harness=spec.harness,
                    model=spec.model,
                    status="failed",
                    attempts=list(attempt_chain),
                )
                return SpecAdvisoryOutcome(
                    run_id=run_id,
                    task_id=task_id,
                    status="failed",
                    provider_id=spec.provider_id,
                    vendor=spec.vendor,
                    harness=spec.harness,
                    model=spec.model,
                    exit_code=result.exit_code,
                    summary=violation_summary,
                    attempts=list(attempt_chain),
                    lease_violation=True,
                    offending_paths=offending_paths,
                    assignment=failed_assignment,
                )

            final_status: Literal["completed", "failed"] = "completed" if transport_ok else "failed"
            summary = (
                _extract_response_summary(result)
                if transport_ok
                else f"{spec.provider_id} failed (exit {result.exit_code}): {err_summary}"
            )
            _record_dispatch_event(
                conn,
                run_id=run_id,
                kind="spec_dispatched",
                payload={
                    "task_id": task_id,
                    "stage": "spec",
                    "provider_id": spec.provider_id,
                    "vendor": spec.vendor,
                    "harness": spec.harness,
                    "model": spec.model,
                    "status": final_status,
                    "exit_code": result.exit_code,
                    "attempts": attempt_chain,
                    "summary": summary,
                    "lease_violation": False,
                    "offending_paths": [],
                },
                now=ts_after,
            )
            assignment = TaskProviderAssignment(
                task_id=task_id,
                stage="spec",
                provider_id=spec.provider_id,
                vendor=spec.vendor,
                harness=spec.harness,
                model=spec.model,
                status=final_status,
                attempts=list(attempt_chain),
            )
            return SpecAdvisoryOutcome(
                run_id=run_id,
                task_id=task_id,
                status=final_status,
                provider_id=spec.provider_id,
                vendor=spec.vendor,
                harness=spec.harness,
                model=spec.model,
                exit_code=result.exit_code,
                summary=summary,
                attempts=list(attempt_chain),
                assignment=assignment,
            )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# CrossLabVerifier & DeterministicCheckVerifier (VerifierFn)
# ---------------------------------------------------------------------------


def _resolve_task_worker_vendor(
    conn: sqlite3.Connection,
    policy: RoutingPolicy,
    *,
    run_id: str,
    task_id: str,
    override_vendors: Mapping[str, str] | None = None,
) -> tuple[str | None, str | None]:
    """Look up ``(worker_vendor, worker_provider_id)`` from overrides, events, or tasks."""
    if override_vendors is not None and task_id in override_vendors:
        return override_vendors[task_id], None

    rows = conn.execute(
        "SELECT payload_json FROM events WHERE run_id = ? AND kind = 'task_dispatched' "
        "ORDER BY event_id DESC",
        (run_id,),
    ).fetchall()
    for row in rows:
        with contextlib.suppress(json.JSONDecodeError):
            payload = json.loads(cast(str, row["payload_json"]))
            if isinstance(payload, dict) and payload.get("task_id") == task_id:
                vendor = payload.get("vendor") or payload.get("worker_vendor")
                provider_id = payload.get("provider_id")
                if isinstance(vendor, str) and vendor.strip():
                    return (
                        vendor.strip(),
                        provider_id if isinstance(provider_id, str) else None,
                    )

    task_row = conn.execute(
        "SELECT assignee, meta_json FROM tasks WHERE run_id = ? AND task_id = ?",
        (run_id, task_id),
    ).fetchone()
    if task_row is not None:
        raw_meta = cast(str | None, task_row["meta_json"])
        if raw_meta:
            with contextlib.suppress(json.JSONDecodeError):
                meta = json.loads(raw_meta)
                if isinstance(meta, dict):
                    meta_vendor = meta.get("worker_vendor") or meta.get("vendor")
                    if isinstance(meta_vendor, str) and meta_vendor.strip():
                        return meta_vendor.strip(), None
        assignee = cast(str | None, task_row["assignee"])
        if assignee:
            matched = policy.get_provider(assignee)
            if matched is not None:
                return matched.vendor, matched.provider_id
    return None, None


def _collect_readonly_git_context(
    root: Path,
    *,
    env: Mapping[str, str] | None = None,
) -> tuple[str, str]:
    """Gather bounded read-only ``git status`` and ``git diff`` context for verification."""
    status_proc = _run_git_readonly(root, ["status", "--short"], env=env)
    status_text = (
        status_proc.stdout.strip()
        if status_proc is not None and status_proc.returncode == 0
        else ""
    )
    diff_proc = _run_git_readonly(root, ["diff", "--no-ext-diff"], env=env)
    diff_text = (
        diff_proc.stdout[:_MAX_DIFF_CHARS]
        if diff_proc is not None and diff_proc.returncode == 0
        else ""
    )
    return status_text, diff_text


def _parse_verifier_verdict(result: SubprocessResult) -> tuple[bool, str]:
    """Determine ``(passed, reason)`` from a headless verifier CLI invocation."""
    if result.timed_out or result.exit_code != 0:
        return False, _compact_text(
            result.stderr or result.stdout or f"exit_code={result.exit_code}"
        )
    structured_err, err_msg = _has_structured_cli_error(result)
    if structured_err:
        return False, err_msg

    streams = [s for s in (result.last_message, result.stdout) if s.strip()]
    for stream in streams:
        for obj in _iter_json_objects(stream):
            if "result" in obj and isinstance(obj["result"], str):
                inner_objs = _iter_json_objects(obj["result"])
                for inner in inner_objs:
                    verdict, reason = _inspect_verdict_dict(inner)
                    if verdict is not None:
                        return verdict, reason
                if _VERDICT_FAIL_RE.search(obj["result"]) is not None:
                    return False, _compact_text(obj["result"])
            verdict, reason = _inspect_verdict_dict(obj)
            if verdict is not None:
                return verdict, reason
        if _VERDICT_FAIL_RE.search(stream) is not None:
            return False, _compact_text(stream)

    return True, _extract_response_summary(result)


def _inspect_verdict_dict(obj: dict[str, Any]) -> tuple[bool | None, str]:
    """Check a JSON object for explicit verification pass/fail keys."""
    reason = str(obj.get("reason") or obj.get("summary") or obj.get("detail") or "")
    for bool_key in ("passed", "ok", "verified"):
        val = obj.get(bool_key)
        if isinstance(val, bool):
            return val, _compact_text(reason or f"{bool_key}={val}")
    for str_key in ("verdict", "status"):
        raw = obj.get(str_key)
        if isinstance(raw, str):
            norm = raw.strip().lower()
            if norm in ("pass", "passed", "verified", "ok", "success"):
                return True, _compact_text(reason or f"{str_key}={norm}")
            if norm in ("fail", "failed", "error", "rejected"):
                return False, _compact_text(reason or f"{str_key}={norm}")
    return None, ""


class DeterministicCheckVerifier:
    """VerifierFn running only a deterministic ``shlex.split`` check command."""

    def __init__(
        self,
        root: Path,
        *,
        check_cmd: str | Sequence[str],
        check_timeout_seconds: float = 300.0,
        env: Mapping[str, str] | None = None,
        runner: CommandRunner | None = None,
    ) -> None:
        self.root = root.expanduser().resolve()
        self.check_cmd = check_cmd
        self.check_timeout_seconds = check_timeout_seconds
        self._env = dict(env) if env is not None else None
        self._runner = runner

    def __call__(self, packet: HandoffPacket) -> VerificationOutcome:
        check_res = run_check_command(
            self.check_cmd,
            cwd=self.root,
            env=self._env,
            timeout_seconds=self.check_timeout_seconds,
            runner=self._runner,
        )
        return VerificationOutcome(
            task_id=packet.task_id,
            status="passed" if check_res.passed else "failed",
            evidence={
                "verifier": "deterministic_check",
                "check_cmd": list(check_res.argv),
                "check_passed": check_res.passed,
                "check_exit_code": check_res.exit_code,
                "check_output": _compact_text(check_res.stderr or check_res.stdout),
            },
        )


class CrossLabVerifier:
    """Cross-vendor :data:`VerifierFn` excluding the worker's model lab."""

    def __init__(
        self,
        root: Path,
        *,
        policy: RoutingPolicy | None = None,
        providers_config: Path | str | None = None,
        check_cmd: str | Sequence[str] | None = None,
        check_timeout_seconds: float = 300.0,
        worker_vendors: Mapping[str, str] | None = None,
        strict_cross_lab: bool = False,
        env: Mapping[str, str] | None = None,
        runner: CommandRunner | None = None,
        which: BinaryResolver | None = None,
        now_fn: Callable[[], datetime] | None = None,
    ) -> None:
        self.root = root.expanduser().resolve()
        self._env = dict(env) if env is not None else None
        self._which = _make_binary_resolver(which, self._env)
        self.policy = (
            policy
            if policy is not None
            else load_routing_policy(self.root, config_path=providers_config, which=self._which)
        )
        self.check_cmd = check_cmd
        self.check_timeout_seconds = check_timeout_seconds
        self._worker_vendors = dict(worker_vendors) if worker_vendors is not None else None
        self.strict_cross_lab = strict_cross_lab
        self._runner: CommandRunner = runner if runner is not None else run_subprocess_command
        self._now_fn = now_fn

    def _now(self) -> datetime | None:
        return self._now_fn() if self._now_fn is not None else None

    def __call__(self, packet: HandoffPacket) -> VerificationOutcome:
        """Verify ``packet`` using optional ``check_cmd`` + a cross-lab CLI provider."""
        check_outcome: CheckCommandOutcome | None = None
        if self.check_cmd is not None:
            check_outcome = run_check_command(
                self.check_cmd,
                cwd=self.root,
                env=self._env,
                timeout_seconds=self.check_timeout_seconds,
            )

        status_summary, diff_summary = _collect_readonly_git_context(self.root, env=self._env)
        prompt = build_verifier_prompt(
            packet,
            git_status_summary=status_summary,
            git_diff_summary=diff_summary,
        )

        conn = db.connect(self.root)
        try:
            worker_vendor, worker_provider_id = _resolve_task_worker_vendor(
                conn,
                self.policy,
                run_id=packet.run_id,
                task_id=packet.task_id,
                override_vendors=self._worker_vendors,
            )
            excluded: frozenset[str] = (
                frozenset({worker_vendor}) if worker_vendor is not None else frozenset()
            )
            attempted_ids: set[str] = set()
            attempt_chain: list[str] = []
            used_same_vendor_fallback = False

            while True:
                now = self._now()
                candidate_policy = _filter_policy_excluding_ids(self.policy, attempted_ids)
                active_exclusions = frozenset() if used_same_vendor_fallback else excluded
                try:
                    spec = select_provider(
                        conn,
                        candidate_policy,
                        stage="verify",
                        exclude_vendors=active_exclusions,
                        which=self._which,
                        now=now,
                    )
                except VisceralError as exc:
                    if excluded and not used_same_vendor_fallback and not self.strict_cross_lab:
                        used_same_vendor_fallback = True
                        continue

                    evidence: dict[str, object] = {
                        "error_code": exc.code,
                        "error": exc.message,
                        "worker_vendor": worker_vendor,
                        "worker_provider_id": worker_provider_id,
                        "attempts": list(attempt_chain),
                    }
                    if check_outcome is not None:
                        evidence["check_cmd"] = list(check_outcome.argv)
                        evidence["check_passed"] = check_outcome.passed
                        evidence["check_exit_code"] = check_outcome.exit_code
                    _record_dispatch_event(
                        conn,
                        run_id=packet.run_id,
                        kind="task_verify_dispatched",
                        payload={
                            "task_id": packet.task_id,
                            "stage": "verify",
                            "provider_id": None,
                            "vendor": None,
                            "harness": None,
                            "model": None,
                            "worker_vendor": worker_vendor,
                            "cross_lab": None,
                            "status": "failed",
                            "attempts": attempt_chain,
                        },
                        now=now,
                    )
                    return VerificationOutcome(
                        task_id=packet.task_id,
                        status="failed",
                        evidence=evidence,
                    )

                attempted_ids.add(spec.provider_id)
                attempt_chain.append(spec.provider_id)

                result = _invoke_provider_cli(
                    spec,
                    prompt,
                    stage="verify",
                    cwd=self.root,
                    base_env=self._env,
                    runner=self._runner,
                )
                now_after = self._now()
                rate_limited, rl_detail = detect_rate_limit(
                    result.exit_code,
                    result.stdout,
                    result.stderr,
                    result.last_message,
                )
                if rate_limited:
                    record_provider_attempt(
                        conn,
                        provider_id=spec.provider_id,
                        vendor=spec.vendor,
                        succeeded=False,
                        rate_limited=True,
                        exit_code=result.exit_code,
                        error_summary=rl_detail,
                        cooldown_seconds=spec.cooldown_seconds_on_limit,
                        now=now_after,
                    )
                    _record_dispatch_event(
                        conn,
                        run_id=packet.run_id,
                        kind="provider_fallback",
                        payload={
                            "task_id": packet.task_id,
                            "stage": "verify",
                            "from_provider_id": spec.provider_id,
                            "from_vendor": spec.vendor,
                            "reason": "rate_limited",
                            "exit_code": result.exit_code,
                            "detail": rl_detail,
                        },
                        now=now_after,
                    )
                    continue

                structured_err, _ = _has_structured_cli_error(result)
                transport_ok = result.exit_code == 0 and not result.timed_out and not structured_err
                audit_passed, audit_reason = _parse_verifier_verdict(result)
                record_provider_attempt(
                    conn,
                    provider_id=spec.provider_id,
                    vendor=spec.vendor,
                    succeeded=transport_ok,
                    rate_limited=False,
                    exit_code=result.exit_code,
                    error_summary="" if transport_ok else audit_reason,
                    cooldown_seconds=spec.cooldown_seconds_on_limit,
                    now=now_after,
                )

                check_ok = check_outcome.passed if check_outcome is not None else True
                overall_passed = check_ok and audit_passed
                verdict_status: Literal["passed", "failed"] = (
                    "passed" if overall_passed else "failed"
                )
                is_cross_lab = worker_vendor is None or spec.vendor != worker_vendor

                evidence = {
                    "provider_id": spec.provider_id,
                    "vendor": spec.vendor,
                    "harness": spec.harness,
                    "model": spec.model,
                    "worker_vendor": worker_vendor,
                    "worker_provider_id": worker_provider_id,
                    "cross_lab": is_cross_lab,
                    "same_vendor_fallback": used_same_vendor_fallback,
                    "audit_passed": audit_passed,
                    "audit_summary": audit_reason,
                    "attempts": list(attempt_chain),
                }
                if check_outcome is not None:
                    evidence["check_cmd"] = list(check_outcome.argv)
                    evidence["check_passed"] = check_outcome.passed
                    evidence["check_exit_code"] = check_outcome.exit_code
                    evidence["check_output"] = _compact_text(
                        check_outcome.stderr or check_outcome.stdout
                    )

                _record_dispatch_event(
                    conn,
                    run_id=packet.run_id,
                    kind="task_verify_dispatched",
                    payload={
                        "task_id": packet.task_id,
                        "stage": "verify",
                        "provider_id": spec.provider_id,
                        "vendor": spec.vendor,
                        "harness": spec.harness,
                        "model": spec.model,
                        "worker_vendor": worker_vendor,
                        "cross_lab": is_cross_lab,
                        "status": verdict_status,
                        "attempts": attempt_chain,
                    },
                    now=now_after,
                )
                return VerificationOutcome(
                    task_id=packet.task_id,
                    status=verdict_status,
                    evidence=evidence,
                )
        finally:
            conn.close()


# ---------------------------------------------------------------------------
# Full waterfall dispatch (recon -> plan -> run -> verify -> learn)
# ---------------------------------------------------------------------------


def _collect_dispatch_telemetry(
    conn: sqlite3.Connection,
    *,
    run_id: str,
) -> tuple[list[TaskProviderAssignment], list[LeaseViolationRecord]]:
    """Reconstruct ordered provider assignments and lease violations from ``events``."""
    assignments: list[TaskProviderAssignment] = []
    violations: list[LeaseViolationRecord] = []

    rows = conn.execute(
        "SELECT kind, payload_json FROM events WHERE run_id = ? ORDER BY event_id ASC",
        (run_id,),
    ).fetchall()
    for row in rows:
        kind = cast(str, row["kind"])
        if kind not in (
            "spec_dispatched",
            "task_dispatched",
            "task_verify_dispatched",
            "lease_violation",
        ):
            continue
        with contextlib.suppress(json.JSONDecodeError):
            payload = json.loads(cast(str, row["payload_json"]))
            if not isinstance(payload, dict):
                continue
            if kind == "lease_violation":
                task_id = payload.get("task_id")
                if isinstance(task_id, str):
                    raw_patterns = payload.get("leased_patterns")
                    raw_offending = payload.get("offending_paths")
                    violations.append(
                        LeaseViolationRecord(
                            task_id=task_id,
                            provider_id=(
                                payload["provider_id"]
                                if isinstance(payload.get("provider_id"), str)
                                else None
                            ),
                            leased_patterns=(
                                [str(p) for p in raw_patterns]
                                if isinstance(raw_patterns, list)
                                else []
                            ),
                            offending_paths=(
                                [str(p) for p in raw_offending]
                                if isinstance(raw_offending, list)
                                else []
                            ),
                        )
                    )
            else:
                task_id = payload.get("task_id")
                provider_id = payload.get("provider_id")
                vendor = payload.get("vendor")
                harness = payload.get("harness")
                raw_stage = payload.get("stage")
                if isinstance(raw_stage, str) and raw_stage in PROVIDER_STAGES:
                    stage_val: ProviderStage = raw_stage
                elif kind == "task_verify_dispatched":
                    stage_val = "verify"
                elif kind == "spec_dispatched":
                    stage_val = "spec"
                else:
                    stage_val = "implement"
                if (
                    isinstance(task_id, str)
                    and isinstance(provider_id, str)
                    and isinstance(vendor, str)
                    and isinstance(harness, str)
                ):
                    raw_attempts = payload.get("attempts")
                    cross_lab_val = payload.get("cross_lab")
                    assignments.append(
                        TaskProviderAssignment(
                            task_id=task_id,
                            stage=stage_val,
                            provider_id=provider_id,
                            vendor=vendor,
                            harness=cast(ProviderHarness, harness),
                            model=(
                                payload["model"] if isinstance(payload.get("model"), str) else None
                            ),
                            status=str(payload.get("status", "")),
                            cross_lab=(cross_lab_val if isinstance(cross_lab_val, bool) else None),
                            attempts=(
                                [str(a) for a in raw_attempts]
                                if isinstance(raw_attempts, list)
                                else []
                            ),
                        )
                    )
    return assignments, violations


def dispatch_waterfall(
    root: Path,
    *,
    run_id: str,
    tasks: list[TaskSpec],
    backend: DispatchBackend = "noop",
    providers_config: Path | str | None = None,
    policy: RoutingPolicy | None = None,
    check_cmd: str | Sequence[str] | None = None,
    recon_patterns: list[str] | None = None,
    estimated_files: int = 5,
    cross_module: int = 1,
    ambiguity_level: int = 1,
    risk_level: int = 1,
    holder_prefix: str = "worker",
    verifier_id: str = "visceral-verifier",
    export_learnings: bool = False,
    run_spec_stage: bool = False,
    task_stage_resolver: TaskStageResolver | None = None,
    meta_extra: dict[str, object] | None = None,
    env: Mapping[str, str] | None = None,
    runner: CommandRunner | None = None,
    which: BinaryResolver | None = None,
    now: datetime | None = None,
) -> DispatchReceipt:
    """Execute the full Visceral waterfall (recon -> plan -> [spec] -> run -> verify -> learn)."""
    if backend not in BACKEND_MODES:
        raise VisceralError.config_invalid(
            f"unknown backend {backend!r}; expected one of {', '.join(BACKEND_MODES)}"
        )
    resolved_root = root.expanduser().resolve()
    resolver = _make_binary_resolver(which, env)

    resolved_policy: RoutingPolicy | None = policy
    if resolved_policy is None and (backend == "subprocess" or providers_config is not None):
        resolved_policy = load_routing_policy(
            resolved_root,
            config_path=providers_config,
            which=resolver,
        )

    recon_summary = recon(
        resolved_root,
        run_id=run_id,
        patterns=recon_patterns,
        now=now,
    )
    plan_result = plan(
        resolved_root,
        run_id=run_id,
        tasks=tasks,
        estimated_files=estimated_files,
        cross_module=cross_module,
        ambiguity_level=ambiguity_level,
        risk_level=risk_level,
        now=now,
        meta_extra=meta_extra,
    )

    now_fn = (lambda: now) if now is not None else None
    if backend == "subprocess":
        assert resolved_policy is not None
        if run_spec_stage and ambiguity_level >= 2:
            run_spec_advisory(
                resolved_root,
                run_id=run_id,
                tasks=tasks,
                policy=resolved_policy,
                ambiguity_level=ambiguity_level,
                env=env,
                runner=runner,
                which=resolver,
                now=now,
            )
        worker_fn = SubprocessWorker(
            resolved_root,
            policy=resolved_policy,
            task_stage_resolver=task_stage_resolver,
            env=env,
            runner=runner,
            which=resolver,
            now_fn=now_fn,
        )
        verifier_fn = CrossLabVerifier(
            resolved_root,
            policy=resolved_policy,
            check_cmd=check_cmd,
            env=env,
            runner=runner,
            which=resolver,
            now_fn=now_fn,
        )
        run_summary = run(
            resolved_root,
            run_id=run_id,
            worker=worker_fn,
            holder_prefix=holder_prefix,
            now=now,
        )
        verify_summary = verify(
            resolved_root,
            run_id=run_id,
            verifier=verifier_fn,
            verifier_id=verifier_id,
            now=now,
        )
    else:
        run_summary = run(
            resolved_root,
            run_id=run_id,
            worker=noop_worker,
            holder_prefix=holder_prefix,
            now=now,
        )
        if check_cmd is not None:
            det_verifier = DeterministicCheckVerifier(
                resolved_root,
                check_cmd=check_cmd,
                env=env,
                runner=runner,
            )
            verify_summary = verify(
                resolved_root,
                run_id=run_id,
                verifier=det_verifier,
                verifier_id=verifier_id,
                now=now,
            )
        else:
            verify_summary = verify(
                resolved_root,
                run_id=run_id,
                verifier=noop_verifier,
                verifier_id=verifier_id,
                now=now,
            )

    learn_summary = learn(
        resolved_root,
        run_id=run_id,
        export=export_learnings,
        now=now,
    )

    combined_failed: list[str] = list(run_summary.failed)
    for failed_id in verify_summary.failed:
        if failed_id not in combined_failed:
            combined_failed.append(failed_id)

    effective_policy = (
        resolved_policy
        if resolved_policy is not None
        else load_routing_policy(resolved_root, which=resolver)
    )
    conn = db.connect(resolved_root)
    try:
        assignments, violations = _collect_dispatch_telemetry(conn, run_id=run_id)
        quota_report = inspect_providers(
            conn,
            effective_policy,
            now=now,
            which=resolver,
        )
    finally:
        conn.close()

    return DispatchReceipt(
        run_id=run_id,
        backend=backend,
        mode=plan_result.mode,
        score=plan_result.score,
        files_scanned=recon_summary.files_scanned,
        waves=run_summary.waves,
        executed=list(run_summary.executed),
        verified=list(verify_summary.verified),
        failed=combined_failed,
        skipped=list(run_summary.skipped),
        learnings_recorded=learn_summary.recorded,
        learnings_export_path=learn_summary.export_path,
        provider_assignments=assignments,
        cooldowns=dict(quota_report.active_cooldowns),
        lease_violations=violations,
    )


def format_dispatch_receipt(receipt: DispatchReceipt) -> str:
    """Render a compact human-readable summary of a :class:`DispatchReceipt`."""
    lines = [
        f"dispatch {receipt.run_id} [{receipt.backend}]: mode={receipt.mode} "
        f"score={receipt.score}/12 waves={receipt.waves}",
        f"  executed={receipt.executed} verified={receipt.verified} "
        f"failed={receipt.failed} skipped={receipt.skipped}",
    ]
    if receipt.provider_assignments:
        items = [
            f"{a.task_id}:{a.stage}->{a.provider_id}({a.vendor})"
            for a in receipt.provider_assignments
        ]
        lines.append(f"  providers: {', '.join(items)}")
    if receipt.cooldowns:
        cd = ", ".join(f"{pid}={until}" for pid, until in sorted(receipt.cooldowns.items()))
        lines.append(f"  cooldowns: {cd}")
    if receipt.lease_violations:
        lv = "; ".join(
            f"{v.task_id}: {', '.join(v.offending_paths)}" for v in receipt.lease_violations
        )
        lines.append(f"  lease_violations: {lv}")
    return "\n".join(lines)
