"""The ``visceral`` command-line interface (WO-V1b).

Subcommands: ``doctor``, ``status``, ``init-agents``, ``unlock-stale``,
``recon``, ``plan``, ``run``, ``claim``, ``checkpoint``, ``verify``,
``learn``, ``resolve-critique``, ``quota``, ``dispatch``; plus ``--version``.
Exit codes follow
:mod:`visceral.errors` (0 success, 1 internal, 2 usage-class, 3 domain
blocked state, 4 lease contention, 5 doctor failures); argparse usage
errors exit 2. All diagnostics go to stderr; stdout carries only command
output (``--json`` payloads or the human-readable summary). Domain
failures print ``error [CODE] message`` + ``remediation: ...`` — never a
traceback.

LAZY IMPORTS (mirroring yt-md's cli, correction 16): module level imports
are stdlib-only plus the light visceral modules (``visceral``,
``visceral.errors``, ``visceral.paths`` — all stdlib-only themselves), so
``visceral --version`` / ``--help`` stay fast and work even in a bare
install; every heavy module (orchestrator/planner/learning/bootstrap/
doctor/providers/dispatch, and through them pydantic) is imported INSIDE
the command functions. ``tests/test_visceral_lazy_imports.py`` proves it
in a subprocess with a meta-path import blocker.

argv choices (documented)
-------------------------
- Every subcommand takes ``--root PATH`` (default: the coordination root
  resolved from the cwd via ``VISCERAL_ROOT``/``.git`` discovery — never
  the user home) and ``--json`` where a structured payload exists.
- ``plan`` takes tasks as repeatable ``--task '<json object>'`` and/or
  ``--tasks-file <path>`` (a JSON list of task objects with keys
  task_id/title/patterns/depends_on/acceptance). Triage inputs default to
  ``--estimated-files 5 --cross-module 1 --ambiguity-level 1 --risk-level 1``
  (complexity score 4 -> ``lite_swarm``).
- ``run`` and ``verify`` default to ``--backend noop`` (deterministic offline
  seam) and accept ``--backend subprocess`` + ``--providers-config PATH``
  for headless CLI worker dispatch and cross-lab verification.
- ``quota`` inspects provider eligibility, rolling 5-hour request windows,
  installed binaries, and active cooldowns read-only.
- ``dispatch`` executes the full 4-stage waterfall (``recon`` -> ``plan`` ->
  ``run`` -> ``verify`` -> ``learn``) and emits a structured receipt.
- ``init-agents --target`` defaults to ``auto`` (detect from env/config
  markers; see :mod:`visceral.bootstrap`).
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from visceral import __version__
from visceral.errors import EXIT_CODE_INTERNAL, VisceralError
from visceral.paths import VisceralPathError, resolve_coordination_root

if TYPE_CHECKING:  # pragma: no cover - typing only
    from visceral.planner import TaskSpec

#: ``init-agents --target`` choices (drift-guarded against bootstrap.HARNESSES).
INIT_AGENTS_TARGETS: tuple[str, ...] = (
    "auto",
    "claude-code",
    "codex",
    "cursor",
    "mistral-vibe",
    "antigravity",
    "opencode",
)

#: ``checkpoint --status`` choices (drift-guarded against orchestrator.TASK_STATUSES).
CHECKPOINT_STATUSES: tuple[str, ...] = (
    "pending",
    "claimed",
    "completed",
    "failed",
    "skipped",
    "verified",
)

#: ``--backend`` choices (drift-guarded against dispatch.BACKEND_MODES).
BACKEND_CHOICES: tuple[str, ...] = ("noop", "subprocess")

#: ``quota --stage`` choices (drift-guarded against providers.PROVIDER_STAGES).
QUOTA_STAGES: tuple[str, ...] = ("recon", "spec", "implement", "verify")


def _build_parser() -> argparse.ArgumentParser:
    """Build the argument parser (stdlib-only; no heavy imports)."""
    parser = argparse.ArgumentParser(
        prog="visceral",
        description=(
            "Zero-daemon multi-harness subagent swarm orchestrator with "
            "sqlite3 coordination under .visceral/."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    def add_root_and_json(sub: argparse.ArgumentParser, json_flag: bool = True) -> None:
        sub.add_argument(
            "--root",
            default=None,
            help="coordination root (default: resolved from cwd; never the home)",
        )
        if json_flag:
            sub.add_argument("--json", action="store_true", help="emit the result as JSON")

    doctor = subparsers.add_parser("doctor", help="run offline environment checks")
    add_root_and_json(doctor)

    status = subparsers.add_parser("status", help="read-only run/task/lease summary")
    status.add_argument("--run-id", default=None, help="filter to one run")
    add_root_and_json(status)

    init_agents = subparsers.add_parser(
        "init-agents", help="materialize least-privilege subagent files per harness"
    )
    init_agents.add_argument(
        "--target",
        choices=list(INIT_AGENTS_TARGETS),
        default="auto",
        help="harness target (default: auto-detect from env/config markers)",
    )
    add_root_and_json(init_agents)

    unlock_stale = subparsers.add_parser(
        "unlock-stale", help="reap expired leases and report the count"
    )
    add_root_and_json(unlock_stale)

    recon = subparsers.add_parser("recon", help="stage 1: scan the workspace, record findings")
    recon.add_argument("--run-id", required=True)
    recon.add_argument(
        "--pattern",
        action="append",
        default=None,
        metavar="GLOB",
        help="restrict the scan to matching repo-relative globs (repeatable)",
    )
    add_root_and_json(recon)

    plan = subparsers.add_parser("plan", help="stage 2: triage, create and finalize a plan")
    plan.add_argument("--run-id", required=True)
    plan.add_argument(
        "--task",
        action="append",
        default=None,
        metavar="JSON",
        help="one task spec as a JSON object (repeatable)",
    )
    plan.add_argument("--tasks-file", default=None, help="JSON file with a list of task specs")
    plan.add_argument(
        "--from-handoff",
        default=None,
        metavar="PATH",
        help="crucible handoff.json to load task specs from (composable with --task/--tasks-file)",
    )
    plan.add_argument("--estimated-files", type=int, default=5)
    plan.add_argument("--cross-module", type=int, default=1)
    plan.add_argument("--ambiguity-level", type=int, default=1)
    plan.add_argument("--risk-level", type=int, default=1)
    add_root_and_json(plan)

    run = subparsers.add_parser("run", help="stage 3: execute waves with the worker seam")
    run.add_argument("--run-id", required=True)
    run.add_argument("--holder-prefix", default="worker")
    run.add_argument(
        "--backend",
        choices=list(BACKEND_CHOICES),
        default="noop",
        help="worker execution backend (default: noop)",
    )
    run.add_argument(
        "--providers-config",
        default=None,
        metavar="PATH",
        help="path to providers.toml routing policy",
    )
    add_root_and_json(run)

    claim = subparsers.add_parser("claim", help="stage 3: lease a task's patterns")
    claim.add_argument("--run-id", required=True)
    claim.add_argument("--task-id", required=True)
    claim.add_argument("--holder", required=True)
    claim.add_argument("--ttl-seconds", type=float, default=300.0)
    add_root_and_json(claim)

    checkpoint = subparsers.add_parser(
        "checkpoint", help="stage 3: record a task status transition"
    )
    checkpoint.add_argument("--run-id", required=True)
    checkpoint.add_argument("--task-id", required=True)
    checkpoint.add_argument("--status", required=True, choices=list(CHECKPOINT_STATUSES))
    checkpoint.add_argument("--summary", default="")
    add_root_and_json(checkpoint)

    verify = subparsers.add_parser("verify", help="stage 4: verify completed tasks")
    verify.add_argument("--run-id", required=True)
    verify.add_argument("--verifier-id", default="visceral-verifier")
    verify.add_argument(
        "--backend",
        choices=list(BACKEND_CHOICES),
        default="noop",
        help="verification backend (default: noop)",
    )
    verify.add_argument(
        "--providers-config",
        default=None,
        metavar="PATH",
        help="path to providers.toml routing policy",
    )
    verify.add_argument(
        "--check-cmd",
        default=None,
        metavar="CMD",
        help="optional deterministic check command executed without a shell",
    )
    add_root_and_json(verify)

    learn = subparsers.add_parser("learn", help="stage 4: record outcome-derived learnings")
    learn.add_argument("--run-id", required=True)
    learn.add_argument("--export", action="store_true", help="also export learnings.jsonl")
    add_root_and_json(learn)

    resolve_critique = subparsers.add_parser(
        "resolve-critique",
        help="resolve plan critique(s), re-render the plan, and finalize",
    )
    resolve_critique.add_argument("--run-id", required=True)
    resolve_critique.add_argument(
        "--critique-id",
        action="append",
        required=True,
        metavar="ID",
        help="critique id to resolve (repeatable)",
    )
    resolve_critique.add_argument(
        "--note", default="", help="audit note recorded with the resolution"
    )
    resolve_critique.add_argument(
        "--no-finalize",
        action="store_true",
        help="resolve without finalizing the plan",
    )
    add_root_and_json(resolve_critique)

    quota = subparsers.add_parser(
        "quota",
        help="inspect provider eligibility, 5h windows, binaries, and cooldowns",
    )
    quota.add_argument(
        "--providers-config",
        default=None,
        metavar="PATH",
        help="path to providers.toml routing policy",
    )
    quota.add_argument(
        "--stage",
        choices=list(QUOTA_STAGES),
        default=None,
        help="filter provider eligibility to one waterfall stage",
    )
    add_root_and_json(quota)

    dispatch = subparsers.add_parser(
        "dispatch",
        help="execute full waterfall (recon -> plan -> run -> verify -> learn)",
    )
    dispatch.add_argument("--run-id", required=True)
    dispatch.add_argument(
        "--task",
        action="append",
        default=None,
        metavar="JSON",
        help="one task spec as a JSON object (repeatable)",
    )
    dispatch.add_argument("--tasks-file", default=None, help="JSON file with a list of task specs")
    dispatch.add_argument(
        "--from-handoff",
        default=None,
        metavar="PATH",
        help="crucible handoff.json to load task specs from (composable with --task/--tasks-file)",
    )
    dispatch.add_argument(
        "--pattern",
        action="append",
        default=None,
        metavar="GLOB",
        help="restrict recon scan to matching repo-relative globs (repeatable)",
    )
    dispatch.add_argument("--estimated-files", type=int, default=5)
    dispatch.add_argument("--cross-module", type=int, default=1)
    dispatch.add_argument("--ambiguity-level", type=int, default=1)
    dispatch.add_argument("--risk-level", type=int, default=1)
    dispatch.add_argument(
        "--providers-config",
        default=None,
        metavar="PATH",
        help="path to providers.toml routing policy",
    )
    dispatch.add_argument(
        "--backend",
        choices=list(BACKEND_CHOICES),
        default="noop",
        help="worker and verifier backend (default: noop)",
    )
    dispatch.add_argument(
        "--check-cmd",
        default=None,
        metavar="CMD",
        help="optional deterministic check command executed without a shell",
    )
    dispatch.add_argument("--holder-prefix", default="worker")
    dispatch.add_argument("--verifier-id", default="visceral-verifier")
    dispatch.add_argument(
        "--export-learnings",
        action="store_true",
        help="also export .visceral/learnings.jsonl after stage 4",
    )
    add_root_and_json(dispatch)

    return parser


def _resolve_root(root_arg: str | None) -> Path:
    """The coordination root: explicit --root, else resolved from the cwd.

    The process environment is passed explicitly so the ``VISCERAL_ROOT``
    override is honored (resolve_coordination_root treats ``env=None`` as
    "do not consult env" — the V0 paths contract).
    """
    if root_arg is not None:
        return Path(root_arg).expanduser().resolve()
    return resolve_coordination_root(Path.cwd(), dict(os.environ))


def _emit_json(payload: object) -> None:
    """Print a structured payload (pydantic model, dataclass, or dict)."""
    if hasattr(payload, "model_dump"):
        data = payload.model_dump(mode="json")
    elif dataclasses.is_dataclass(payload) and not isinstance(payload, type):
        data = dataclasses.asdict(payload)
    else:
        data = payload
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _format_validation_error(exc: Exception) -> str:
    """Compact one-line summary of a pydantic ValidationError."""
    parts = []
    for error in exc.errors():  # type: ignore[attr-defined]
        location = ".".join(str(part) for part in error["loc"])
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)


def _parse_tasks(
    args: argparse.Namespace, root: Path
) -> tuple[list[TaskSpec], dict[str, object] | None]:
    """Parse --task/--tasks-file/--from-handoff into TaskSpec models.

    Returns ``(tasks, meta_extra)`` where ``meta_extra`` carries handoff
    provenance for ``runs.meta_json`` when ``--from-handoff`` was given.
    Lazy imports: pydantic/planner/handoff load inside this function.
    """
    from pydantic import ValidationError

    from visceral.planner import TaskSpec

    raw: list[object] = []
    for text in args.task or []:
        try:
            raw.append(json.loads(text))
        except json.JSONDecodeError as exc:
            raise VisceralError.plan_invalid(f"--task is not valid JSON: {exc}") from exc
    if args.tasks_file is not None:
        try:
            data = json.loads(Path(args.tasks_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise VisceralError.plan_invalid(f"--tasks-file unreadable: {exc}") from exc
        if not isinstance(data, list):
            raise VisceralError.plan_invalid(
                "--tasks-file must contain a JSON list of task objects"
            )
        raw.extend(data)
    tasks: list[TaskSpec] = []
    for item in raw:
        try:
            tasks.append(TaskSpec.model_validate(item))
        except ValidationError as exc:
            raise VisceralError.plan_invalid(
                f"invalid task spec: {_format_validation_error(exc)}"
            ) from exc
    meta_extra: dict[str, object] | None = None
    from_handoff = getattr(args, "from_handoff", None)
    if from_handoff is not None:
        from visceral.handoff import load_handoff, load_handoff_provenance

        handoff_path = Path(from_handoff)
        handoff_tasks = load_handoff(handoff_path, root)
        tasks.extend(handoff_tasks)
        provenance = load_handoff_provenance(handoff_path, root)
        meta_extra = {"handoff": provenance.model_dump(mode="json")}
    if not tasks:
        raise VisceralError.plan_invalid(
            "no tasks given: pass --task '<json>', --tasks-file <path>, or --from-handoff <path>"
        )
    return tasks, meta_extra


# --- command implementations (heavy imports live INSIDE these) ------------------------


def _cmd_doctor(args: argparse.Namespace) -> int:
    from visceral.doctor import report_summary, run_doctor

    root = Path(args.root).expanduser().resolve() if args.root else None
    report = run_doctor(root=root)
    if args.json:
        _emit_json(report)
    else:
        print(report_summary(report))
    if not report.healthy:
        failing = [check.name for check in report.checks if not check.ok]
        error = VisceralError.doctor_failed(
            f"doctor found {len(failing)} failing check(s): {', '.join(failing)}"
        )
        print(f"error [{error.code}] {error.message}", file=sys.stderr)
        print(f"remediation: {error.remediation}", file=sys.stderr)
        return error.exit_code
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from visceral.orchestrator import status

    report = status(_resolve_root(args.root), run_id=args.run_id)
    if args.json:
        _emit_json(report)
        return 0
    print(f"root: {report.root}")
    for run in report.runs:
        print(f"run {run.run_id}: mode={run.mode} status={run.status}")
        for task in run.tasks:
            assignee = f" assignee={task.assignee}" if task.assignee else ""
            print(f"  wave {task.wave} {task.task_id}: {task.status}{assignee}")
    for lease in report.leases:
        print(f"lease {lease.path_pattern} held by {lease.holder} until {lease.expires_at}")
    print(f"verifications: {report.verifications}")
    return 0


def _cmd_init_agents(args: argparse.Namespace) -> int:
    from visceral.bootstrap import init_agents

    result = init_agents(_resolve_root(args.root), target=args.target)
    if args.json:
        _emit_json(result)
        return 0
    for written in result.files:
        print(f"{written.status}: {written.path}")
    print(f"targets: {', '.join(result.targets)}")
    return 0


def _cmd_unlock_stale(args: argparse.Namespace) -> int:
    from visceral.orchestrator import reap_stale_leases

    root = _resolve_root(args.root)
    reaped = reap_stale_leases(root)
    if args.json:
        _emit_json({"root": str(root), "reaped": reaped})
    else:
        print(f"reaped {reaped} expired lease(s)")
    return 0


def _cmd_recon(args: argparse.Namespace) -> int:
    from visceral.orchestrator import recon

    summary = recon(_resolve_root(args.root), run_id=args.run_id, patterns=args.pattern)
    if args.json:
        _emit_json(summary)
    else:
        print(
            f"recon {summary.run_id}: {summary.files_scanned} files scanned, "
            f"{summary.findings_recorded} findings recorded"
        )
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    from visceral.orchestrator import plan

    root = _resolve_root(args.root)
    tasks, meta_extra = _parse_tasks(args, root)
    result = plan(
        root,
        run_id=args.run_id,
        tasks=tasks,
        estimated_files=args.estimated_files,
        cross_module=args.cross_module,
        ambiguity_level=args.ambiguity_level,
        risk_level=args.risk_level,
        meta_extra=meta_extra,
    )
    if args.json:
        _emit_json(result)
    else:
        print(
            f"plan {result.run_id}: mode={result.mode} score={result.score}/12 "
            f"tasks={len(result.tasks)} file={result.plan_file}"
        )
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    from visceral.orchestrator import WorkerFn, noop_worker, run

    root = _resolve_root(args.root)
    worker_fn: WorkerFn = noop_worker
    if args.backend == "subprocess":
        from visceral.dispatch import SubprocessWorker
        from visceral.providers import load_routing_policy

        policy = load_routing_policy(root, config_path=args.providers_config)
        worker_fn = SubprocessWorker(root, policy=policy)
    elif args.providers_config is not None:
        from visceral.providers import load_routing_policy

        load_routing_policy(root, config_path=args.providers_config)

    summary = run(
        root,
        run_id=args.run_id,
        worker=worker_fn,
        holder_prefix=args.holder_prefix,
    )
    if args.json:
        _emit_json(summary)
    else:
        print(
            f"run {summary.run_id}: executed={summary.executed} "
            f"failed={summary.failed} skipped={summary.skipped}"
        )
    return 0


def _cmd_claim(args: argparse.Namespace) -> int:
    from visceral.orchestrator import claim

    result = claim(
        _resolve_root(args.root),
        run_id=args.run_id,
        task_id=args.task_id,
        holder=args.holder,
        ttl_seconds=args.ttl_seconds,
    )
    if args.json:
        _emit_json(result)
    else:
        patterns = [lease.path_pattern for lease in result.leases]
        print(f"claimed {result.task_id} by {result.holder}: leases={patterns}")
    return 0


def _cmd_checkpoint(args: argparse.Namespace) -> int:
    from visceral.orchestrator import checkpoint

    state = checkpoint(
        _resolve_root(args.root),
        run_id=args.run_id,
        task_id=args.task_id,
        status=args.status,
        summary=args.summary,
    )
    if args.json:
        _emit_json(state)
    else:
        print(f"task {state.task_id}: {state.status}")
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    from visceral.orchestrator import VerifierFn, noop_verifier, verify

    root = _resolve_root(args.root)
    verifier_fn: VerifierFn = noop_verifier
    if args.backend == "subprocess":
        from visceral.dispatch import CrossLabVerifier
        from visceral.providers import load_routing_policy

        policy = load_routing_policy(root, config_path=args.providers_config)
        verifier_fn = CrossLabVerifier(root, policy=policy, check_cmd=args.check_cmd)
    else:
        if args.providers_config is not None:
            from visceral.providers import load_routing_policy

            load_routing_policy(root, config_path=args.providers_config)
        if args.check_cmd is not None:
            from visceral.dispatch import DeterministicCheckVerifier

            verifier_fn = DeterministicCheckVerifier(root, check_cmd=args.check_cmd)

    summary = verify(
        root,
        run_id=args.run_id,
        verifier=verifier_fn,
        verifier_id=args.verifier_id,
    )
    if args.json:
        _emit_json(summary)
    else:
        print(
            f"verify {summary.run_id}: verified={summary.verified} "
            f"failed={summary.failed} skipped={summary.skipped}"
        )
    return 0


def _cmd_learn(args: argparse.Namespace) -> int:
    from visceral.orchestrator import learn

    summary = learn(_resolve_root(args.root), run_id=args.run_id, export=args.export)
    if args.json:
        _emit_json(summary)
    else:
        print(f"learn {summary.run_id}: recorded={summary.recorded} patterns={summary.patterns}")
        if summary.export_path is not None:
            print(f"exported: {summary.export_path}")
    return 0


def _cmd_resolve_critique(args: argparse.Namespace) -> int:
    from visceral.orchestrator import resolve_critiques

    result = resolve_critiques(
        _resolve_root(args.root),
        run_id=args.run_id,
        critique_ids=args.critique_id,
        note=args.note,
        finalize=not args.no_finalize,
    )
    if args.json:
        _emit_json(result)
    else:
        resolved = sum(1 for c in result.critiques if c.resolved)
        print(
            f"resolve-critique {result.run_id}: {resolved}/{len(result.critiques)}"
            " critique(s) resolved"
        )
    return 0


def _cmd_quota(args: argparse.Namespace) -> int:
    from visceral import db
    from visceral.providers import format_quota_report, inspect_providers, load_routing_policy

    root: Path | None = None
    if args.root is not None:
        root = _resolve_root(args.root)
    else:
        try:
            root = _resolve_root(None)
        except VisceralPathError:
            if args.providers_config is None:
                raise

    policy = load_routing_policy(root, config_path=args.providers_config)
    conn = None
    try:
        if root is not None and db.state_db_path(root).exists():
            conn = db.connect(root)
        report = inspect_providers(conn, policy, stage=args.stage)
    finally:
        if conn is not None:
            conn.close()

    if args.json:
        _emit_json(report)
    else:
        print(format_quota_report(report))
    return 0


def _cmd_dispatch(args: argparse.Namespace) -> int:
    from visceral.dispatch import DispatchBackend, dispatch_waterfall, format_dispatch_receipt
    from visceral.providers import RoutingPolicy, load_routing_policy

    root = _resolve_root(args.root)
    tasks, meta_extra = _parse_tasks(args, root)
    policy: RoutingPolicy | None = None
    if args.backend == "subprocess" or args.providers_config is not None:
        policy = load_routing_policy(root, config_path=args.providers_config)
    backend: DispatchBackend = "subprocess" if args.backend == "subprocess" else "noop"
    receipt = dispatch_waterfall(
        root,
        run_id=args.run_id,
        tasks=tasks,
        backend=backend,
        providers_config=args.providers_config,
        policy=policy,
        check_cmd=args.check_cmd,
        recon_patterns=args.pattern,
        estimated_files=args.estimated_files,
        cross_module=args.cross_module,
        ambiguity_level=args.ambiguity_level,
        risk_level=args.risk_level,
        holder_prefix=args.holder_prefix,
        verifier_id=args.verifier_id,
        export_learnings=args.export_learnings,
        meta_extra=meta_extra,
    )
    if args.json:
        _emit_json(receipt)
    else:
        print(format_dispatch_receipt(receipt))
    return 0


_COMMANDS = {
    "doctor": _cmd_doctor,
    "status": _cmd_status,
    "init-agents": _cmd_init_agents,
    "unlock-stale": _cmd_unlock_stale,
    "recon": _cmd_recon,
    "plan": _cmd_plan,
    "run": _cmd_run,
    "claim": _cmd_claim,
    "checkpoint": _cmd_checkpoint,
    "verify": _cmd_verify,
    "learn": _cmd_learn,
    "resolve-critique": _cmd_resolve_critique,
    "quota": _cmd_quota,
    "dispatch": _cmd_dispatch,
}


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the process exit code."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    try:
        return _COMMANDS[args.command](args)
    except VisceralError as exc:
        print(f"error [{exc.code}] {exc.message}", file=sys.stderr)
        print(f"remediation: {exc.remediation}", file=sys.stderr)
        return exc.exit_code
    except VisceralPathError as exc:
        print(f"error [{exc.code}] {exc.message}", file=sys.stderr)
        return 2
    except Exception as exc:  # top-level internal error boundary
        print(f"internal error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return EXIT_CODE_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
