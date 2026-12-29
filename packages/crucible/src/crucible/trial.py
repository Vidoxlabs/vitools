"""The sandboxed trial runner for Crucible (M4): exec-script, replicate, bfts.

All trial state lives in the schema-v4 tables — ``trials`` (one row per
run: technique, persisted state-machine ``status``, ``config_json``,
``result_json``), ``trial_nodes`` (the BFTS tree), and ``trial_events``
(every validated stage transition, in order) — plus artifact directories
under ``<session>/trials/<trial_id>/`` written atomically via
:func:`crucible.db.write_file_atomic`. Paths returned to callers are
session-relative (``trials/<trial_id>/...``).

Every execution goes through the :class:`crucible.sandbox.SandboxBackend`
seam (default: the zero-dep :class:`LocalCleanEnvSandbox`); trial
stdout/stderr is hostile data — raw on disk (storage-layer semantics,
M3 rule), wrapped via :func:`crucible.security.wrap_untrusted` in every
returned preview. All "agent" decisions come from injectable policy
functions (scripted fixtures in tests — NO LLM, NO network); the MCP/CLI
surfaces wire the caller-scripted :class:`StaticReplicatePolicy` /
:class:`QueueBFTSPolicy` adapters, so no LLM runs inside the tool.

Techniques
----------
``exec-script`` (Code Mode)
    :func:`run_exec_script` fans a script out over 1-100 items (production
    fan-outs are 10-100; the runner accepts 1-100 so small fixtures work).
    The script is UNTRUSTED input: it is copied into the sandbox as
    ``trial_script.py`` and invoked ONCE PER ITEM as
    ``python -I trial_script.py item-<i>.json`` (isolated mode, argv
    lists only, stdin DEVNULL, secret-stripped env, per-item wall-clock
    timeout with process-tree kill). The per-item status is authored by
    the RUNNER (exit 0 -> ``processed``, non-zero -> ``failed``, timeout
    -> ``timeout``), never by the script, so a hostile script cannot
    forge its own summary. The structured summary is written to
    ``trials/<trial_id>/summary.json``; raw per-item logs to
    ``trials/<trial_id>/logs/``.

``replicate`` (PaperCoder 3-stage)
    A persisted state machine ``pending -> planned -> specified ->
    reproduced | reproduction_failed``; stage transitions are validated
    (no skipping — a stage called out of order raises
    ``CRUCIBLE_TRIAL_INVALID``) and each transition is recorded in
    ``trial_events``. Stage 1 (:func:`replicate_plan`) writes
    ``plan.json`` (dependency-ordered file build sequence, validated:
    every ``depends_on`` must reference an earlier file) + ``config.yaml``
    (pyyaml, safe dump). Stage 2 (:func:`replicate_spec`) writes
    ``specs/<file>.md`` per declared file. Stage 3
    (:func:`replicate_reproduce`) executes ``reproduce.sh`` in a FRESH
    clean-room sandbox (new tempdir; ONLY the declared files + the
    script are copied — no interactive state, no stage-1/2 artifacts)
    and classifies failures with deterministic rules (see
    :func:`classify_reproduction_failure`). ``sh``/``bash`` is found via
    ``shutil.which``; on a host without any POSIX shell the stage raises
    ``CRUCIBLE_TRIAL_INVALID`` with a clear message (tests skip via a
    capability-guarded skipif — documented Windows limitation).

``bfts`` (AI Scientist-v2 Best-First Tree Search, 4 stages)
    Tree state in ``trial_nodes`` (node_id, parent_id, stage, status,
    metrics_json, debug_depth). Stage 1 ``preliminary``
    (:func:`bfts_preliminary`) spawns ``num_drafts`` root implementations,
    each in its own sandbox :meth:`fork` (the BFTS branching seam).
    Stage 2 ``tuning`` (:func:`bfts_tuning`) grows debug generations per
    node while ``debug_depth < max_debug_depth`` AND an injectable RNG
    draw is strictly below ``debug_prob`` (never global ``random``; the
    default is a per-run ``random.Random(0)``). Stage 3 ``agenda``
    (:func:`bfts_agenda`) expands the best node (highest ``metrics[
    "score"]``, ties by node_id) up to ``max_steps`` total expansions,
    then halts. Stage 4 ``ablation`` (:func:`bfts_ablation`) records the
    component-strip causal delta (score with vs without the component).
    Bounds: ``1 <= num_drafts <= 8``, ``0 <= max_debug_depth <= 10``,
    ``0.0 <= debug_prob <= 1.0``, ``1 <= max_steps <= 100``.
"""

from __future__ import annotations

import json
import random
import shutil
import sqlite3
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import yaml

from crucible import db
from crucible.errors import CrucibleError
from crucible.paths import resolve_within_root, session_dir, validate_relative_path
from crucible.sandbox import LocalCleanEnvSandbox, SandboxBackend
from crucible.security import inline_preview, sha256_hex, wrap_untrusted
from crucible.sources import require_session

#: Item-count bounds for exec-script fan-outs (production: 10-100).
MIN_ITEMS = 1
MAX_ITEMS = 100

#: BFTS bounds (owner choices, recorded in docs/decisions.md).
MIN_DRAFTS = 1
MAX_DRAFTS = 8
MAX_DEBUG_DEPTH_BOUND = 10
MAX_STEPS_BOUND = 100

#: Bound for returned stdout/stderr previews (untrusted, wrapped).
PREVIEW_CHARS = 2000

#: Fixed seed-file names inside a sandbox workdir (the exec-script contract).
SCRIPT_SEED_NAME = "trial_script.py"
ITEMS_SEED_NAME = "items.json"
REPRODUCE_SCRIPT_NAME = "reproduce.sh"

#: Python error signatures -> extraction_or_build_error (deterministic).
_BUILD_ERROR_SIGNATURES: tuple[str, ...] = (
    "Traceback (most recent call last)",
    "SyntaxError",
    "ImportError",
    "ModuleNotFoundError",
    "NameError",
    "command not found",
)

#: Missing-file signatures checked against config-referenced data files.
_MISSING_FILE_SIGNATURES: tuple[str, ...] = (
    "No such file or directory",
    "cannot find",
    "not found",
)


