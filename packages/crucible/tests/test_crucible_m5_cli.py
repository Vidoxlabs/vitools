"""M5 CLI wiring tests: real subcommands, JSON envelopes, and exit codes.

These tests intentionally exercise argv rather than only the Python APIs.  All
state lives under tmp_path; provider calls are replaced with deterministic
fakes and no test performs network I/O.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
import yaml
from crucible import db
from crucible.cli import main
from crucible.security import sha256_hex
from crucible.sources import SourceInput, register_sources

NO_SHELL = shutil.which("sh") is None and shutil.which("bash") is None


def _call(capsys: pytest.CaptureFixture[str], argv: list[str]) -> tuple[int, dict[str, Any], str]:
    code = main(argv)
    captured = capsys.readouterr()
    payload = json.loads(captured.out) if captured.out.strip() else {}
    return code, payload, captured.err


def _ok(payload: dict[str, Any], command: str) -> dict[str, Any]:
    assert payload["tool"] == "crucible"
    assert payload["command"] == command
    assert payload["ok"] is True
    result = payload["result"]
    assert isinstance(result, dict)
    return result


def _init(root: Path, capsys: pytest.CaptureFixture[str], session: str = "s1") -> None:
    code, payload, err = _call(
        capsys,
        ["state", "init", "--root", str(root), "--session-id", session, "--objective", "research"],
    )
    assert code == 0, err
    _ok(payload, "state init")


def _source(root: Path, session: str = "s1") -> str:
    conn = db.connect_session(root, session)
    try:
        return register_sources(
            conn,
            root,
            session,
            [SourceInput(key="https://example.com/evidence", url="https://example.com/evidence")],
        )[0]
    finally:
        conn.close()


def test_state_dag_gap_compression_and_handoff_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(tmp_path, capsys)
    code, payload, err = _call(
        capsys,
        [
            "state",
            "node-add",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--node-id",
            "n1",
            "--objective",
            "find evidence",
            "--effort-tier",
            "comparison",
            "--sufficiency-criterion",
            "two independent sources",
            "--negative-boundary",
            "no unsourced claims",
            "--output-format",
            "findings/n1.md",
            "--allowed-tools-and-sources",
            "search,fetch",
        ],
    )
    assert code == 0, err
    node = _ok(payload, "state node-add")
    assert node["node_id"] == "n1"
    assert node["effort_tier"] == "comparison"
    assert node["sufficiency_criteria"] == ["two independent sources"]

    code, payload, err = _call(
        capsys,
        [
            "state",
            "node-complete",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--node-id",
            "n1",
            "--reliability-score",
            "0.75",
        ],
    )
    assert code == 0, err
    assert _ok(payload, "state node-complete")["status"] == "completed"

    code, payload, err = _call(
        capsys, ["state", "status", "--root", str(tmp_path), "--session-id", "s1"]
    )
    assert code == 0, err
    assert _ok(payload, "state status")["counts"]["dag_nodes"] == 1
    code, payload, err = _call(capsys, ["state", "list", "--root", str(tmp_path)])
    assert code == 0, err
    assert _ok(payload, "state list")["sessions"][0]["session_id"] == "s1"

    for description in ("first gap", "second gap"):
        code, payload, err = _call(
            capsys,
            [
                "state",
                "gap-push",
                "--root",
                str(tmp_path),
                "--session-id",
                "s1",
                "--node-id",
                "n1",
                "--description",
                description,
            ],
        )
        assert code == 0, err
        _ok(payload, "state gap-push")
    code, payload, err = _call(
        capsys, ["state", "gap-pop", "--root", str(tmp_path), "--session-id", "s1"]
    )
    assert code == 0, err
    assert _ok(payload, "state gap-pop")["gap"]["description"] == "first gap"
    code, payload, err = _call(
        capsys, ["state", "gap-pop", "--root", str(tmp_path), "--session-id", "s1"]
    )
    assert code == 0, err
    assert _ok(payload, "state gap-pop")["gap"]["description"] == "second gap"
    code, payload, err = _call(
        capsys, ["state", "gap-pop", "--root", str(tmp_path), "--session-id", "s1"]
    )
    assert code == 0, err
    drained = _ok(payload, "state gap-pop")
    assert drained["empty"] is True
    assert drained["gap"] is None

    code, payload, err = _call(
        capsys,
        [
            "state",
            "compress",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--node-id",
            "n1",
            "--conclusion",
            "completed",
            "--verified-provenance",
            "src-1",
            "--pruned-dead-end-query",
            "obsolete query",
        ],
    )
    assert code == 0, err
    compressed = _ok(payload, "state compress")
    assert compressed["conclusions"] == ["completed"]
    assert compressed["verified_provenance"] == ["src-1"]
    assert compressed["pruned_dead_end_queries"] == ["obsolete query"]

    task = {
        "task_id": "task-1",
        "objective": "verify the evidence",
        "file_patterns": ["src/**"],
        "acceptance_criteria": ["citations resolve"],
    }
    code, payload, err = _call(
        capsys,
        [
            "state",
            "handoff-visceral",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--objective",
            "research",
            "--task",
            json.dumps(task),
        ],
    )
    assert code == 0, err
    handoff = _ok(payload, "state handoff-visceral")
    assert handoff["path"].endswith("handoff.json")
    assert (tmp_path / ".crucible" / "sessions" / "s1" / "handoff.json").is_file()

    tasks_file = tmp_path / "tasks.json"
    tasks_file.write_text(json.dumps([{**task, "task_id": "task-2"}]), encoding="utf-8")
    code, payload, err = _call(
        capsys,
        [
            "state",
            "handoff-visceral",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--tasks-file",
            str(tasks_file),
        ],
    )
    assert code == 0, err
    from_file = _ok(payload, "state handoff-visceral")
    assert from_file["manifest"]["visceral_plan"]["tasks"][0]["task_id"] == "task-2"


def test_state_ingest_yt_and_invalid_session_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(tmp_path, capsys)
    layout = tmp_path / ".crucible" / "sessions" / "s1"
    body = "\ntranscript line\n"
    frontmatter = {
        "video_id": "abc123",
        "source_url": "https://youtu.be/abc123",
        "title": "Fixture",
        "sha256": sha256_hex(body),
    }
    (layout / "note.md").write_text(
        "---\n" + yaml.safe_dump(frontmatter, sort_keys=False) + "---\n" + body,
        encoding="utf-8",
    )
    code, payload, err = _call(
        capsys,
        [
            "state",
            "ingest-yt",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--note-path",
            "note.md",
        ],
    )
    assert code == 0, err
    assert _ok(payload, "state ingest-yt")["video_id"] == "abc123"

    code, payload, err = _call(
        capsys, ["state", "init", "--root", str(tmp_path), "--session-id", "../bad"]
    )
    assert code == 2
    assert payload == {}
    assert "CRUCIBLE_SESSION_INVALID" in err
    assert "Traceback" not in err


def test_session_alias_and_explicit_markdown(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(tmp_path, capsys)
    code = main(
        [
            "session",
            "status",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--format",
            "markdown",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert captured.out.startswith("# crucible state status\n")
    assert "ok: yes" in captured.out
    assert '"tool": "crucible"' not in captured.out


def test_handoff_requires_an_initialized_session(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    code, payload, err = _call(
        capsys,
        [
            "state",
            "handoff-visceral",
            "--root",
            str(tmp_path),
            "--session-id",
            "ghost",
            "--objective",
            "research",
        ],
    )
    assert code == 2
    assert payload == {}
    assert "CRUCIBLE_SESSION_INVALID" in err
    assert "ghost" in err
    assert "Traceback" not in err
    # M5b: the failed read/write on an unknown session creates NOTHING (the
    # old auto-provisioning left a full layout + state.db behind).
    assert not (tmp_path / ".crucible").exists()


def test_search_fetch_and_enrich_wrap_m2_with_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, capsys)
    from crucible import enrich, fetch, search

    seen: dict[str, Any] = {}

    def fake_search(
        conn: Any,
        root: Path,
        session_id: str,
        queries: list[str],
        **kwargs: Any,
    ) -> Any:
        seen["search"] = kwargs
        return search.SearchResult(
            provider="exa",
            queries=[search.QueryResult("q", "q", "corpus/serp/q.json", ["src-1"])],
            source_ids=["src-1"],
        )

    monkeypatch.setattr(search, "search", fake_search)
    code, payload, err = _call(
        capsys,
        [
            "search",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--query",
            "q",
            "--provider",
            "exa",
            "--limit",
            "4",
            "--budget",
            "1000",
        ],
    )
    assert code == 0, err
    assert _ok(payload, "search")["source_ids"] == ["src-1"]
    assert seen["search"]["budget"] == 1000
    assert seen["search"]["provider"] == "exa"

    def fake_fetch(conn: Any, root: Path, session_id: str, url: str, **kwargs: Any) -> Any:
        seen["fetch"] = kwargs
        return fetch.FetchResult("src-1", "corpus/fetched/src-1.md", "abc", "jina", "T", [])

    monkeypatch.setattr(fetch, "fetch_url", fake_fetch)
    code, payload, err = _call(
        capsys,
        ["fetch", "--root", str(tmp_path), "--session-id", "s1", "--url", "https://example.com"],
    )
    assert code == 0, err
    assert _ok(payload, "fetch")["path"] == "corpus/fetched/src-1.md"

    def fake_snowball(conn: Any, root: Path, session_id: str, seed: str, **kwargs: Any) -> Any:
        seen["enrich"] = kwargs
        return enrich.SnowballResult("openalex", seed, [], ["src-2"], True)

    monkeypatch.setattr(enrich, "snowball", fake_snowball)
    code, payload, err = _call(
        capsys,
        [
            "enrich",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--seed",
            "10.1234/seed",
            "--provider",
            "openalex",
            "--max-rounds",
            "2",
            "--relation-limit",
            "7",
        ],
    )
    assert code == 0, err
    assert _ok(payload, "enrich")["source_ids"] == ["src-2"]
    assert seen["enrich"]["max_rounds"] == 2
    assert seen["enrich"]["relation_limit"] == 7


def test_corpus_cli_index_keyword_semantic_and_read(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(tmp_path, capsys)
    source_id = _source(tmp_path)
    layout = tmp_path / ".crucible" / "sessions" / "s1"
    fetched = layout / "corpus" / "fetched"
    fetched.mkdir(parents=True, exist_ok=True)
    (fetched / f"{source_id}.md").write_text("alpha beta evidence. gamma delta.", encoding="utf-8")
    conn = db.connect_session(tmp_path, "s1")
    try:
        register_sources(
            conn,
            tmp_path,
            "s1",
            [
                SourceInput(
                    key="https://example.com/evidence",
                    url="https://example.com/evidence",
                    local_path=f"corpus/fetched/{source_id}.md",
                    sha256="fixture",
                )
            ],
            update_content=True,
        )
    finally:
        conn.close()

    code, payload, err = _call(
        capsys,
        [
            "corpus",
            "index",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--source-id",
            source_id,
        ],
    )
    assert code == 0, err
    assert _ok(payload, "corpus index")["indexed_chunks"] == 1
    code, payload, err = _call(
        capsys,
        ["corpus", "keyword", "--root", str(tmp_path), "--session-id", "s1", "--query", "alpha"],
    )
    assert code == 0, err
    hit = _ok(payload, "corpus keyword")["hits"][0]
    code, payload, err = _call(
        capsys,
        ["corpus", "semantic", "--root", str(tmp_path), "--session-id", "s1", "--query", "alpha"],
    )
    assert code == 0, err
    assert _ok(payload, "corpus semantic")["backend"] == "tfidf"
    code, payload, err = _call(
        capsys,
        [
            "corpus",
            "read",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--chunk-id",
            hit["chunk_id"],
            "--agent-id",
            "agent-1",
        ],
    )
    assert code == 0, err
    read = _ok(payload, "corpus read")
    assert read["chunks"][0]["text"].count("UNTRUSTED_EXTERNAL_CONTENT BEGIN") == 1
    assert read["agent_tokens_read"] > 0


def test_claim_add_adjudicate_and_verify_report(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(tmp_path, capsys)
    source_id = _source(tmp_path)
    code, payload, err = _call(
        capsys,
        [
            "claim",
            "add",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--claim-id",
            "c1",
            "--source-id",
            source_id,
            "--quote",
            "verbatim evidence",
            "--stance",
            "supports",
            "--aspect-tag",
            "aspect",
            "--locator",
            "https://example.com/evidence",
        ],
    )
    assert code == 0, err
    assert _ok(payload, "claim add")["claim_ids"] == ["c1"]

    claims_file = tmp_path / "claims.json"
    claims_file.write_text(
        json.dumps(
            [
                {
                    "claim_id": claim_id,
                    "source_id": source_id,
                    "quote": f"quote {claim_id}",
                    "stance": "supports",
                    "aspect_tag": "batch",
                    "locator": "https://example.com/evidence",
                }
                for claim_id in ("c2", "c3")
            ]
        ),
        encoding="utf-8",
    )
    code, payload, err = _call(
        capsys,
        [
            "claim",
            "add",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--claims-file",
            str(claims_file),
        ],
    )
    assert code == 0, err
    assert _ok(payload, "claim add")["claim_ids"] == ["c2", "c3"]
    single_json = {
        "claim_id": "c4",
        "source_id": source_id,
        "quote": "quote c4",
        "aspect_tag": "batch",
        "locator": "https://example.com/evidence",
    }
    code, payload, err = _call(
        capsys,
        [
            "claim",
            "add",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--claim",
            json.dumps(single_json),
        ],
    )
    assert code == 0, err
    assert _ok(payload, "claim add")["claim_ids"] == ["c4"]

    code, payload, err = _call(
        capsys,
        [
            "claim",
            "adjudicate",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--aspect-tag",
            "aspect",
        ],
    )
    assert code == 0, err
    verdict = _ok(payload, "claim adjudicate")["verdicts"][0]
    assert verdict["label"] in {"Supported", "Contested", "Refuted"}
    report = tmp_path / ".crucible" / "sessions" / "s1" / "report.md"
    report.write_text("Evidence [claim:c1@https://example.com/evidence].\n", encoding="utf-8")
    code, payload, err = _call(
        capsys,
        [
            "claim",
            "verify-report",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--report-path",
            "report.md",
        ],
    )
    assert code == 0, err
    assert _ok(payload, "claim verify-report")["ok"] is True


def test_trial_exec_bfts_and_reproduction_failure_exit(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(tmp_path, capsys)
    (tmp_path / "items.json").write_text(json.dumps([{"n": 1}]), encoding="utf-8")
    (tmp_path / "script.py").write_text("print('ok')\n", encoding="utf-8")
    code, payload, err = _call(
        capsys,
        [
            "trial",
            "exec-script",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--items-path",
            "items.json",
            "--script-path",
            "script.py",
        ],
    )
    assert code == 0, err
    exec_result = _ok(payload, "trial exec-script")
    assert exec_result["processed"] == 1
    code, payload, err = _call(
        capsys,
        [
            "trial",
            "status",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--trial-id",
            exec_result["trial_id"],
        ],
    )
    assert code == 0, err
    assert _ok(payload, "trial status")["status"] == "completed"

    code, payload, err = _call(
        capsys,
        [
            "trial",
            "bfts",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--stage",
            "preliminary",
            "--num-drafts",
            "1",
            "--decisions-json",
            json.dumps([{"score": 0.5}]),
        ],
    )
    assert code == 0, err
    bfts_id = _ok(payload, "trial bfts")["trial_id"]
    assert bfts_id.startswith("tr-")

    plan = {"files": [{"path": "main.py", "depends_on": []}], "config": {}, "data_files": []}
    code, payload, err = _call(
        capsys,
        [
            "trial",
            "replicate",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--stage",
            "plan",
            "--plan-json",
            json.dumps(plan),
        ],
    )
    assert code == 0, err
    replicate_id = _ok(payload, "trial replicate")["trial_id"]
    code, payload, err = _call(
        capsys,
        [
            "trial",
            "replicate",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--stage",
            "spec",
            "--trial-id",
            replicate_id,
            "--specs-json",
            json.dumps([{"path": "main.py", "spec_markdown": "# spec", "content": "print('x')"}]),
        ],
    )
    assert code == 0, err
    code, payload, err = _call(
        capsys,
        [
            "trial",
            "replicate",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--stage",
            "reproduce",
            "--trial-id",
            replicate_id,
            "--materials-json",
            json.dumps({"main.py": "print('x')"}),
            "--reproduce-script",
            "exit 1\n",
        ],
    )
    if NO_SHELL:
        assert code == 2
        assert "CRUCIBLE_TRIAL_INVALID" in err
    else:
        assert code == 3
        assert "CRUCIBLE_REPRODUCTION_FAILED" in err
    assert "Traceback" not in err


def test_eval_hake_gain_and_fact_check(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    baseline = tmp_path / "baseline.json"
    candidate = tmp_path / "candidate.json"
    baseline.write_text(
        json.dumps(
            {"cases": [{"case_id": "a", "passed": True}, {"case_id": "b", "passed": False}]}
        ),
        encoding="utf-8",
    )
    candidate.write_text(
        json.dumps({"cases": [{"case_id": "a", "passed": True}, {"case_id": "b", "passed": True}]}),
        encoding="utf-8",
    )
    code, payload, err = _call(
        capsys,
        ["eval", "hake-gain", "--baseline", str(baseline), "--candidate", str(candidate)],
    )
    assert code == 0, err
    assert _ok(payload, "eval hake-gain")["promoted"] is True

    _init(tmp_path, capsys)
    source_id = _source(tmp_path)
    code, payload, err = _call(
        capsys,
        [
            "claim",
            "add",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--claim-id",
            "c1",
            "--source-id",
            source_id,
            "--quote",
            "q",
            "--aspect-tag",
            "a",
            "--locator",
            "https://example.com/evidence",
        ],
    )
    assert code == 0, err
    report = tmp_path / ".crucible" / "sessions" / "s1" / "report.md"
    report.write_text("[claim:c1@https://example.com/evidence]\n", encoding="utf-8")
    code, payload, err = _call(
        capsys,
        [
            "eval",
            "fact-check",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--report-path",
            "report.md",
        ],
    )
    assert code == 0, err
    assert _ok(payload, "eval fact-check")["valid"] is True


def test_audit_and_promotion_gate_flags_exit_4(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    baseline = tmp_path / "baseline.json"
    candidate = tmp_path / "candidate.json"
    results = json.dumps({"cases": [{"case_id": "a", "passed": False}]})
    baseline.write_text(results, encoding="utf-8")
    candidate.write_text(results, encoding="utf-8")
    code, payload, err = _call(
        capsys,
        [
            "eval",
            "hake-gain",
            "--baseline",
            str(baseline),
            "--candidate",
            str(candidate),
            "--require-promotion",
        ],
    )
    assert code == 4
    assert payload == {}
    assert "CRUCIBLE_CONFLICT" in err

    _init(tmp_path, capsys)
    report = tmp_path / ".crucible" / "sessions" / "s1" / "report.md"
    report.write_text("[claim:missing@https://example.com/x]\n", encoding="utf-8")
    for argv in (
        [
            "claim",
            "verify-report",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--report-path",
            "report.md",
            "--fail-on-issues",
        ],
        [
            "eval",
            "fact-check",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--report-path",
            "report.md",
            "--fail-on-invalid",
        ],
    ):
        code, payload, err = _call(capsys, argv)
        assert code == 4
        assert payload == {}
        assert "CRUCIBLE_CONFLICT" in err
        assert "Traceback" not in err


def test_exec_script_timeout_maps_to_exit_3(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _init(tmp_path, capsys)
    from crucible import mcp_server

    def fake_operation(*args: Any, **kwargs: Any) -> Any:
        return mcp_server.TrialToolOutput(
            operation="exec-script", trial_id="tr-timeout", timed_out=1
        )

    monkeypatch.setattr(mcp_server, "_run_trial_operation", fake_operation)
    code, payload, err = _call(
        capsys,
        [
            "trial",
            "exec-script",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--items-path",
            "items.json",
            "--script-path",
            "script.py",
        ],
    )
    assert code == 3
    assert payload == {}
    assert "CRUCIBLE_SANDBOX_TIMEOUT" in err
    assert "Traceback" not in err


def test_blank_list_entries_are_rejected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(tmp_path, capsys)
    code, payload, err = _call(
        capsys,
        [
            "state",
            "node-add",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--node-id",
            "n1",
            "--objective",
            "research",
            "--sufficiency-criterion",
            "   ",
        ],
    )
    assert code == 2
    assert payload == {}
    assert "CRUCIBLE_SESSION_INVALID" in err
    assert "entries must not be blank" in err


def test_cli_error_paths_are_clean_and_mapped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # M5b: the session must exist before fetch reaches URL validation (an
    # unknown session fails earlier with CRUCIBLE_SESSION_INVALID).
    _init(tmp_path, capsys)
    code, payload, err = _call(
        capsys,
        ["fetch", "--root", str(tmp_path), "--session-id", "s1", "--url", "not-a-url"],
    )
    assert code == 2
    assert payload == {}
    assert "CRUCIBLE_INPUT_INVALID" in err
    assert "Traceback" not in err

    from crucible import corpus

    monkeypatch.setattr(corpus, "find_spec", lambda name: None)
    code, payload, err = _call(
        capsys,
        [
            "corpus",
            "semantic",
            "--root",
            str(tmp_path),
            "--session-id",
            "s1",
            "--query",
            "q",
            "--backend",
            "lancedb",
        ],
    )
    assert code == 6
    assert "CRUCIBLE_VECTORS_NOT_INSTALLED" in err
    assert "Traceback" not in err
