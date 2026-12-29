"""Zero-network booby-trap tests (M2+M3 process rule).

Monkeypatches the socket layer to raise on ANY real network attempt, then
runs the full M2 flows (search, fetch waterfall, snowball, yt-md ingest)
and the M3 corpus flows (index, keyword_search, semantic_search over both
the TF-IDF fallback and a fake VectorIndex, chunk_read, the lancedb guard)
over httpx.MockTransport fakes — all must succeed, proving the modules
perform zero real network I/O when transports are injected. A negative
control proves the trap actually traps (a real httpx GET raises), so the
suite cannot pass vacuously. The unconfigured auto-provider path must fail
with a clean domain error before any HTTP.
"""

from __future__ import annotations

import json
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml
from crucible import db
from crucible.enrich import ingest_yt_note, snowball
from crucible.errors import CrucibleError
from crucible.fetch import fetch_url
from crucible.search import search
from crucible.security import sha256_hex

FIXED_NOW = "2026-12-28T12:00:00.000000+00:00"


def _now() -> str:
    return FIXED_NOW


@pytest.fixture()
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Raise on any real socket activity (connect, DNS, create_connection)."""

    def blocked(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("REAL NETWORK I/O ATTEMPTED during an offline test")

    monkeypatch.setattr(socket, "create_connection", blocked)
    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket.socket, "connect_ex", blocked)


def test_booby_trap_negative_control(no_network: None) -> None:
    """The trap actually traps: a real httpx GET raises AssertionError."""
    with pytest.raises(AssertionError, match="REAL NETWORK I/O"):
        httpx.Client(timeout=5.0).get("http://127.0.0.1:9/unreachable")


def test_unconfigured_auto_search_fails_before_any_http(tmp_path: Path, no_network: None) -> None:
    conn = db.connect_session(tmp_path, "s1")
    try:
        with pytest.raises(CrucibleError) as excinfo:
            search(conn, tmp_path, "s1", ["anything"], env={}, now=_now)
        assert excinfo.value.code == "CRUCIBLE_PROVIDER_NOT_CONFIGURED"
    finally:
        conn.close()


def test_full_search_flow_over_fake_transport_is_offline(tmp_path: Path, no_network: None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [{"url": "https://arxiv.org/abs/1", "title": "T", "highlights": ["h"]}]
            },
        )

    conn = db.connect_session(tmp_path, "s1")
    try:
        result = search(
            conn,
            tmp_path,
            "s1",
            ["offline query"],
            env={"EXA_API_KEY": "fake-key"},
            transport=httpx.MockTransport(handler),
            now=_now,
        )
        assert result.provider == "exa"
        assert len(result.source_ids) == 1
    finally:
        conn.close()


def test_full_fetch_waterfall_over_fake_transport_is_offline(
    tmp_path: Path, no_network: None
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "r.jina.ai" in str(request.url):
            return httpx.Response(200, text="verify you are human")  # challenge
        if "api.firecrawl.dev" in str(request.url):
            return httpx.Response(
                200, json={"success": True, "data": {"markdown": "# Doc\n\nbody"}}
            )
        return httpx.Response(500)

    conn = db.connect_session(tmp_path, "s1")
    try:
        result = fetch_url(
            conn,
            tmp_path,
            "s1",
            "https://example.com/page",
            env={"FIRECRAWL_API_KEY": "fake-key"},
            transport=httpx.MockTransport(handler),
            now=_now,
        )
        assert result.tier == "firecrawl"
        assert [a.outcome for a in result.attempts] == ["challenge", "ok"]
    finally:
        conn.close()


def test_full_snowball_over_fake_transport_is_offline(tmp_path: Path, no_network: None) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        params = dict(request.url.params)
        if path.startswith("/works/") and params.get("select") == "id":
            return httpx.Response(200, json={"id": "https://openalex.org/W1"})
        if path.startswith("/works/") and params.get("select") == "referenced_works":
            return httpx.Response(200, json={"referenced_works": []})
        if path == "/works":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "id": "https://openalex.org/W2",
                            "doi": "https://doi.org/10.1/w2",
                            "title": "Work Two",
                            "publication_year": 2024,
                            "cited_by_count": 3,
                        }
                    ]
                },
            )
        return httpx.Response(404, json={})

    conn = db.connect_session(tmp_path, "s1")
    try:
        result = snowball(
            conn,
            tmp_path,
            "s1",
            "10.1234/seed",
            env={},
            transport=httpx.MockTransport(handler),
            now=_now,
            max_rounds=1,
        )
        assert result.provider == "openalex"
        assert len(result.source_ids) >= 1
    finally:
        conn.close()


def test_yt_ingest_is_pure_filesystem(tmp_path: Path, no_network: None) -> None:
    conn = db.connect_session(tmp_path, "s1")
    try:
        layout = db.session_dir(tmp_path, "s1")
        body = (
            "\n<!-- UNTRUSTED_EXTERNAL_TRANSCRIPT BEGIN -->\n\n# T\n\n"
            "[00:00:00] hello\n\n<!-- UNTRUSTED_EXTERNAL_TRANSCRIPT END -->\n"
        )
        frontmatter = {
            "schema_version": "1.0",
            "video_id": "dQw4w9WgXcQ",
            "source_url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
            "title": "T",
            "sha256": sha256_hex(body),
        }
        yaml_text = yaml.safe_dump(frontmatter, sort_keys=False)
        (layout / "note.md").write_text(
            f"---\n{yaml_text}---\n{body}", encoding="utf-8", newline="\n"
        )
        result = ingest_yt_note(conn, tmp_path, "s1", "note.md", now=_now)
        assert result.video_id == "dQw4w9WgXcQ"
        row = conn.execute("SELECT modality FROM sources").fetchone()
        assert str(row[0]) == "youtube"
    finally:
        conn.close()


def test_provider_errors_never_echo_credentials(tmp_path: Path, no_network: None) -> None:
    """Failing providers raise errors that never contain the key value."""

    def failing(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    conn = db.connect_session(tmp_path, "s1")
    try:
        with pytest.raises(CrucibleError) as excinfo:
            search(
                conn,
                tmp_path,
                "s1",
                ["q"],
                env={"EXA_API_KEY": "fake-secret-value"},
                transport=httpx.MockTransport(failing),
                now=_now,
            )
        assert excinfo.value.code == "CRUCIBLE_PROVIDER_ERROR"
        assert "fake-secret-value" not in str(excinfo.value)
        assert "fake-secret-value" not in excinfo.value.remediation
        # Fetch tier outcomes likewise never echo the Jina key.
        with pytest.raises(CrucibleError) as excinfo:
            fetch_url(
                conn,
                tmp_path,
                "s1",
                "https://example.com/x",
                env={"JINA_API_KEY": "fake-secret-value"},
                transport=httpx.MockTransport(failing),
                now=_now,
            )
        assert excinfo.value.code == "CRUCIBLE_FETCH_FAILED"
        assert "fake-secret-value" not in str(excinfo.value)
        details = [
            str(row[0]) for row in conn.execute("SELECT detail FROM fetch_attempts").fetchall()
        ]
        assert all("fake-secret-value" not in detail for detail in details)
    finally:
        conn.close()


def test_serp_and_fetched_files_contain_no_credentials(tmp_path: Path, no_network: None) -> None:
    """Files written to the corpus never contain credential values."""

    def handler(request: httpx.Request) -> httpx.Response:
        if "r.jina.ai" in str(request.url):
            return httpx.Response(200, text="# Page\n\nbody")
        return httpx.Response(
            200,
            json={"results": [{"url": "https://a.example/x", "title": "T"}]},
        )

    conn = db.connect_session(tmp_path, "s1")
    try:
        search(
            conn,
            tmp_path,
            "s1",
            ["file hygiene query"],
            env={"EXA_API_KEY": "fake-secret-value"},
            transport=httpx.MockTransport(handler),
            now=_now,
        )
        fetch_url(
            conn,
            tmp_path,
            "s1",
            "https://example.com/page",
            env={"JINA_API_KEY": "fake-secret-value"},
            transport=httpx.MockTransport(handler),
            now=_now,
        )
    finally:
        conn.close()
    layout = db.session_dir(tmp_path, "s1")
    for path in layout.rglob("*"):
        if path.is_file() and path.suffix in (".json", ".md"):
            content = path.read_text(encoding="utf-8")
            assert "fake-secret-value" not in content, path
            if path.suffix == ".json":
                json.loads(content)  # still valid JSON


# --- M3: the corpus operations perform zero real network I/O -------------------


def test_corpus_operations_are_offline(tmp_path: Path, no_network: None) -> None:
    """index/keyword/semantic(tfidf + fake lancedb)/chunk_read: zero network."""
    from crucible.corpus import (
        SqliteCorpusIndexer,
        chunk_id_for,
        chunk_read,
        index_source_text,
        keyword_search,
        semantic_search,
    )
    from crucible.sources import SourceInput, register_sources
    from test_crucible_corpus import FakeVectorIndex

    conn = db.connect_session(tmp_path, "s1")
    try:
        source_id = register_sources(
            conn,
            tmp_path,
            "s1",
            [SourceInput(key="https://a.example/x", url="https://a.example/x")],
        )[0]
        index_source_text(conn, "s1", source_id, "def foo_bar() returns HTTP 429. the cat sat.")
        assert keyword_search(conn, "s1", "foo_bar()")
        tfidf = semantic_search(conn, tmp_path, "s1", "cat sat")
        assert tfidf.hits
        lancedb = semantic_search(
            conn, tmp_path, "s1", "cat", backend="lancedb", vector_index=FakeVectorIndex()
        )
        assert lancedb.hits
        read = chunk_read(conn, "s1", chunk_id_for(source_id, 0), agent_id="agent-1")
        assert read.chunk.text
        # The indexer path (file read + chunk) is pure filesystem too.
        layout = db.session_dir(tmp_path, "s1")
        fetched = layout / "corpus" / "fetched"
        fetched.mkdir(parents=True, exist_ok=True)
        (fetched / f"{source_id}.md").write_text("raw body text.", encoding="utf-8")
        register_sources(
            conn,
            tmp_path,
            "s1",
            [
                SourceInput(
                    key="https://a.example/x",
                    url="https://a.example/x",
                    local_path=f"corpus/fetched/{source_id}.md",
                    sha256="x",
                )
            ],
            update_content=True,
        )
        SqliteCorpusIndexer(conn, tmp_path).index_source(
            session_id="s1",
            source_id=source_id,
            local_path=f"corpus/fetched/{source_id}.md",
            sha256="x",
        )
    finally:
        conn.close()


def test_lancedb_guard_fires_offline_before_any_network(tmp_path: Path, no_network: None) -> None:
    """backend='lancedb' without the extra fails fast under the socket trap."""
    from crucible.corpus import semantic_search
    from crucible.errors import MissingPrerequisiteError

    conn = db.connect_session(tmp_path, "s1")
    try:
        with pytest.raises(MissingPrerequisiteError) as excinfo:
            semantic_search(conn, tmp_path, "s1", "anything", backend="lancedb")
        assert excinfo.value.code == "CRUCIBLE_VECTORS_NOT_INSTALLED"
        assert excinfo.value.exit_code == 6
    finally:
        conn.close()