# ---------------------------------------------------------------------------
# Shared trial infrastructure
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class TrialRecord:
    """One trials row, decoded."""

    trial_id: str
    session_id: str
    technique: str
    status: str
    config_json: str
    result_json: str
    created_at: str
    finished_at: str | None


@dataclass(frozen=True)
class TrialEvent:
    """One recorded stage transition."""

    event_id: str
    from_status: str
    to_status: str
    detail_json: str
    created_at: str


@dataclass(frozen=True)
class TrialStatus:
    """The status query return: record + nodes + events + artifact pointer."""

    trial_id: str
    technique: str
    status: str
    nodes: list[BFTSNode]
    events: list[TrialEvent]
    artifact_dir: str
    result_json: str


def _default_nonce() -> str:
    return uuid.uuid4().hex


def _trial_id_for(session_id: str, technique: str, now_iso: str, nonce: str) -> str:
    """Deterministic trial id: ``tr-<sha256(session\\ntechnique\\nnow\\nnonce)[:16]>``."""
    digest = sha256_hex(f"{session_id}\n{technique}\n{now_iso}\n{nonce}")[:16]
    return f"tr-{digest}"


def _artifact_dir(root: Path, session_id: str, trial_id: str) -> Path:
    path = session_dir(root, session_id) / "trials" / trial_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def _artifact_pointer(session_id: str, trial_id: str, name: str) -> str:
    return f"trials/{trial_id}/{name}"


def _record_event(
    conn: sqlite3.Connection,
    trial_id: str,
    session_id: str,
    from_status: str,
    to_status: str,
    now_iso: str,
    detail: Mapping[str, Any] | None = None,
) -> None:
    event_id = f"ev-{sha256_hex(f'{trial_id}\n{from_status}\n{to_status}\n{now_iso}')[:16]}"
    conn.execute(
        "INSERT INTO trial_events (event_id, trial_id, session_id, from_status, "
        "to_status, detail_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            event_id,
            trial_id,
            session_id,
            from_status,
            to_status,
            json.dumps(dict(detail or {}), sort_keys=True),
            now_iso,
        ),
    )


def _create_trial(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    technique: str,
    config: Mapping[str, Any],
    *,
    sandbox_provider: str = "local",
    node_id: str | None = None,
    now: Callable[[], str] = db.utcnow_iso,
    nonce: Callable[[], str] | None = None,
) -> str:
    """Insert the trials row (status ``pending``) + artifact dir + first event.

    Requires the ``sessions`` row to already exist (M5b explicit-init-only:
    :func:`crucible.sources.require_session` fails closed with
    ``CRUCIBLE_SESSION_INVALID`` naming the id when it is missing).
    """
    require_session(conn, session_id)
    now_iso = now()
    trial_id = _trial_id_for(session_id, technique, now_iso, (nonce or _default_nonce)())
    _artifact_dir(root, session_id, trial_id)
    with db.write_transaction(conn):
        conn.execute(
            "INSERT INTO trials (trial_id, session_id, node_id, technique, "
            "sandbox_provider, status, config_json, result_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', ?, '{}', ?)",
            (
                trial_id,
                session_id,
                node_id,
                technique,
                sandbox_provider,
                json.dumps(dict(config), sort_keys=True),
                now_iso,
            ),
        )
        _record_event(conn, trial_id, session_id, "", "pending", now_iso)
    return trial_id


def _transition(
    conn: sqlite3.Connection,
    session_id: str,
    trial_id: str,
    expected: Sequence[str],
    to_status: str,
    now_iso: str,
    *,
    result_json: str | None = None,
    finish: bool = False,
    detail: Mapping[str, Any] | None = None,
) -> str:
    """Validated stage transition: current status must be in ``expected``.

    Returns the from-status. Out-of-order calls (stage skipping) raise
    ``CRUCIBLE_TRIAL_INVALID``; every successful transition updates the
    trials row and records a ``trial_events`` row in ONE transaction.
    """
    row = conn.execute(
        "SELECT status FROM trials WHERE trial_id = ? AND session_id = ?",
        (trial_id, session_id),
    ).fetchone()
    if row is None:
        raise CrucibleError.trial_invalid(
            f"unknown trial id {trial_id!r} in session {session_id!r}"
        )
    from_status = str(row[0])
    if from_status not in expected:
        raise CrucibleError.trial_invalid(
            f"trial {trial_id!r} is in status {from_status!r}; stage transition to "
            f"{to_status!r} requires one of {list(expected)} (no stage skipping)"
        )
    with db.write_transaction(conn):
        if result_json is not None:
            conn.execute(
                "UPDATE trials SET status = ?, result_json = ?, finished_at = ? WHERE trial_id = ?",
                (to_status, result_json, now_iso if finish else None, trial_id),
            )
        else:
            conn.execute(
                "UPDATE trials SET status = ?, finished_at = ? WHERE trial_id = ?",
                (to_status, now_iso if finish else None, trial_id),
            )
        _record_event(conn, trial_id, session_id, from_status, to_status, now_iso, detail)
    return from_status


def get_trial(conn: sqlite3.Connection, session_id: str, trial_id: str) -> TrialRecord:
    """Load one trial row; unknown ids raise ``CRUCIBLE_TRIAL_INVALID``."""
    row = conn.execute(
        "SELECT trial_id, session_id, technique, status, config_json, result_json, "
        "created_at, finished_at FROM trials WHERE trial_id = ? AND session_id = ?",
        (trial_id, session_id),
    ).fetchone()
    if row is None:
        raise CrucibleError.trial_invalid(
            f"unknown trial id {trial_id!r} in session {session_id!r}"
        )
    return TrialRecord(
        trial_id=str(row[0]),
        session_id=str(row[1]),
        technique=str(row[2]),
        status=str(row[3]),
        config_json=str(row[4]),
        result_json=str(row[5]),
        created_at=str(row[6]),
        finished_at=str(row[7]) if row[7] is not None else None,
    )


