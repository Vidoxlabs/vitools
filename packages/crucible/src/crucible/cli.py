"""The full ``crucible`` command-line interface (M5).

Every implemented capability is available as a nested subcommand.  Stdout is a
 deterministic JSON envelope by default::

    {"tool": "crucible", "version": "0.1.0", "command": "state init",
     "ok": true, "result": {...}}

``--json`` is accepted as an explicit spelling of that default; ``--format
markdown`` is the only human-oriented output mode.  Diagnostics and domain
errors go to stderr, with exit codes from :mod:`crucible.errors`.  Module-level
imports are stdlib-only plus the light package/error modules: all engine
imports happen inside the selected dispatch function so ``--version`` and all
``--help`` surfaces remain fast and dependency-light.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from crucible import __version__
from crucible.errors import EXIT_CODE_INTERNAL, CrucibleError

# Kept as a compatibility name for M1-M4 callers; these are no longer stubs.
STUB_SUBCOMMANDS: tuple[str, ...] = (
    "session",
    "search",
    "fetch",
    "enrich",
    "corpus",
    "claim",
    "trial",
)
COMMAND_GROUPS: tuple[str, ...] = (
    "doctor",
    "state",
    "session",
    "search",
    "fetch",
    "enrich",
    "corpus",
    "claim",
    "trial",
    "eval",
)


def _add_output(parser: argparse.ArgumentParser, *, root: bool = True) -> None:
    if root:
        parser.add_argument("--root", default=None, help="session root (honors CRUCIBLE_ROOT)")
    parser.add_argument("--json", action="store_true", help="emit deterministic JSON (the default)")
    parser.add_argument(
        "--format",
        choices=("json", "markdown"),
        default="json",
        help="output format (json is the default; markdown is explicit)",
    )


def _add_session(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--session-id", default=None, help="session id slug")
    parser.add_argument("session", nargs="?", default=None, help=argparse.SUPPRESS)


def _add_state_parser(subparsers: Any, name: str) -> None:
    group = subparsers.add_parser(name, help="manage the research blackboard")
    _add_output(group)
    nested = group.add_subparsers(dest="state_command")

    init = nested.add_parser("init", help="initialize a session layout")
    _add_output(init)
    _add_session(init)
    init.add_argument("--objective", default="")

    node_add = nested.add_parser("node-add", help="add a research DAG node")
    _add_output(node_add)
    _add_session(node_add)
    node_add.add_argument("--node-id", required=True)
    node_add.add_argument("--objective", required=True)
    node_add.add_argument(
        "--parent-id", "--parent-ids", dest="parent_ids", action="append", default=[]
    )
    node_add.add_argument("--effort-tier", choices=("solo", "comparison", "broad"), default="solo")
    node_add.add_argument(
        "--negative-boundary",
        "--negative-boundaries",
        dest="negative_boundaries",
        action="append",
        default=[],
    )
    node_add.add_argument(
        "--sufficiency-criterion",
        "--sufficiency-criteria",
        dest="sufficiency_criteria",
        action="append",
        default=[],
    )
    node_add.add_argument("--brief-task", default="")
    node_add.add_argument(
        "--brief-context", "--allowed-tools-and-sources", dest="brief_context", default=""
    )
    node_add.add_argument("--brief-constraints", default="")
    node_add.add_argument(
        "--brief-deliverable", "--output-format", dest="brief_deliverable", default=""
    )
    node_add.add_argument("--reliability-score", type=float, default=None)

    node_complete = nested.add_parser("node-complete", help="complete a DAG node")
    _add_output(node_complete)
    _add_session(node_complete)
    node_complete.add_argument("--node-id", required=True)
    node_complete.add_argument("--reliability-score", type=float, default=None)

    gap_push = nested.add_parser("gap-push", help="push a FIFO gap")
    _add_output(gap_push)
    _add_session(gap_push)
    gap_push.add_argument("--node-id", default="")
    gap_push.add_argument("--description", required=True)

    gap_pop = nested.add_parser("gap-pop", help="claim the oldest open gap")
    _add_output(gap_pop)
    _add_session(gap_pop)

    compress = nested.add_parser("compress", help="write a RE-TRAC 3-facet compression")
    _add_output(compress)
    _add_session(compress)
    compress.add_argument("--node-id", required=True)
    compress.add_argument(
        "--conclusion", "--conclusions", dest="conclusions", action="append", default=[]
    )
    compress.add_argument(
        "--verified-provenance",
        dest="verified_provenance",
        action="append",
        default=[],
    )
    compress.add_argument(
        "--pruned-dead-end-query",
        "--pruned-dead-end-queries",
        dest="pruned_dead_end_queries",
        action="append",
        default=[],
    )

    ingest = nested.add_parser("ingest-yt", help="ingest a yt-md note")
    _add_output(ingest)
    _add_session(ingest)
    ingest.add_argument("--note-path", required=True)

    handoff = nested.add_parser("handoff-visceral", help="write the visceral handoff manifest")
    _add_output(handoff)
    _add_session(handoff)
    handoff.add_argument("--objective", default="")
    handoff.add_argument("--task", action="append", default=[], metavar="JSON")
    handoff.add_argument("--tasks-file", default=None)

    status = nested.add_parser("status", help="inspect a session and its blackboard")
    _add_output(status)
    _add_session(status)

    listing = nested.add_parser("list", help="list existing sessions")
    _add_output(listing)


def _add_trial_arguments(parser: argparse.ArgumentParser, operation: str) -> None:
    _add_output(parser)
    _add_session(parser)
    parser.add_argument("--trial-id", default="")
    parser.add_argument("--timeout-seconds", type=float, default=30.0)
    parser.add_argument("--backend", choices=("local", "e2b", "modal"), default="local")
    if operation == "exec-script":
        parser.add_argument("--items-path", required=True)
        parser.add_argument("--script-path", required=True)
    if operation == "replicate":
        parser.add_argument("--stage", required=True, choices=("plan", "spec", "reproduce"))
        parser.add_argument("--plan-json", default="")
        parser.add_argument("--specs-json", default="")
        parser.add_argument("--materials-json", default="")
        parser.add_argument("--reproduce-script", default="")
    if operation == "bfts":
        parser.add_argument(
            "--stage",
            required=True,
            choices=("preliminary", "tuning", "agenda", "ablation"),
        )
        parser.add_argument("--decisions-json", default="")
        parser.add_argument("--num-drafts", type=int, default=1)
        parser.add_argument("--max-debug-depth", type=int, default=0)
        parser.add_argument("--debug-prob", type=float, default=0.0)
        parser.add_argument("--max-steps", type=int, default=1)
        parser.add_argument("--node-id", default="")
        parser.add_argument("--component", default="")
        parser.add_argument("--with-json", default="")
        parser.add_argument("--without-json", default="")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crucible",
        description=(
            "Zero-daemon deep-research blackboard, multi-provider evidence "
            "retrieval, A-RAG corpus, and sandboxed technique trial runner."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    subparsers = parser.add_subparsers(dest="command")

    doctor = subparsers.add_parser("doctor", help="report offline environment readiness")
    _add_output(doctor)

    _add_state_parser(subparsers, "state")
    _add_state_parser(subparsers, "session")

    search = subparsers.add_parser("search", help="run bounded multi-provider search")
    _add_output(search)
    _add_session(search)
    search.add_argument("--query", action="append", default=[])
    search.add_argument("queries", nargs="*", default=[])
    search.add_argument(
        "--provider",
        choices=("auto", "parallel", "exa", "brave", "searxng"),
        default="auto",
    )
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--budget", type=int, default=8192)

    fetch = subparsers.add_parser("fetch", help="fetch a URL through the waterfall")
    _add_output(fetch)
    _add_session(fetch)
    fetch.add_argument("--url", required=True)
    fetch.add_argument("--no-index", action="store_true", help="do not chunk the fetched file")

    enrich = subparsers.add_parser(
        "enrich", help="snowball scholarship, ingest yt-md, or ingest repo files"
    )
    _add_output(enrich)
    _add_session(enrich)
    enrich.add_argument(
        "--mode", choices=("snowball", "ingest-yt", "ingest-repo"), default="snowball"
    )
    enrich.add_argument("--seed", default="")
    enrich.add_argument("--source-id", default="")
    enrich.add_argument(
        "--provider", choices=("auto", "openalex", "semantic_scholar"), default="auto"
    )
    enrich.add_argument("--max-rounds", type=int, default=3)
    enrich.add_argument("--relation-limit", type=int, default=10)
    enrich.add_argument("--note-path", default="")
    enrich.add_argument("--repo-path", default="")
    enrich.add_argument("--query", default="")

    corpus = subparsers.add_parser("corpus", help="query the local A-RAG corpus")
    _add_output(corpus)
    corpus_nested = corpus.add_subparsers(dest="corpus_command")
    index = corpus_nested.add_parser("index", help="chunk and index a stored source")
    _add_output(index)
    _add_session(index)
    index.add_argument("--source-id", required=True)
    keyword = corpus_nested.add_parser("keyword", help="FTS5 BM25 keyword search")
    _add_output(keyword)
    _add_session(keyword)
    keyword.add_argument("--query", required=True)
    keyword.add_argument("--limit", type=int, default=10)
    semantic = corpus_nested.add_parser("semantic", help="sentence-clue semantic search")
    _add_output(semantic)
    _add_session(semantic)
    semantic.add_argument("--query", required=True)
    semantic.add_argument("--backend", choices=("tfidf", "lancedb"), default="tfidf")
    semantic.add_argument("--limit", type=int, default=10)
    read = corpus_nested.add_parser("read", help="read a chunk with per-agent tracking")
    _add_output(read)
    _add_session(read)
    read.add_argument("--chunk-id", required=True)
    read.add_argument("--agent-id", default="cli")

    claim = subparsers.add_parser("claim", help="log and adjudicate evidence claims")
    _add_output(claim)
    claim_nested = claim.add_subparsers(dest="claim_command")
    add = claim_nested.add_parser("add", help="atomically add one or more claims")
    _add_output(add)
    _add_session(add)
    add.add_argument("--claim-id", default="")
    add.add_argument("--source-id", default="")
    add.add_argument("--quote", default="")
    add.add_argument("--stance", choices=("supports", "refutes", "neutral"), default="neutral")
    add.add_argument("--aspect-tag", default="")
    add.add_argument("--locator", default="")
    add.add_argument("--node-id", default=None)
    add.add_argument("--claim", action="append", default=[], metavar="JSON")
    add.add_argument("--claims-file", default=None)
    adjudicate = claim_nested.add_parser("adjudicate", help="score aspects with Psi")
    _add_output(adjudicate)
    _add_session(adjudicate)
    adjudicate.add_argument("--aspect-tag", default="")
    adjudicate.add_argument("--reference", default=None)
    verify = claim_nested.add_parser("verify-report", help="read-only citation audit")
    _add_output(verify)
    _add_session(verify)
    verify.add_argument("--report-path", default="")
    verify.add_argument("--report-text", default=None)
    verify.add_argument("--fail-on-issues", action="store_true")

    trial = subparsers.add_parser("trial", help="run sandboxed technique trials")
    _add_output(trial)
    trial_nested = trial.add_subparsers(dest="trial_command")
    exec_script = trial_nested.add_parser("exec-script", help="fan a script over items")
    _add_trial_arguments(exec_script, "exec-script")
    replicate = trial_nested.add_parser("replicate", help="drive PaperCoder reproduction")
    _add_trial_arguments(replicate, "replicate")
    bfts = trial_nested.add_parser("bfts", help="drive best-first tree search")
    _add_trial_arguments(bfts, "bfts")
    status = trial_nested.add_parser("status", help="inspect a persisted trial")
    _add_output(status)
    _add_session(status)
    status.add_argument("--trial-id", required=True)

    evaluation = subparsers.add_parser("eval", help="offline evaluation gates")
    _add_output(evaluation)
    eval_nested = evaluation.add_subparsers(dest="eval_command")
    hake = eval_nested.add_parser("hake-gain", help="compute the paired promotion verdict")
    _add_output(hake, root=False)
    hake.add_argument("--baseline", "--without", dest="baseline", required=True)
    hake.add_argument("--candidate", "--with", dest="candidate", required=True)
    hake.add_argument("--require-promotion", action="store_true")
    fact = eval_nested.add_parser("fact-check", help="validate report citation structure")
    _add_output(fact)
    _add_session(fact)
    fact.add_argument("--report-path", default="")
    fact.add_argument("--report-text", default=None)
    fact.add_argument("--fail-on-invalid", action="store_true")
    return parser


def _session_id(args: argparse.Namespace) -> str:
    value = getattr(args, "session_id", None) or getattr(args, "session", None)
    if not value:
        raise CrucibleError.session_invalid("--session-id is required for this command")
    return str(value)


def _root(args: argparse.Namespace) -> Path:
    raw = getattr(args, "root", None)
    if raw:
        return Path(raw).expanduser().resolve()
    from crucible.paths import resolve_session_root

    return resolve_session_root(Path.cwd(), dict(os.environ))


def _connect(
    args: argparse.Namespace, *, create: bool = False, read_only: bool = False
) -> tuple[Path, Any, str]:
    """Resolve root/session and open the session db (M5b explicit-init rule).

    ``create=True`` is the explicit-init path only (``state init`` ->
    :func:`crucible.db.connect_session`, the creation primitive).  Every
    other command requires an existing session via
    :func:`crucible.db.connect_existing_session`, which fails closed with
    ``CRUCIBLE_SESSION_INVALID`` naming the id and creates nothing;
    ``read_only=True`` opens the existing db through sqlite URI ``mode=ro``.
    """
    from crucible import db

    session_id = _session_id(args)
    root = _root(args)
    if create:
        return root, db.connect_session(root, session_id), session_id
    return root, db.connect_existing_session(root, session_id, read_only=read_only), session_id


def _jsonable(value: Any) -> Any:
    """Convert dataclasses/pydantic models/paths to deterministic JSON values."""
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json"))
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _jsonable(dataclasses.asdict(value))
    if isinstance(value, Path):
        return value.as_posix()
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _command_name(args: argparse.Namespace) -> str:
    command = str(args.command)
    if command == "session":
        command = "state"
    for attribute in (
        "state_command",
        "corpus_command",
        "claim_command",
        "trial_command",
        "eval_command",
    ):
        nested = getattr(args, attribute, None)
        if nested:
            return f"{command} {nested}"
    return command


def _emit(args: argparse.Namespace, result: Any, *, ok: bool = True) -> None:
    command = _command_name(args)
    envelope = {
        "tool": "crucible",
        "version": __version__,
        "command": command,
        "ok": ok,
        "result": _jsonable(result),
    }
    if getattr(args, "format", "json") == "markdown":
        print(f"# crucible {command}")
        print(f"ok: {'yes' if ok else 'no'}")
        result_value = envelope["result"]
        items = sorted(result_value.items()) if isinstance(result_value, dict) else []
        for key, value in items:
            rendered = json.dumps(value, sort_keys=True, ensure_ascii=False)
            print(f"- {key}: {rendered}")
        return
    print(json.dumps(envelope, indent=2, sort_keys=True, ensure_ascii=False))


def _report_text(args: argparse.Namespace, root: Path, session_id: str) -> str:
    direct = getattr(args, "report_text", None)
    if direct is not None:
        return str(direct)
    relative = getattr(args, "report_path", "")
    if not relative:
        raise CrucibleError.input_invalid("--report-path or --report-text is required")
    from crucible.paths import resolve_within_root, session_dir

    path = resolve_within_root(session_dir(root, session_id), relative)
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise CrucibleError.input_invalid(f"report {relative!r} is unreadable as UTF-8") from exc


def _parse_json_value(raw: str, label: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CrucibleError.input_invalid(f"{label} is malformed JSON: {exc}") from exc


def _dispatch_state(args: argparse.Namespace) -> Any:
    from crucible import db, enrich, handoff, state

    action = getattr(args, "state_command", None)
    if action == "list":
        return {"sessions": state.list_sessions(_root(args))}
    root, conn, session_id = _connect(
        args, create=(action == "init"), read_only=(action == "status")
    )
    try:
        if action == "init":
            return state.init_session(conn, root, session_id, args.objective)
        if action == "status":
            return state.session_status(conn, root, session_id)
        if action == "node-add":
            return state.add_node(
                conn,
                root,
                session_id,
                node_id=args.node_id,
                objective=args.objective,
                parent_ids=args.parent_ids,
                negative_boundaries=args.negative_boundaries,
                sufficiency_criteria=args.sufficiency_criteria,
                effort_tier=args.effort_tier,
                brief_task=args.brief_task,
                brief_context=args.brief_context,
                brief_constraints=args.brief_constraints,
                brief_deliverable=args.brief_deliverable,
                reliability_score=args.reliability_score,
            )
        if action == "node-complete":
            return state.complete_node(
                conn, root, session_id, args.node_id, reliability_score=args.reliability_score
            )
        if action == "gap-push":
            return state.push_gap(
                conn, root, session_id, node_id=args.node_id, description=args.description
            )
        if action == "gap-pop":
            gap = state.pop_gap(conn, root, session_id)
            return {"gap": gap, "empty": gap is None}
        if action == "compress":
            return state.compress_node(
                conn,
                root,
                session_id,
                node_id=args.node_id,
                conclusions=args.conclusions,
                verified_provenance=args.verified_provenance,
                pruned_dead_end_queries=args.pruned_dead_end_queries,
            )
        if action == "ingest-yt":
            return enrich.ingest_yt_note(conn, root, session_id, args.note_path)
        if action == "handoff-visceral":
            raw_tasks: list[Any] = []
            for raw in args.task:
                raw_tasks.append(_parse_json_value(raw, "--task"))
            if args.tasks_file:
                try:
                    loaded = json.loads(Path(args.tasks_file).read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise CrucibleError.session_invalid(f"--tasks-file unreadable: {exc}") from exc
                if not isinstance(loaded, list):
                    raise CrucibleError.session_invalid("--tasks-file must contain a JSON list")
                raw_tasks.extend(loaded)
            tasks = []
            for item in raw_tasks:
                if not isinstance(item, dict):
                    raise CrucibleError.session_invalid("each handoff task must be an object")
                tasks.append(
                    handoff.HandoffTask(
                        task_id=str(item.get("task_id", "")),
                        objective=str(item.get("objective", "")),
                        file_patterns=[str(value) for value in item.get("file_patterns", [])],
                        acceptance_criteria=[
                            str(value) for value in item.get("acceptance_criteria", [])
                        ],
                    )
                )
            session = state.session_status(conn, root, session_id)["session"]
            objective = args.objective or session.objective
            manifest = handoff.build_handoff_manifest(
                session_id=session_id,
                objective=objective,
                tasks=tasks,
                generated_at=db.utcnow_iso(),
            )
            path = handoff.write_handoff_manifest(db.session_dir(root, session_id), manifest)
            return {
                "session_id": session_id,
                "path": path.relative_to(root).as_posix(),
                "manifest": manifest,
            }
        raise CrucibleError.session_invalid(f"unknown state action {action!r}")
    finally:
        conn.close()


def _dispatch_search(args: argparse.Namespace) -> Any:
    from crucible import search

    root, conn, session_id = _connect(args)
    try:
        queries = [*args.query, *args.queries]
        return search.search(
            conn,
            root,
            session_id,
            queries,
            provider=args.provider,
            limit=args.limit,
            budget=args.budget,
        )
    finally:
        conn.close()


def _dispatch_fetch(args: argparse.Namespace) -> Any:
    from crucible import corpus, fetch

    root, conn, session_id = _connect(args)
    try:
        indexer = None if args.no_index else corpus.SqliteCorpusIndexer(conn, root)
        return fetch.fetch_url(conn, root, session_id, args.url, indexer=indexer)
    finally:
        conn.close()


def _dispatch_enrich(args: argparse.Namespace) -> Any:
    from crucible import enrich, sources

    root, conn, session_id = _connect(args)
    try:
        if args.mode == "ingest-yt":
            if not args.note_path:
                raise CrucibleError.input_invalid("--note-path is required for ingest-yt")
            return enrich.ingest_yt_note(conn, root, session_id, args.note_path)
        if args.mode == "ingest-repo":
            if not args.repo_path:
                raise CrucibleError.input_invalid("--repo-path is required for ingest-repo")
            results = enrich.ingest_repo_path(
                conn, root, session_id, args.repo_path, pattern=args.query
            )
            # Single file: return the bare result; directory: return the list.
            if len(results) == 1:
                return results[0]
            return results
        seed = args.seed.strip()
        if not seed and args.source_id.strip():
            row = sources.get_source(conn, session_id, args.source_id.strip())
            if row is None:
                raise CrucibleError.input_invalid(f"unknown source id {args.source_id.strip()!r}")
            seed = str(row["doi"] or row["url"] or "")
        if not seed:
            raise CrucibleError.input_invalid("snowball mode needs --seed or --source-id")
        return enrich.snowball(
            conn,
            root,
            session_id,
            seed,
            provider=args.provider,
            max_rounds=args.max_rounds,
            relation_limit=args.relation_limit,
        )
    finally:
        conn.close()


def _dispatch_corpus(args: argparse.Namespace) -> Any:
    from crucible import corpus, sources
    from crucible.security import wrap_untrusted

    root, conn, session_id = _connect(
        args, read_only=args.corpus_command in ("keyword", "semantic")
    )
    try:
        action = args.corpus_command
        if action == "index":
            row = sources.get_source(conn, session_id, args.source_id)
            if row is None:
                raise CrucibleError.input_invalid(f"unknown source id {args.source_id!r}")
            local_path = str(row["local_path"] or "")
            if not local_path:
                raise CrucibleError.input_invalid(f"source {args.source_id!r} has no local content")
            corpus.SqliteCorpusIndexer(conn, root).index_source(
                session_id=session_id,
                source_id=args.source_id,
                local_path=local_path,
                sha256=str(row["sha256"]),
            )
            count = conn.execute(
                "SELECT COUNT(*) FROM corpus_chunks WHERE session_id = ? AND source_id = ?",
                (session_id, args.source_id),
            ).fetchone()
            return {"source_id": args.source_id, "indexed_chunks": int(count[0])}
        if action == "keyword":
            return {"hits": corpus.keyword_search(conn, session_id, args.query, limit=args.limit)}
        if action == "semantic":
            return corpus.semantic_search(
                conn, root, session_id, args.query, backend=args.backend, limit=args.limit
            )
        if action == "read":
            read = corpus.chunk_read(conn, session_id, args.chunk_id, agent_id=args.agent_id)
            chunks = []
            for chunk in [read.chunk, *read.neighbors]:
                item = _jsonable(chunk)
                item["text"] = wrap_untrusted(chunk.text)
                chunks.append(item)
            return {"chunks": chunks, "agent_tokens_read": read.agent_tokens_read}
        raise CrucibleError.input_invalid(f"unknown corpus action {action!r}")
    finally:
        conn.close()


def _claim_inputs(args: argparse.Namespace) -> list[Any]:
    from crucible.claims import ClaimInput

    raw_items: list[Any] = []
    for raw in args.claim:
        raw_items.append(_parse_json_value(raw, "--claim"))
    if args.claims_file:
        try:
            loaded = json.loads(Path(args.claims_file).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise CrucibleError.claim_invalid(f"--claims-file unreadable: {exc}") from exc
        if not isinstance(loaded, list):
            raise CrucibleError.claim_invalid("--claims-file must contain a JSON list")
        raw_items.extend(loaded)
    if not raw_items:
        raw_items.append(
            {
                "claim_id": args.claim_id,
                "source_id": args.source_id,
                "quote": args.quote,
                "stance": args.stance,
                "aspect_tag": args.aspect_tag,
                "locator": args.locator,
                "node_id": args.node_id,
            }
        )
    result = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise CrucibleError.claim_invalid("each claim must be a JSON object")
        result.append(
            ClaimInput(
                claim_id=str(item.get("claim_id", "")),
                source_id=str(item.get("source_id", "")),
                verbatim_quote=str(item.get("quote", item.get("verbatim_quote", ""))),
                stance=str(item.get("stance", "neutral")),
                aspect_tag=str(item.get("aspect_tag", "")),
                locator=str(item.get("locator", "")),
                node_id=(str(item["node_id"]) if item.get("node_id") is not None else None),
            )
        )
    return result


def _dispatch_claim(args: argparse.Namespace) -> Any:
    from crucible import claims, state

    root, conn, session_id = _connect(args, read_only=(args.claim_command == "verify-report"))
    try:
        action = args.claim_command
        if action == "add":
            ids = claims.log_claims(conn, session_id, _claim_inputs(args))
            return {"claim_ids": ids}
        if action == "adjudicate":
            reference = None
            if args.reference:
                try:
                    reference = datetime.fromisoformat(args.reference)
                except ValueError as exc:
                    raise CrucibleError.claim_invalid("--reference must be ISO-8601") from exc
            verdicts = state.adjudicate_aspects(
                conn, root, session_id, aspect_tag=args.aspect_tag, reference=reference
            )
            return {"verdicts": verdicts}
        if action == "verify-report":
            report = _report_text(args, root, session_id)
            audit = claims.audit_report_citations(conn, session_id, report)
            result = {
                "ok": audit.ok,
                "cited": audit.cited,
                "verified": audit.verified,
                "issues": [dataclasses.asdict(issue) for issue in audit.issues],
            }
            if args.fail_on_issues and not audit.ok:
                raise CrucibleError.conflict("citation audit found unresolved issues")
            return result
        raise CrucibleError.claim_invalid(f"unknown claim action {action!r}")
    finally:
        conn.close()


def _dispatch_trial(args: argparse.Namespace) -> Any:
    # Reuse the M4 operation dispatcher, not a second implementation of stage
    # validation or sandbox policy.  It is imported only for trial commands.
    from crucible import mcp_server

    root, conn, session_id = _connect(args, read_only=(args.trial_command == "status"))
    try:
        operation = args.trial_command
        result = mcp_server._run_trial_operation(
            conn,
            root,
            session_id,
            operation=operation,
            trial_id=getattr(args, "trial_id", ""),
            stage=getattr(args, "stage", ""),
            items_path=getattr(args, "items_path", ""),
            script_path=getattr(args, "script_path", ""),
            timeout_seconds=getattr(args, "timeout_seconds", 30.0),
            backend=getattr(args, "backend", "local"),
            plan_json=getattr(args, "plan_json", ""),
            specs_json=getattr(args, "specs_json", ""),
            materials_json=getattr(args, "materials_json", ""),
            reproduce_script=getattr(args, "reproduce_script", ""),
            decisions_json=getattr(args, "decisions_json", ""),
            num_drafts=getattr(args, "num_drafts", 1),
            max_debug_depth=getattr(args, "max_debug_depth", 0),
            debug_prob=getattr(args, "debug_prob", 0.0),
            max_steps=getattr(args, "max_steps", 1),
            node_id=getattr(args, "node_id", ""),
            component=getattr(args, "component", ""),
            with_json=getattr(args, "with_json", ""),
            without_json=getattr(args, "without_json", ""),
        )
        if operation == "replicate" and result.status == "reproduction_failed":
            raise CrucibleError.reproduction_failed(
                f"clean-room reproduction failed ({result.classification}); "
                f"artifact: {result.artifact_path}"
            )
        if operation == "exec-script" and result.timed_out:
            raise CrucibleError.sandbox_timeout(
                f"{result.timed_out} trial item(s) exceeded the wall-clock timeout"
            )
        return result
    finally:
        conn.close()


def _dispatch_eval(args: argparse.Namespace) -> Any:
    from crucible import eval as evaluation

    if args.eval_command == "hake-gain":
        promotion = evaluation.evaluate_promotion_files(Path(args.baseline), Path(args.candidate))
        if args.require_promotion and not promotion.promoted:
            raise CrucibleError.conflict("hake-gain promotion gate rejected the candidate")
        return promotion
    if args.eval_command == "fact-check":
        root, conn, session_id = _connect(args, read_only=True)
        try:
            report = _report_text(args, root, session_id)
            fact_verdict = evaluation.validate_report_structure(conn, session_id, report)
            if args.fail_on_invalid and not fact_verdict.valid:
                raise CrucibleError.conflict("fact-check found structural citation violations")
            return fact_verdict
        finally:
            conn.close()
    raise CrucibleError.eval_invalid(f"unknown eval action {args.eval_command!r}")


def _dispatch(args: argparse.Namespace) -> Any:
    command = args.command
    if command in ("state", "session"):
        return _dispatch_state(args)
    if command == "search":
        return _dispatch_search(args)
    if command == "fetch":
        return _dispatch_fetch(args)
    if command == "enrich":
        return _dispatch_enrich(args)
    if command == "corpus":
        return _dispatch_corpus(args)
    if command == "claim":
        return _dispatch_claim(args)
    if command == "trial":
        return _dispatch_trial(args)
    if command == "eval":
        return _dispatch_eval(args)
    raise CrucibleError.input_invalid(f"unknown command {command!r}")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; return the process exit code without tracebacks."""
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help(sys.stderr)
        return 2
    try:
        if args.command == "doctor":
            from crucible.doctor import report_summary, run_doctor

            report = run_doctor(root=Path(args.root).expanduser() if args.root else None)
            if getattr(args, "format", "json") == "markdown":
                print(report_summary(report))
            else:
                _emit(args, report, ok=report.healthy)
            if report.healthy:
                return 0
            raise CrucibleError.doctor_failed(
                "one or more offline environment checks failed; see the report"
            )
        result = _dispatch(args)
        _emit(args, result)
        return 0
    except CrucibleError as exc:
        print(f"error [{exc.code}] {exc.message}", file=sys.stderr)
        print(f"remediation: {exc.remediation}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:  # top-level internal error boundary
        print(f"internal error ({type(exc).__name__}): {exc}", file=sys.stderr)
        return EXIT_CODE_INTERNAL


if __name__ == "__main__":
    sys.exit(main())
