"""The ``visceral-mcp`` stdio MCP server (WO-V1b).

Exposes EXACTLY the 8 tools declared in packages/visceral/vitool.toml
(``visceral_doctor``, ``visceral_run``, ``visceral_recon``,
``visceral_plan``, ``visceral_claim``, ``visceral_checkpoint``,
``visceral_verify``, ``visceral_learn``) on
``MCPServer(name="visceral", version=__version__)``, mirroring yt-md's
mcp_server.py pattern: tools registered with ``ToolAnnotations``, pydantic-
annotated inputs, domain failures raised as ``ToolError`` with the error
code CONTAINED in the text, and ALL logging to ``sys.stderr`` (nothing but
JSON-RPC frames on stdout).

Seams: ``visceral_run``/``visceral_verify`` default to ``backend="noop"``
(the deterministic offline WorkerFn/VerifierFn seams) and optionally accept
``backend="subprocess"`` + ``providers_config`` (plus ``check_cmd`` on
``visceral_verify``) to dispatch headless CLI workers and cross-lab
verifiers. ``visceral_doctor`` returns its report even when checks fail
(a report tool, like yt-md's ``yt_doctor``); the CLI is where unhealthy
maps to a non-zero exit.

Every input and output schema stays <= :data:`MAX_SCHEMA_BYTES` (16 KiB,
owner-mandated budget; asserted by tests/test_visceral_mcp_schemas.py and
the stdio contract test).
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Annotated, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from visceral import __version__
from visceral.dispatch import (
    CrossLabVerifier,
    DeterministicCheckVerifier,
    DispatchBackend,
    SubprocessWorker,
)
from visceral.doctor import DoctorReport, run_doctor
from visceral.errors import VisceralError
from visceral.orchestrator import (
    ClaimResult,
    ExecuteSummary,
    LearnSummary,
    ReconSummary,
    TaskState,
    VerifierFn,
    VerifySummary,
    WorkerFn,
    checkpoint,
    claim,
    learn,
    noop_verifier,
    noop_worker,
    plan,
    recon,
    resolve_critiques,
    run,
    verify,
)
from visceral.paths import VisceralPathError, resolve_coordination_root
from visceral.planner import PlanResult, TaskSpec
from visceral.providers import load_routing_policy

#: Owner-mandated serialized schema-size budget per tool (input and output).
MAX_SCHEMA_BYTES = 16384

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    stream=sys.stderr,
)
log = logging.getLogger("visceral")

server = MCPServer(name="visceral", version=__version__)

CheckpointStatus = Literal["pending", "claimed", "completed", "failed", "skipped", "verified"]


def _tool_error(exc: VisceralError | VisceralPathError) -> ToolError:
    """ToolError text CONTAINS the code (the SDK prefixes its own text)."""
    if isinstance(exc, VisceralError):
        return ToolError(f"[{exc.code}] {exc.message} Remediation: {exc.remediation}")
    return ToolError(f"[{exc.code}] {exc.message}")


def _resolve_root(root: str | None) -> Path:
    """Explicit root path, else the coordination root resolved from the cwd.

    The process environment is passed explicitly so the ``VISCERAL_ROOT``
    override is honored (harnesses launch visceral-mcp with it set;
    resolve_coordination_root treats ``env=None`` as "do not consult env").
    """
    if root is not None:
        return Path(root).expanduser().resolve()
    return resolve_coordination_root(Path.cwd(), dict(os.environ))


@server.tool(
    name="visceral_doctor",
    description=(
        "Run the offline environment checks (python >= 3.12, sqlite3 WAL, "
        "writable .visceral state dir, schema version, mcp/pydantic "
        "importable, git on PATH, resolvable coordination root) and return "
        "the structured report. The report is returned even when checks "
        "fail; read the per-check ok flags."
    ),
    annotations=ToolAnnotations(
        title="Visceral Doctor",
        read_only_hint=True,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def visceral_doctor(
    root: Annotated[
        str | None,
        Field(description="Coordination root path (default: resolved from the server cwd)."),
    ] = None,
) -> DoctorReport:
    """Report environment readiness; raise ToolError on path failures."""
    try:
        return run_doctor(root=_resolve_root(root))
    except (VisceralError, VisceralPathError) as exc:
        log.info("visceral_doctor failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="visceral_recon",
    description=(
        "Stage 1 recon: scan the workspace root (blocked folders and "
        "symlinks pruned), record recon_findings rows + events for the run, "
        "and return the summary. Creates the run row when missing; re-running "
        "replaces the run's findings."
    ),
    annotations=ToolAnnotations(
        title="Visceral Recon",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def visceral_recon(
    run_id: Annotated[str, Field(min_length=1, description="Run identifier (slug).")],
    root: Annotated[
        str | None,
        Field(description="Coordination root path (default: resolved from the server cwd)."),
    ] = None,
    patterns: Annotated[
        list[str] | None,
        Field(description="Optional repo-relative globs restricting the scan."),
    ] = None,
) -> ReconSummary:
    """Scan the workspace and record findings; raise ToolError on failure."""
    try:
        return recon(_resolve_root(root), run_id=run_id, patterns=patterns)
    except (VisceralError, VisceralPathError) as exc:
        log.info("visceral_recon failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="visceral_plan",
    description=(
        "Stage 2 plan: triage the four complexity inputs, create the wave "
        "plan (tasks with patterns/depends_on/acceptance), and finalize it. "
        "Fails closed with VISCERAL_UNRESOLVED_BLOCKERS while full_swarm "
        "blocker critiques are unresolved. Upgrades a recon-created run. "
        "R4-M2: pass resolve_critique_ids (without tasks/handoff_path) to "
        "resolve blocker critiques and finalize an existing plan; pass "
        "handoff_path to load task specs from a crucible handoff.json."
    ),
    annotations=ToolAnnotations(
        title="Visceral Plan",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def visceral_plan(
    run_id: Annotated[str, Field(min_length=1, description="Run identifier (slug).")],
    tasks: Annotated[
        list[TaskSpec] | None,
        Field(description="Task specs: task_id, title, patterns, depends_on, acceptance."),
    ] = None,
    estimated_files: Annotated[
        int, Field(description="Triage input: estimated file count (>= 0).")
    ] = 5,
    cross_module: Annotated[int, Field(description="Triage input: cross-module level 0-3.")] = 1,
    ambiguity_level: Annotated[int, Field(description="Triage input: ambiguity level 0-3.")] = 1,
    risk_level: Annotated[int, Field(description="Triage input: risk level 0-3.")] = 1,
    root: Annotated[
        str | None,
        Field(description="Coordination root path (default: resolved from the server cwd)."),
    ] = None,
    handoff_path: Annotated[
        str | None,
        Field(description="Path to a crucible handoff.json to load task specs from."),
    ] = None,
    resolve_critique_ids: Annotated[
        list[str] | None,
        Field(
            description=(
                "Critique IDs to resolve before finalizing. When given without "
                "tasks/handoff_path, resolves critiques on the existing plan."
            )
        ),
    ] = None,
    resolution_note: Annotated[
        str,
        Field(description="Audit note recorded with critique resolutions."),
    ] = "",
) -> PlanResult:
    """Triage, plan, and finalize a run; raise ToolError on failure.

    R4-M2 dispatch: when ``resolve_critique_ids`` is given without
    ``tasks`` or ``handoff_path``, resolves those critiques on the
    existing plan via :func:`visceral.orchestrator.resolve_critiques`.
    Otherwise builds the task list (from ``tasks`` and/or
    ``handoff_path``) and calls :func:`visceral.orchestrator.plan`.
    """
    try:
        resolved_root = _resolve_root(root)
        if resolve_critique_ids and not tasks and not handoff_path:
            return resolve_critiques(
                resolved_root,
                run_id=run_id,
                critique_ids=resolve_critique_ids,
                note=resolution_note,
            )
        all_tasks: list[TaskSpec] = list(tasks) if tasks else []
        meta_extra: dict[str, object] | None = None
        if handoff_path is not None:
            from visceral.handoff import load_handoff, load_handoff_provenance

            hp = Path(handoff_path)
            all_tasks.extend(load_handoff(hp, resolved_root))
            provenance = load_handoff_provenance(hp, resolved_root)
            meta_extra = {"handoff": provenance.model_dump(mode="json")}
        if not all_tasks:
            raise VisceralError.plan_invalid(
                "no tasks given: pass tasks, handoff_path, or resolve_critique_ids"
            )
        return plan(
            resolved_root,
            run_id=run_id,
            tasks=all_tasks,
            estimated_files=estimated_files,
            cross_module=cross_module,
            ambiguity_level=ambiguity_level,
            risk_level=risk_level,
            meta_extra=meta_extra,
        )
    except (VisceralError, VisceralPathError) as exc:
        log.info("visceral_plan failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="visceral_run",
    description=(
        "Stage 3 execute: walk the plan's waves claiming each pending task, "
        "run the worker seam, and checkpoint the outcome (leases release at "
        "task end). Defaults to backend='noop' (deterministic offline seam); "
        "pass backend='subprocess' (and optional providers_config) to route "
        "tasks to headless CLI providers with 429 fallback and lease checks. "
        "Requires a finalized (ready) run."
    ),
    annotations=ToolAnnotations(
        title="Visceral Run",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def visceral_run(
    run_id: Annotated[str, Field(min_length=1, description="Run identifier (slug).")],
    root: Annotated[
        str | None,
        Field(description="Coordination root path (default: resolved from the server cwd)."),
    ] = None,
    holder_prefix: Annotated[
        str, Field(description="Prefix for the worker holder ids (default 'worker').")
    ] = "worker",
    backend: Annotated[
        DispatchBackend,
        Field(description="Execution backend: 'noop' (default) or 'subprocess'."),
    ] = "noop",
    providers_config: Annotated[
        str | None,
        Field(description="Optional path to a providers.toml routing policy."),
    ] = None,
) -> ExecuteSummary:
    """Execute the run's waves with the selected worker backend."""
    try:
        resolved_root = _resolve_root(root)
        worker_fn: WorkerFn = noop_worker
        if backend == "subprocess":
            policy = load_routing_policy(resolved_root, config_path=providers_config)
            worker_fn = SubprocessWorker(resolved_root, policy=policy)
        elif providers_config is not None:
            load_routing_policy(resolved_root, config_path=providers_config)
        return run(
            resolved_root,
            run_id=run_id,
            worker=worker_fn,
            holder_prefix=holder_prefix,
        )
    except (VisceralError, VisceralPathError) as exc:
        log.info("visceral_run failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="visceral_claim",
    description=(
        "Stage 3 claim: acquire one file-pattern lease per task pattern for "
        "the holder and mark the task claimed. Overlapping active leases "
        "fail cleanly with VISCERAL_LEASE_CONFLICT (exit code 4 domain "
        "error); concurrent claims serialize with exactly one winner."
    ),
    annotations=ToolAnnotations(
        title="Visceral Claim",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def visceral_claim(
    run_id: Annotated[str, Field(min_length=1, description="Run identifier (slug).")],
    task_id: Annotated[str, Field(min_length=1, description="Task identifier within the run.")],
    holder: Annotated[str, Field(min_length=1, description="Worker id acquiring the lease.")],
    ttl_seconds: Annotated[
        float, Field(description="Lease time-to-live in seconds (default 300).")
    ] = 300.0,
    root: Annotated[
        str | None,
        Field(description="Coordination root path (default: resolved from the server cwd)."),
    ] = None,
) -> ClaimResult:
    """Lease the task's patterns and mark it claimed; ToolError on conflict."""
    try:
        return claim(
            _resolve_root(root),
            run_id=run_id,
            task_id=task_id,
            holder=holder,
            ttl_seconds=ttl_seconds,
        )
    except (VisceralError, VisceralPathError) as exc:
        log.info("visceral_claim failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="visceral_checkpoint",
    description=(
        "Stage 3 checkpoint: apply a validated task status transition "
        "(pending->skipped, claimed->completed/failed, completed->verified) "
        "and record the event. Terminal statuses release the task's leases. "
        "Only claim may set 'claimed'."
    ),
    annotations=ToolAnnotations(
        title="Visceral Checkpoint",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=False,
        open_world_hint=False,
    ),
)
def visceral_checkpoint(
    run_id: Annotated[str, Field(min_length=1, description="Run identifier (slug).")],
    task_id: Annotated[str, Field(min_length=1, description="Task identifier within the run.")],
    status: Annotated[
        CheckpointStatus, Field(description="New task status (transition-validated).")
    ],
    summary: Annotated[str, Field(description="Free-form checkpoint note.")] = "",
    root: Annotated[
        str | None,
        Field(description="Coordination root path (default: resolved from the server cwd)."),
    ] = None,
) -> TaskState:
    """Record a task status transition; raise ToolError on invalid transitions."""
    try:
        return checkpoint(
            _resolve_root(root),
            run_id=run_id,
            task_id=task_id,
            status=status,
            summary=summary,
        )
    except (VisceralError, VisceralPathError) as exc:
        log.info("visceral_checkpoint failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="visceral_verify",
    description=(
        "Stage 4 verify: run the verifier seam over the run's completed "
        "tasks, record verifications rows + events, and move passed tasks to "
        "'verified'. Defaults to backend='noop'; pass backend='subprocess' "
        "(plus optional providers_config and check_cmd) to verify via a "
        "cross-lab read-only CLI provider."
    ),
    annotations=ToolAnnotations(
        title="Visceral Verify",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def visceral_verify(
    run_id: Annotated[str, Field(min_length=1, description="Run identifier (slug).")],
    verifier_id: Annotated[
        str, Field(description="Verifier id recorded on the verification rows.")
    ] = "visceral-verifier",
    root: Annotated[
        str | None,
        Field(description="Coordination root path (default: resolved from the server cwd)."),
    ] = None,
    backend: Annotated[
        DispatchBackend,
        Field(description="Verification backend: 'noop' (default) or 'subprocess'."),
    ] = "noop",
    providers_config: Annotated[
        str | None,
        Field(description="Optional path to a providers.toml routing policy."),
    ] = None,
    check_cmd: Annotated[
        str | None,
        Field(description="Optional deterministic check command (run with shell=False)."),
    ] = None,
) -> VerifySummary:
    """Verify completed tasks with the selected verifier backend."""
    try:
        resolved_root = _resolve_root(root)
        verifier_fn: VerifierFn = noop_verifier
        if backend == "subprocess":
            policy = load_routing_policy(resolved_root, config_path=providers_config)
            verifier_fn = CrossLabVerifier(
                resolved_root,
                policy=policy,
                check_cmd=check_cmd,
            )
        else:
            if providers_config is not None:
                load_routing_policy(resolved_root, config_path=providers_config)
            if check_cmd is not None:
                verifier_fn = DeterministicCheckVerifier(
                    resolved_root,
                    check_cmd=check_cmd,
                )
        return verify(
            resolved_root,
            run_id=run_id,
            verifier=verifier_fn,
            verifier_id=verifier_id,
        )
    except (VisceralError, VisceralPathError) as exc:
        log.info("visceral_verify failed: %s", exc.code)
        raise _tool_error(exc) from exc


@server.tool(
    name="visceral_learn",
    description=(
        "Stage 4 learn: derive per-pattern learnings from the run's task "
        "outcomes (completed/verified = success, failed = failure), record "
        "them via the learning store, and optionally export "
        ".visceral/learnings.jsonl."
    ),
    annotations=ToolAnnotations(
        title="Visceral Learn",
        read_only_hint=False,
        destructive_hint=False,
        idempotent_hint=True,
        open_world_hint=False,
    ),
)
def visceral_learn(
    run_id: Annotated[str, Field(min_length=1, description="Run identifier (slug).")],
    export: Annotated[bool, Field(description="Also export .visceral/learnings.jsonl.")] = False,
    root: Annotated[
        str | None,
        Field(description="Coordination root path (default: resolved from the server cwd)."),
    ] = None,
) -> LearnSummary:
    """Record outcome-derived learnings; raise ToolError on failure."""
    try:
        return learn(_resolve_root(root), run_id=run_id, export=export)
    except (VisceralError, VisceralPathError) as exc:
        log.info("visceral_learn failed: %s", exc.code)
        raise _tool_error(exc) from exc


def main() -> None:
    """Run the stdio server; never print anything to stdout."""
    server.run()


if __name__ == "__main__":
    main()