def list_trial_events(conn: sqlite3.Connection, session_id: str, trial_id: str) -> list[TrialEvent]:
    """Every recorded transition of one trial, in insertion order (read-only).

    Ordered by ``rowid`` (insertion order), not ``created_at``: transitions
    inside one run can share the same fixed-width timestamp, and the
    recorded order is the semantic one.
    """
    get_trial(conn, session_id, trial_id)  # fails closed on unknown ids
    rows = conn.execute(
        "SELECT event_id, from_status, to_status, detail_json, created_at "
        "FROM trial_events WHERE trial_id = ? AND session_id = ? ORDER BY rowid",
        (trial_id, session_id),
    ).fetchall()
    return [
        TrialEvent(
            event_id=str(row[0]),
            from_status=str(row[1]),
            to_status=str(row[2]),
            detail_json=str(row[3]),
            created_at=str(row[4]),
        )
        for row in rows
    ]


def trial_status(
    conn: sqlite3.Connection, root: Path, session_id: str, trial_id: str
) -> TrialStatus:
    """The status query: record + tree nodes + events + artifact pointer."""
    record = get_trial(conn, session_id, trial_id)
    return TrialStatus(
        trial_id=record.trial_id,
        technique=record.technique,
        status=record.status,
        nodes=list_trial_nodes(conn, session_id, trial_id),
        events=list_trial_events(conn, session_id, trial_id),
        artifact_dir=f"trials/{trial_id}",
        result_json=record.result_json,
    )


# ---------------------------------------------------------------------------
# exec-script (Code Mode)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExecItemResult:
    """One item's runner-authored outcome."""

    index: int
    status: str  # "processed" | "failed" | "timeout"
    returncode: int


@dataclass(frozen=True)
class ExecScriptSummary:
    """The exec-script return: runner-authored summary + artifact pointer."""

    trial_id: str
    items_total: int
    processed: int
    failed: int
    timed_out: int
    results: list[ExecItemResult]
    artifact_path: str
    stdout_preview: str
    stderr_preview: str


def _load_items(path: Path) -> list[Any]:
    """Load an items file (JSON array or JSONL); fail closed on bad input."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise CrucibleError.trial_invalid(f"items file {path.name!r} unreadable: {exc}") from exc
    stripped = text.strip()
    if not stripped:
        raise CrucibleError.trial_invalid("items file is empty")
    items: list[Any] = []
    if stripped.startswith("["):
        try:
            data = json.loads(stripped)
        except json.JSONDecodeError as exc:
            raise CrucibleError.trial_invalid(f"items file is malformed JSON: {exc}") from exc
        if not isinstance(data, list):
            raise CrucibleError.trial_invalid("items JSON must be an array")
        items = list(data)
    else:
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise CrucibleError.trial_invalid(
                    f"items JSONL line {line_number} is malformed: {exc}"
                ) from exc
    if not (MIN_ITEMS <= len(items) <= MAX_ITEMS):
        raise CrucibleError.trial_invalid(
            f"items count {len(items)} outside the allowed {MIN_ITEMS}..{MAX_ITEMS}"
        )
    return items


def run_exec_script(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    items_path: str,
    script_path: str,
    *,
    timeout_seconds: float = 30.0,
    sandbox: SandboxBackend | None = None,
    now: Callable[[], str] = db.utcnow_iso,
    nonce: Callable[[], str] | None = None,
) -> ExecScriptSummary:
    """Fan an UNTRUSTED script out over the items, one sandboxed run per item.

    Both paths are session-root-relative and resolved fail-closed. The
    script is seeded into the sandbox as ``trial_script.py`` and invoked
    as ``python -I trial_script.py item-<i>.json``; the RUNNER authors
    each item's status from the exit code / timeout, so a hostile script
    cannot forge its own summary. Raw per-item logs land in
    ``trials/<trial_id>/logs/``; returned previews are wrap_untrusted-
    wrapped and bounded.
    """
    if timeout_seconds <= 0:
        raise CrucibleError.trial_invalid(
            f"timeout_seconds must be positive, got {timeout_seconds}"
        )
    items_file = resolve_within_root(root, items_path)
    script_file = resolve_within_root(root, script_path)
    if not script_file.is_file():
        raise CrucibleError.trial_invalid(f"script file {script_path!r} does not exist")
    items = _load_items(items_file)
    try:
        script_text = script_file.read_text(encoding="utf-8")
    except OSError as exc:
        raise CrucibleError.trial_invalid(f"script file unreadable: {exc}") from exc

    trial_id = _create_trial(
        conn,
        root,
        session_id,
        "exec-script",
        {
            "items_path": items_path,
            "script_path": script_path,
            "timeout_seconds": timeout_seconds,
            "items_total": len(items),
        },
        now=now,
        nonce=nonce,
    )
    artifact_dir = _artifact_dir(root, session_id, trial_id)
    logs_dir = artifact_dir / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    now_iso = now()
    _transition(conn, session_id, trial_id, ("pending",), "running", now_iso)

    own_sandbox = sandbox is None
    active = sandbox if sandbox is not None else LocalCleanEnvSandbox()
    results: list[ExecItemResult] = []
    all_stdout: list[str] = []
    all_stderr: list[str] = []
    try:
        active.write_file(SCRIPT_SEED_NAME, script_text)
        active.write_file(ITEMS_SEED_NAME, json.dumps(items, indent=2, sort_keys=True) + "\n")
        for index, item in enumerate(items):
            item_name = f"item-{index}.json"
            active.write_file(item_name, json.dumps(item) + "\n")
            outcome = active.run(
                active.python_argv(SCRIPT_SEED_NAME, item_name),
                timeout_seconds=timeout_seconds,
            )
            if outcome.timed_out:
                status = "timeout"
            elif outcome.returncode == 0:
                status = "processed"
            else:
                status = "failed"
            results.append(
                ExecItemResult(index=index, status=status, returncode=outcome.returncode)
            )
            all_stdout.append(outcome.stdout)
            all_stderr.append(outcome.stderr)
            # Raw per-item logs on disk (storage-layer raw; wrapped at output).
            db.write_file_atomic(logs_dir / f"item-{index}.stdout.txt", outcome.stdout)
            db.write_file_atomic(logs_dir / f"item-{index}.stderr.txt", outcome.stderr)
    finally:
        if own_sandbox and isinstance(active, LocalCleanEnvSandbox):
            active.cleanup()

    processed = sum(1 for r in results if r.status == "processed")
    failed = sum(1 for r in results if r.status == "failed")
    timed_out = sum(1 for r in results if r.status == "timeout")
    summary = ExecScriptSummary(
        trial_id=trial_id,
        items_total=len(items),
        processed=processed,
        failed=failed,
        timed_out=timed_out,
        results=results,
        artifact_path=_artifact_pointer(session_id, trial_id, "summary.json"),
        stdout_preview=wrap_untrusted(inline_preview("".join(all_stdout), PREVIEW_CHARS)),
        stderr_preview=wrap_untrusted(inline_preview("".join(all_stderr), PREVIEW_CHARS)),
    )
    summary_json = (
        json.dumps(
            {
                "trial_id": trial_id,
                "technique": "exec-script",
                "items_total": summary.items_total,
                "processed": processed,
                "failed": failed,
                "timed_out": timed_out,
                "results": [
                    {"index": r.index, "status": r.status, "returncode": r.returncode}
                    for r in results
                ],
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )
    db.write_file_atomic(artifact_dir / "summary.json", summary_json)
    finish_iso = now()
    _transition(
        conn,
        session_id,
        trial_id,
        ("running",),
        "completed",
        finish_iso,
        result_json=json.dumps(
            {
                "items_total": len(items),
                "processed": processed,
                "failed": failed,
                "timed_out": timed_out,
                "artifact_path": summary.artifact_path,
            },
            sort_keys=True,
        ),
        finish=True,
        detail={"processed": processed, "failed": failed, "timed_out": timed_out},
    )
    return summary


# ---------------------------------------------------------------------------
# replicate (PaperCoder 3-stage)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PlanFile:
    """One declared file in the dependency-ordered build sequence."""

    path: str
    depends_on: list[str]


@dataclass(frozen=True)
class ReplicatePlan:
    """Stage-1 output: the build plan + config + config-referenced data files."""

    files: list[PlanFile]
    config: Mapping[str, Any]
    data_files: list[str]


@dataclass(frozen=True)
class FileSpec:
    """Stage-2 output for one file: interface/constraint spec + content."""

    path: str
    spec_markdown: str
    content: str


class ReplicatePolicy(Protocol):
    """The injectable stage-input seam (scripted fixtures in tests; no LLM)."""

    def plan(self, config: Mapping[str, Any]) -> ReplicatePlan:
        """Stage 1: the dependency-ordered build plan for the given config."""
        ...

    def specs(self, plan: ReplicatePlan) -> list[FileSpec]:
        """Stage 2: per-file interface/constraint specs (+ extracted content)."""
        ...

    def materials(self, plan: ReplicatePlan, specs: Sequence[FileSpec]) -> Mapping[str, str]:
        """Stage 3: path -> content for the clean-room copy (declared files)."""
        ...

    def reproduce_script(self, plan: ReplicatePlan, specs: Sequence[FileSpec]) -> str:
        """Stage 3: the reproduce.sh content executed in the clean room."""
        ...


@dataclass(frozen=True)
class ReproduceResult:
    """The stage-3 return: status + deterministic classification + pointers."""

    trial_id: str
    status: str  # "reproduced" | "reproduction_failed"
    classification: str  # "success" | "author_ambiguity_or_missing_data"
    # | "extraction_or_build_error"
    returncode: int
    timed_out: bool
    artifact_path: str
    stdout_preview: str
    stderr_preview: str


def _validate_plan(plan: ReplicatePlan) -> None:
    """Fail-closed plan validation: paths, known deps, dependency order."""
    if not plan.files:
        raise CrucibleError.trial_invalid("replicate plan declares no files")
    seen: set[str] = set()
    for plan_file in plan.files:
        validate_relative_path(plan_file.path)
        if plan_file.path in seen:
            raise CrucibleError.trial_invalid(
                f"replicate plan declares duplicate file {plan_file.path!r}"
            )
        for dependency in plan_file.depends_on:
            if dependency not in seen:
                raise CrucibleError.trial_invalid(
                    f"replicate plan file {plan_file.path!r} depends on "
                    f"{dependency!r}, which is not built earlier (plans must be "
                    "dependency-ordered and reference only declared files)"
                )
        seen.add(plan_file.path)
    for data_file in plan.data_files:
        validate_relative_path(data_file)


def _plan_to_json(plan: ReplicatePlan) -> str:
    return (
        json.dumps(
            {
                "files": [{"path": f.path, "depends_on": list(f.depends_on)} for f in plan.files],
                "config": dict(plan.config),
                "data_files": list(plan.data_files),
            },
            indent=2,
            sort_keys=True,
        )
        + "\n"
    )


def _plan_from_json(text: str) -> ReplicatePlan:
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CrucibleError.trial_invalid(f"stored plan.json is malformed: {exc}") from exc
    return ReplicatePlan(
        files=[
            PlanFile(path=str(f["path"]), depends_on=[str(d) for d in f.get("depends_on", [])])
            for f in data["files"]
        ],
        config=dict(data.get("config", {})),
        data_files=[str(d) for d in data.get("data_files", [])],
    )


def _load_plan(artifact_dir: Path) -> ReplicatePlan:
    plan_path = artifact_dir / "plan.json"
    if not plan_path.is_file():
        raise CrucibleError.trial_invalid("trial has no plan.json artifact (stage 1 missing)")
    plan = _plan_from_json(plan_path.read_text(encoding="utf-8"))
    _validate_plan(plan)
    return plan


def replicate_plan(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    config: Mapping[str, Any],
    *,
    policy: ReplicatePolicy,
    sandbox_provider: str = "local",
    now: Callable[[], str] = db.utcnow_iso,
    nonce: Callable[[], str] | None = None,
) -> str:
    """Stage 1: write ``plan.json`` + ``config.yaml``; status -> ``planned``."""
    plan = policy.plan(config)
    _validate_plan(plan)
    trial_id = _create_trial(
        conn,
        root,
        session_id,
        "replicate",
        {"config": dict(config), "data_files": list(plan.data_files)},
        sandbox_provider=sandbox_provider,
        now=now,
        nonce=nonce,
    )
    artifact_dir = _artifact_dir(root, session_id, trial_id)
    db.write_file_atomic(artifact_dir / "plan.json", _plan_to_json(plan))
    db.write_file_atomic(
        artifact_dir / "config.yaml",
        yaml.safe_dump(dict(plan.config), sort_keys=True, allow_unicode=True),
    )
    _transition(conn, session_id, trial_id, ("pending",), "planned", now())
    return trial_id


def replicate_spec(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    trial_id: str,
    *,
    policy: ReplicatePolicy,
    now: Callable[[], str] = db.utcnow_iso,
) -> list[str]:
    """Stage 2: write ``specs/<file>.md`` + ``specs.json``; -> ``specified``.

    The full FileSpec list is persisted to ``specs.json`` so stage 3
    loads the SPECIFIED inputs from disk instead of re-invoking the
    policy (a persisted state machine: each stage consumes the previous
    stage's stored artifacts).
    """
    record = get_trial(conn, session_id, trial_id)
    if record.technique != "replicate":
        raise CrucibleError.trial_invalid(
            f"trial {trial_id!r} is technique {record.technique!r}, not 'replicate'"
        )
    artifact_dir = _artifact_dir(root, session_id, trial_id)
    plan = _load_plan(artifact_dir)
    specs = policy.specs(plan)
    spec_paths: list[str] = []
    specs_dir = artifact_dir / "specs"
    specs_dir.mkdir(parents=True, exist_ok=True)
    for spec in specs:
        validate_relative_path(spec.path)
        safe_name = spec.path.replace("/", "__") + ".md"
        db.write_file_atomic(specs_dir / safe_name, spec.spec_markdown)
        spec_paths.append(f"trials/{trial_id}/specs/{safe_name}")
    db.write_file_atomic(
        artifact_dir / "specs.json",
        json.dumps(
            [
                {
                    "path": spec.path,
                    "spec_markdown": spec.spec_markdown,
                    "content": spec.content,
                }
                for spec in specs
            ],
            indent=2,
            sort_keys=True,
        )
        + "\n",
    )
    _transition(conn, session_id, trial_id, ("planned",), "specified", now())
    return spec_paths


def _load_specs(artifact_dir: Path) -> list[FileSpec]:
    """Load the stage-2 persisted specs; missing specs.json fails closed."""
    specs_path = artifact_dir / "specs.json"
    if not specs_path.is_file():
        raise CrucibleError.trial_invalid(
            "trial has no specs.json artifact (stage 2 missing); run the spec "
            "stage before reproduce"
        )
    try:
        data = json.loads(specs_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CrucibleError.trial_invalid(f"stored specs.json is malformed: {exc}") from exc
    return [
        FileSpec(
            path=str(item["path"]),
            spec_markdown=str(item["spec_markdown"]),
            content=str(item["content"]),
        )
        for item in data
    ]


def classify_reproduction_failure(
    output: str, plan: ReplicatePlan, declared_files: Sequence[str]
) -> str:
    """Deterministic failure classification (documented rules, fixed precedence).

    Rule A -> ``author_ambiguity_or_missing_data``: the failure output
    references a config-declared DATA file (``plan.data_files``) — the
    authors' data is missing or ambiguous, not an extraction bug — OR the
    output shows a missing-file signature for a path that is NOT one of
    the declared build files.

    Rule B -> ``extraction_or_build_error`` (default): the output shows a
    Python/shell error signature (traceback, SyntaxError, ImportError,
    ModuleNotFoundError, NameError, "command not found"), or the run
    failed without matching Rule A — a build/extraction problem unless
    evidence points at missing author data.

    Rule A is checked FIRST (fixed precedence); ties go to Rule A.
    """
    for data_file in plan.data_files:
        if data_file and data_file in output:
            return "author_ambiguity_or_missing_data"
    declared = set(declared_files)
    for signature in _MISSING_FILE_SIGNATURES:
        if signature in output:
            # Missing-file evidence: author data unless the missing path is
            # one of the declared build files (then it is a build error).
            mentioned = [path for path in plan.data_files if path in output]
            if mentioned:
                return "author_ambiguity_or_missing_data"
            if not any(path in output for path in declared):
                return "author_ambiguity_or_missing_data"
    for signature in _BUILD_ERROR_SIGNATURES:
        if signature in output:
            return "extraction_or_build_error"
    return "extraction_or_build_error"


def replicate_reproduce(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    trial_id: str,
    *,
    policy: ReplicatePolicy,
    timeout_seconds: float = 120.0,
    now: Callable[[], str] = db.utcnow_iso,
) -> ReproduceResult:
    """Stage 3: run ``reproduce.sh`` in a FRESH clean-room sandbox.

    The clean room is a NEW tempdir holding ONLY the declared files
    (contents from ``policy.materials``) plus ``reproduce.sh`` — no
    interactive state, no stage-1/2 artifacts. The shell is found via
    ``shutil.which`` (``sh`` then ``bash``); without any POSIX shell the
    stage raises ``CRUCIBLE_TRIAL_INVALID`` (documented Windows
    limitation; tests skip via capability-guarded skipif).
    """
    record = get_trial(conn, session_id, trial_id)
    if record.technique != "replicate":
        raise CrucibleError.trial_invalid(
            f"trial {trial_id!r} is technique {record.technique!r}, not 'replicate'"
        )
    if timeout_seconds <= 0:
        raise CrucibleError.trial_invalid(
            f"timeout_seconds must be positive, got {timeout_seconds}"
        )
    artifact_dir = _artifact_dir(root, session_id, trial_id)
    plan = _load_plan(artifact_dir)
    specs = _load_specs(artifact_dir)
    materials = policy.materials(plan, specs)
    declared = [f.path for f in plan.files]
    missing_materials = [path for path in declared if path not in materials]
    if missing_materials:
        raise CrucibleError.trial_invalid(
            f"policy materials missing declared files: {missing_materials}"
        )
    script_text = policy.reproduce_script(plan, specs)

    shell = shutil.which("sh") or shutil.which("bash")
    if shell is None:
        raise CrucibleError.trial_invalid(
            "no POSIX shell (sh/batch) found on PATH; clean-room reproduction "
            "requires sh or bash (documented Windows limitation)"
        )

    clean_room = LocalCleanEnvSandbox()
    try:
        for path in declared:
            clean_room.write_file(path, str(materials[path]))
        clean_room.write_file(REPRODUCE_SCRIPT_NAME, script_text)
        outcome = clean_room.run(
            [shell, REPRODUCE_SCRIPT_NAME],
            timeout_seconds=timeout_seconds,
        )
    finally:
        clean_room.cleanup()

    combined = outcome.stdout + outcome.stderr
    if outcome.returncode == 0 and not outcome.timed_out:
        status = "reproduced"
        classification = "success"
    else:
        status = "reproduction_failed"
        classification = classify_reproduction_failure(combined, plan, declared)

    db.write_file_atomic(artifact_dir / "reproduce.stdout.txt", outcome.stdout)
    db.write_file_atomic(artifact_dir / "reproduce.stderr.txt", outcome.stderr)
    result_payload = {
        "status": status,
        "classification": classification,
        "returncode": outcome.returncode,
        "timed_out": outcome.timed_out,
    }
    db.write_file_atomic(
        artifact_dir / "reproduce_result.json",
        json.dumps(result_payload, indent=2, sort_keys=True) + "\n",
    )
    _transition(
        conn,
        session_id,
        trial_id,
        ("specified",),
        status,
        now(),
        result_json=json.dumps(result_payload, sort_keys=True),
        finish=True,
        detail={"classification": classification},
    )
    return ReproduceResult(
        trial_id=trial_id,
        status=status,
        classification=classification,
        returncode=outcome.returncode,
        timed_out=outcome.timed_out,
        artifact_path=f"trials/{trial_id}/reproduce_result.json",
        stdout_preview=wrap_untrusted(inline_preview(outcome.stdout, PREVIEW_CHARS)),
        stderr_preview=wrap_untrusted(inline_preview(outcome.stderr, PREVIEW_CHARS)),
    )


# ---------------------------------------------------------------------------
# bfts (Best-First Tree Search)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class BFTSNode:
    """One tree node (a trial_nodes row, decoded)."""

    node_id: str
    parent_id: str | None
    stage: str
    status: str
    metrics: Mapping[str, float]
    debug_depth: int


@dataclass(frozen=True)
class AblationResult:
    """The stage-4 return: the component-strip causal delta."""

    trial_id: str
    node_id: str
    component: str
    with_score: float
    without_score: float
    delta: float


class BFTSPolicy(Protocol):
    """The injectable agent-decision seam (scripted in tests; no LLM)."""

    def draft(self, trial_id: str, index: int) -> Mapping[str, float]:
        """Stage 1: the metric record of root draft ``index``."""
        ...

    def debug(self, node: BFTSNode) -> Mapping[str, float]:
        """Stage 2: the metric record after one debug generation of ``node``."""
        ...

    def expand(self, node: BFTSNode) -> list[Mapping[str, float]]:
        """Stage 3: metric records for the children of an expanded ``node``."""
        ...

    def ablate(
        self, node: BFTSNode, component: str
    ) -> tuple[Mapping[str, float], Mapping[str, float]]:
        """Stage 4: (metrics with the component, metrics without it)."""
        ...


def _node_score(node: BFTSNode) -> float:
    """The best-first comparator key; missing/invalid scores fail closed."""
    raw = node.metrics.get("score")
    if not isinstance(raw, (int, float)):
        raise CrucibleError.trial_invalid(
            f"node {node.node_id!r} has no numeric 'score' metric; the BFTS "
            "agenda compares nodes by metrics['score']"
        )
    return float(raw)


def _insert_node(
    conn: sqlite3.Connection,
    session_id: str,
    trial_id: str,
    node_id: str,
    parent_id: str | None,
    stage: str,
    status: str,
    metrics: Mapping[str, float],
    debug_depth: int,
    now_iso: str,
) -> None:
    conn.execute(
        "INSERT INTO trial_nodes (node_id, trial_id, session_id, parent_id, stage, "
        "status, metrics_json, debug_depth, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            node_id,
            trial_id,
            session_id,
            parent_id,
            stage,
            status,
            json.dumps(dict(metrics), sort_keys=True),
            debug_depth,
            now_iso,
            now_iso,
        ),
    )


def _node_id_for(trial_id: str, seq: int) -> str:
    """Deterministic node id: ``<trial_id>-n<seq>`` (unique per trial)."""
    return f"{trial_id}-n{seq}"


def list_trial_nodes(conn: sqlite3.Connection, session_id: str, trial_id: str) -> list[BFTSNode]:
    """Every tree node of one trial, ordered by node_id (read-only)."""
    get_trial(conn, session_id, trial_id)
    rows = conn.execute(
        "SELECT node_id, parent_id, stage, status, metrics_json, debug_depth "
        "FROM trial_nodes WHERE trial_id = ? AND session_id = ? ORDER BY node_id",
        (trial_id, session_id),
    ).fetchall()
    return [
        BFTSNode(
            node_id=str(row[0]),
            parent_id=str(row[1]) if row[1] is not None else None,
            stage=str(row[2]),
            status=str(row[3]),
            metrics={str(k): float(v) for k, v in json.loads(str(row[4])).items()},
            debug_depth=int(row[5]),
        )
        for row in rows
    ]


def _require_technique(record: TrialRecord, technique: str) -> None:
    if record.technique != technique:
        raise CrucibleError.trial_invalid(
            f"trial {record.trial_id!r} is technique {record.technique!r}, not {technique!r}"
        )


def bfts_preliminary(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    *,
    num_drafts: int,
    policy: BFTSPolicy,
    sandbox: SandboxBackend | None = None,
    sandbox_provider: str = "local",
    now: Callable[[], str] = db.utcnow_iso,
    nonce: Callable[[], str] | None = None,
) -> str:
    """Stage 1: spawn ``num_drafts`` root implementations, each via sandbox fork."""
    if not (MIN_DRAFTS <= num_drafts <= MAX_DRAFTS):
        raise CrucibleError.trial_invalid(
            f"num_drafts {num_drafts} outside the allowed {MIN_DRAFTS}..{MAX_DRAFTS}"
        )
    trial_id = _create_trial(
        conn,
        root,
        session_id,
        "bfts",
        {"num_drafts": num_drafts},
        sandbox_provider=sandbox_provider,
        now=now,
        nonce=nonce,
    )
    now_iso = now()
    _transition(conn, session_id, trial_id, ("pending",), "preliminary", now_iso)
    own_sandbox = sandbox is None
    base = sandbox if sandbox is not None else LocalCleanEnvSandbox()
    try:
        with db.write_transaction(conn):
            for index in range(num_drafts):
                forked = base.fork()
                try:
                    metrics = policy.draft(trial_id, index)
                finally:
                    if isinstance(forked, LocalCleanEnvSandbox):
                        forked.cleanup()
                _insert_node(
                    conn,
                    session_id,
                    trial_id,
                    _node_id_for(trial_id, index),
                    None,
                    "preliminary",
                    "drafted",
                    {str(k): float(v) for k, v in metrics.items()},
                    0,
                    now_iso,
                )
    finally:
        if own_sandbox and isinstance(base, LocalCleanEnvSandbox):
            base.cleanup()
    return trial_id


def bfts_tuning(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    trial_id: str,
    *,
    max_debug_depth: int,
    debug_prob: float,
    policy: BFTSPolicy,
    rng: Callable[[], float] | None = None,
    now: Callable[[], str] = db.utcnow_iso,
) -> None:
    """Stage 2: grow debug generations under the depth/probability bounds.

    For each existing node (ordered by node_id), a debug chain grows while
    ``chain.debug_depth < max_debug_depth`` AND ``rng() < debug_prob``
    (strict comparison; the RNG seam is injectable and NEVER the global
    ``random`` — the default is a per-run ``random.Random(0)``). Reaching
    ``max_debug_depth`` stops debugging that node.
    """
    if not (0 <= max_debug_depth <= MAX_DEBUG_DEPTH_BOUND):
        raise CrucibleError.trial_invalid(
            f"max_debug_depth {max_debug_depth} outside the allowed 0..{MAX_DEBUG_DEPTH_BOUND}"
        )
    if not (0.0 <= debug_prob <= 1.0):
        raise CrucibleError.trial_invalid(f"debug_prob {debug_prob} outside the allowed 0.0..1.0")
    record = get_trial(conn, session_id, trial_id)
    _require_technique(record, "bfts")
    draw = rng if rng is not None else random.Random(0).random
    now_iso = now()
    _transition(conn, session_id, trial_id, ("preliminary",), "tuning", now_iso)
    nodes = list_trial_nodes(conn, session_id, trial_id)
    seq = len(nodes)
    with db.write_transaction(conn):
        for node in nodes:
            current = node
            while current.debug_depth < max_debug_depth and draw() < debug_prob:
                metrics = policy.debug(current)
                child_id = _node_id_for(trial_id, seq)
                seq += 1
                _insert_node(
                    conn,
                    session_id,
                    trial_id,
                    child_id,
                    current.node_id,
                    "tuning",
                    "debugged",
                    {str(k): float(v) for k, v in metrics.items()},
                    current.debug_depth + 1,
                    now_iso,
                )
                current = BFTSNode(
                    node_id=child_id,
                    parent_id=current.node_id,
                    stage="tuning",
                    status="debugged",
                    metrics={str(k): float(v) for k, v in metrics.items()},
                    debug_depth=current.debug_depth + 1,
                )


def bfts_agenda(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    trial_id: str,
    *,
    max_steps: int,
    policy: BFTSPolicy,
    now: Callable[[], str] = db.utcnow_iso,
) -> None:
    """Stage 3: best-first expansion, halted at ``max_steps`` total expansions.

    Each step expands the not-yet-expanded node with the highest
    ``metrics["score"]`` (ties by node_id ascending); expansion adds the
    policy's children as ``agenda``-stage nodes. The loop halts exactly
    at ``max_steps`` expansions or when no expandable node remains.
    """
    if not (1 <= max_steps <= MAX_STEPS_BOUND):
        raise CrucibleError.trial_invalid(
            f"max_steps {max_steps} outside the allowed 1..{MAX_STEPS_BOUND}"
        )
    record = get_trial(conn, session_id, trial_id)
    _require_technique(record, "bfts")
    now_iso = now()
    _transition(conn, session_id, trial_id, ("tuning",), "agenda", now_iso)
    nodes = list_trial_nodes(conn, session_id, trial_id)
    seq = len(nodes)
    expanded: set[str] = set()
    steps = 0
    with db.write_transaction(conn):
        while steps < max_steps:
            candidates = [n for n in nodes if n.node_id not in expanded]
            if not candidates:
                break
            best = min(candidates, key=lambda n: (-_node_score(n), n.node_id))
            expanded.add(best.node_id)
            children = policy.expand(best)
            for metrics in children:
                child_id = _node_id_for(trial_id, seq)
                seq += 1
                decoded = {str(k): float(v) for k, v in metrics.items()}
                _insert_node(
                    conn,
                    session_id,
                    trial_id,
                    child_id,
                    best.node_id,
                    "agenda",
                    "expanded",
                    decoded,
                    best.debug_depth,
                    now_iso,
                )
                nodes.append(
                    BFTSNode(
                        node_id=child_id,
                        parent_id=best.node_id,
                        stage="agenda",
                        status="expanded",
                        metrics=decoded,
                        debug_depth=best.debug_depth,
                    )
                )
            steps += 1


def bfts_ablation(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    trial_id: str,
    *,
    node_id: str,
    component: str,
    policy: BFTSPolicy,
    now: Callable[[], str] = db.utcnow_iso,
) -> AblationResult:
    """Stage 4: component-strip causal delta (score with vs without)."""
    if not component.strip():
        raise CrucibleError.trial_invalid("ablation component must not be empty")
    record = get_trial(conn, session_id, trial_id)
    _require_technique(record, "bfts")
    nodes = {n.node_id: n for n in list_trial_nodes(conn, session_id, trial_id)}
    node = nodes.get(node_id)
    if node is None:
        raise CrucibleError.trial_invalid(f"unknown node id {node_id!r} in trial {trial_id!r}")
    now_iso = now()
    _transition(conn, session_id, trial_id, ("agenda",), "ablation", now_iso)
    with_metrics, without_metrics = policy.ablate(node, component)
    with_score = float(with_metrics.get("score", 0.0))
    without_score = float(without_metrics.get("score", 0.0))
    delta = with_score - without_score
    existing = json.loads(record.result_json or "{}")
    ablations = list(existing.get("ablations", []))
    ablations.append(
        {
            "node_id": node_id,
            "component": component,
            "with_score": with_score,
            "without_score": without_score,
            "delta": delta,
        }
    )
    _transition(
        conn,
        session_id,
        trial_id,
        ("ablation",),
        "completed",
        now(),
        result_json=json.dumps({"ablations": ablations}, sort_keys=True),
        finish=True,
        detail={"node_id": node_id, "component": component, "delta": delta},
    )
    return AblationResult(
        trial_id=trial_id,
        node_id=node_id,
        component=component,
        with_score=with_score,
        without_score=without_score,
        delta=delta,
    )


# ---------------------------------------------------------------------------
# Caller-scriptable policy adapters (the MCP/M5 wiring seam)
# ---------------------------------------------------------------------------


class StaticReplicatePolicy:
    """A ReplicatePolicy from FIXED caller-provided stage inputs.

    The MCP tool and M5 CLI wire stage inputs through this adapter: the
    calling agent scripts the plan/specs/materials/reproduce script in
    the tool call, and the runner enforces validation, persistence, and
    the clean-room execution. No LLM inside the tool.
    """

    def __init__(
        self,
        *,
        plan: ReplicatePlan | None = None,
        specs: Sequence[FileSpec] = (),
        materials: Mapping[str, str] | None = None,
        reproduce_script: str = "",
    ) -> None:
        self._plan = plan
        self._specs = list(specs)
        self._materials = dict(materials or {})
        self._reproduce_script = reproduce_script

    def plan(self, config: Mapping[str, Any]) -> ReplicatePlan:
        if self._plan is None:
            raise CrucibleError.trial_invalid(
                "static replicate policy has no plan; pass plan_json for the plan stage"
            )
        return self._plan

    def specs(self, plan: ReplicatePlan) -> list[FileSpec]:
        if not self._specs:
            raise CrucibleError.trial_invalid(
                "static replicate policy has no specs; pass specs_json for the spec stage"
            )
        return list(self._specs)

    def materials(self, plan: ReplicatePlan, specs: Sequence[FileSpec]) -> Mapping[str, str]:
        return dict(self._materials)

    def reproduce_script(self, plan: ReplicatePlan, specs: Sequence[FileSpec]) -> str:
        if not self._reproduce_script:
            raise CrucibleError.trial_invalid(
                "static replicate policy has no reproduce script; pass reproduce_script"
            )
        return self._reproduce_script


class QueueBFTSPolicy:
    """A BFTSPolicy consuming caller-scripted metric queues in order.

    Each queue is consumed in deterministic node order (node_id ascending
    for tuning; best-first order for agenda); an exhausted queue raises
    ``CRUCIBLE_TRIAL_INVALID`` — the caller must script enough decisions.
    No LLM inside the tool; the bounds enforcement stays in the runner.
    """

    def __init__(
        self,
        *,
        drafts: Sequence[Mapping[str, float]] = (),
        debug_metrics: Sequence[Mapping[str, float]] = (),
        expansions: Sequence[Sequence[Mapping[str, float]]] = (),
        ablation: tuple[Mapping[str, float], Mapping[str, float]] | None = None,
    ) -> None:
        self._drafts = [dict(d) for d in drafts]
        self._debug_metrics = [dict(d) for d in debug_metrics]
        self._expansions = [[dict(m) for m in child] for child in expansions]
        self._ablation = ablation
        self._debug_index = 0
        self._expansion_index = 0

    def draft(self, trial_id: str, index: int) -> Mapping[str, float]:
        if index >= len(self._drafts):
            raise CrucibleError.trial_invalid(
                f"draft decisions exhausted at index {index}; script one metric "
                "record per root draft"
            )
        return self._drafts[index]

    def debug(self, node: BFTSNode) -> Mapping[str, float]:
        if self._debug_index >= len(self._debug_metrics):
            raise CrucibleError.trial_invalid(
                "debug decisions exhausted; script one metric record per debug "
                "generation (or lower debug_prob / max_debug_depth)"
            )
        metrics = self._debug_metrics[self._debug_index]
        self._debug_index += 1
        return metrics

    def expand(self, node: BFTSNode) -> list[Mapping[str, float]]:
        if self._expansion_index >= len(self._expansions):
            raise CrucibleError.trial_invalid(
                "expansion decisions exhausted; script one child-metric list per "
                "agenda step (or lower max_steps)"
            )
        children: list[Mapping[str, float]] = list(self._expansions[self._expansion_index])
        self._expansion_index += 1
        return children

    def ablate(
        self, node: BFTSNode, component: str
    ) -> tuple[Mapping[str, float], Mapping[str, float]]:
        if self._ablation is None:
            raise CrucibleError.trial_invalid(
                "ablation decisions missing; pass with_json/without_json"
            )
        return self._ablation


__all__ = [
    "MAX_DEBUG_DEPTH_BOUND",
    "MAX_DRAFTS",
    "MAX_ITEMS",
    "MAX_STEPS_BOUND",
    "MIN_DRAFTS",
    "MIN_ITEMS",
    "AblationResult",
    "BFTSNode",
    "BFTSPolicy",
    "ExecItemResult",
    "ExecScriptSummary",
    "FileSpec",
    "PlanFile",
    "QueueBFTSPolicy",
    "ReplicatePlan",
    "ReplicatePolicy",
    "ReproduceResult",
    "StaticReplicatePolicy",
    "TrialEvent",
    "TrialRecord",
    "TrialStatus",
    "bfts_ablation",
    "bfts_agenda",
    "bfts_preliminary",
    "bfts_tuning",
    "classify_reproduction_failure",
    "get_trial",
    "list_trial_events",
    "list_trial_nodes",
    "replicate_plan",
    "replicate_reproduce",
    "replicate_spec",
    "run_exec_script",
    "trial_status",
]
