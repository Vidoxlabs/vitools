"""Tests for LanceDbVectorIndex against fake lancedb/fastembed modules.

The fakes are injected into ``sys.modules`` before the index is constructed
and mimic REAL LanceDB/fastembed semantics (no live network, no model
downloads — the no-live-network rule for tests stands):

- ``create_table`` RAISES when ``data`` is empty and ``schema`` is None
  (real LanceDB cannot infer a schema from an empty data list);
- ``create_table`` with real rows infers the schema from them (including
  the vector column dimension);
- ``table_names``/``open_table`` behave realistically;
- ``search`` returns rows with a ``_distance`` field, smallest distance
  (best) first, honoring ``where`` and ``limit``.

Honest limitation: real-LanceDB/fastembed execution remains UNVERIFIED —
the [vectors] extra is not installed in the test environment.
"""

from __future__ import annotations

import math
import re
import sys
import types
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest
from crucible import db
from crucible.corpus import SentenceRecord
from crucible.sources import SourceInput, register_sources

# --- fakes mimicking real lancedb/fastembed semantics ------------------------


class _FakeArrowTable:
    """Minimal stand-in for the pyarrow Table returned by ``to_arrow()``."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def to_pylist(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self._rows]


class _FakeLanceQuery:
    """Stand-in for the lancedb query builder (search().where().limit())."""

    def __init__(self, rows: list[dict[str, Any]], query_vector: list[float]) -> None:
        self._rows = rows
        self._query_vector = query_vector
        self._session_id: str | None = None
        self._limit: int | None = None

    def where(self, clause: str) -> _FakeLanceQuery:
        match = re.fullmatch(r"session_id = '([^']*)'", clause)
        assert match, f"unexpected where clause: {clause!r}"
        self._session_id = match.group(1)
        return self

    def limit(self, limit: int) -> _FakeLanceQuery:
        self._limit = limit
        return self

    def to_list(self) -> list[dict[str, Any]]:
        rows = [
            row
            for row in self._rows
            if self._session_id is None or row.get("session_id") == self._session_id
        ]
        scored = []
        for row in rows:
            distance = math.sqrt(
                sum(
                    (float(a) - float(b)) ** 2
                    for a, b in zip(self._query_vector, row["vector"], strict=True)
                )
            )
            scored.append((distance, row))
        scored.sort(key=lambda pair: pair[0])  # smallest distance = best, first
        limited = scored[: self._limit] if self._limit is not None else scored
        results = []
        for distance, row in limited:
            result = dict(row)
            result["_distance"] = distance
            results.append(result)
        return results


class _FakeLanceTable:
    """Stand-in for a lancedb table."""

    def __init__(self, name: str, rows: list[dict[str, Any]]) -> None:
        self.name = name
        self.rows = [dict(row) for row in rows]

    def to_arrow(self) -> _FakeArrowTable:
        return _FakeArrowTable(self.rows)

    def add(self, rows: list[dict[str, Any]]) -> None:
        self.rows.extend(dict(row) for row in rows)

    def delete(self, where: str) -> None:
        match = re.fullmatch(r"sentence_id IN \((.*)\)", where)
        assert match, f"unexpected delete clause: {where!r}"
        ids = {part.strip().strip("'") for part in match.group(1).split(",")}
        self.rows = [row for row in self.rows if row["sentence_id"] not in ids]

    def search(self, query_vector: list[float]) -> _FakeLanceQuery:
        return _FakeLanceQuery(self.rows, query_vector)


class _FakeLanceDb:
    """Stand-in for a lancedb connection, mimicking real create_table semantics."""

    def __init__(self) -> None:
        self.tables: dict[str, _FakeLanceTable] = {}
        self.create_calls: list[dict[str, Any]] = []
        self.connected_paths: list[str] = []

    def table_names(self) -> list[str]:
        return sorted(self.tables)

    def open_table(self, name: str) -> _FakeLanceTable:
        if name not in self.tables:
            raise ValueError(f"table {name!r} does not exist")
        return self.tables[name]

    def create_table(
        self,
        name: str,
        data: Sequence[dict[str, Any]] | None = None,
        schema: Any = None,
        exist_ok: bool = False,
        **kwargs: Any,
    ) -> _FakeLanceTable:
        self.create_calls.append(
            {"name": name, "data": data, "schema": schema, "exist_ok": exist_ok}
        )
        if name in self.tables:
            if exist_ok:
                return self.tables[name]
            raise ValueError(f"table {name!r} already exists")
        rows = [dict(row) for row in data] if data else []
        if not rows and schema is None:
            # REAL LanceDB semantics: a schema cannot be inferred from an
            # empty data list when no explicit schema is given.
            raise ValueError("Cannot infer schema from empty data; pass schema or non-empty data")
        table = _FakeLanceTable(name, rows)
        self.tables[name] = table
        return table


class _FakeTextEmbedding:
    """Deterministic stand-in for fastembed.TextEmbedding (no model downloads).

    Maps text to a fixed 8-dim bag-of-characters vector, so identical texts
    have L2 distance 0 and distances are exactly computable in tests.
    """

    def __init__(self, model_name: str | None = None) -> None:
        self.model_name = model_name
        self.embed_calls: list[list[str]] = []
        self.query_calls: list[str] = []

    @staticmethod
    def _vector(text: str) -> list[float]:
        vector = [0.0] * 8
        for index, char in enumerate(text):
            vector[(ord(char) + index) % 8] += 1.0
        return vector

    def embed(self, texts: Sequence[str]) -> Iterator[list[float]]:
        self.embed_calls.append(list(texts))
        return iter([self._vector(text) for text in texts])

    def query_embed(self, query: str) -> Iterator[list[float]]:
        self.query_calls.append(query)
        return iter([self._vector(query)])


def _install_fake_vector_modules(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[_FakeLanceDb, _FakeTextEmbedding]:
    """Inject fake lancedb/fastembed modules into sys.modules + pass the guard."""
    from crucible import corpus

    fake_db = _FakeLanceDb()
    embedder = _FakeTextEmbedding()

    lancedb_module = types.ModuleType("lancedb")

    def connect(path: str) -> _FakeLanceDb:
        fake_db.connected_paths.append(path)
        return fake_db

    lancedb_module.connect = connect  # type: ignore[attr-defined]

    fastembed_module = types.ModuleType("fastembed")

    def TextEmbedding(model_name: str | None = None) -> _FakeTextEmbedding:
        return embedder

    fastembed_module.TextEmbedding = TextEmbedding  # type: ignore[attr-defined]

    monkeypatch.setattr(corpus, "find_spec", lambda name: object())
    monkeypatch.setitem(sys.modules, "lancedb", lancedb_module)
    monkeypatch.setitem(sys.modules, "fastembed", fastembed_module)
    return fake_db, embedder


def _make_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, session_id: str = "s1"
) -> tuple[Any, _FakeLanceDb, _FakeTextEmbedding]:
    from crucible.corpus import LanceDbVectorIndex

    fake_db, embedder = _install_fake_vector_modules(monkeypatch)
    index = LanceDbVectorIndex(tmp_path, session_id)
    return index, fake_db, embedder


def _sentence(
    sentence_id: str,
    text: str,
    *,
    chunk_id: str = "chk-1",
    source_id: str = "src-1",
    sentence_index: int = 0,
) -> SentenceRecord:
    return SentenceRecord(
        sentence_id=sentence_id,
        chunk_id=chunk_id,
        source_id=source_id,
        chunk_index=0,
        sentence_index=sentence_index,
        text=text,
    )


# --- Finding 2: empty-table creation -----------------------------------------


def test_first_sync_creates_table_from_real_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """First sync with sentences creates the table from the real rows.

    Regression (cursor bot finding, PR #7): ``_table()`` called
    ``create_table(name, data=[], schema=None)`` up front, which real LanceDB
    rejects (no schema inferable from empty data), so the first sync failed
    before any embedding was written.
    """
    index, fake_db, embedder = _make_index(tmp_path, monkeypatch)
    sentences = [_sentence("snt-1", "aaaa"), _sentence("snt-2", "bbbb")]
    index.sync(session_id="s1", sentences=sentences)
    assert fake_db.table_names() == ["sentence_vectors"]
    table = fake_db.tables["sentence_vectors"]
    assert sorted(row["sentence_id"] for row in table.rows) == ["snt-1", "snt-2"]
    # The table was created exactly once, from REAL rows (never empty data).
    assert len(fake_db.create_calls) == 1
    call = fake_db.create_calls[0]
    assert call["name"] == "sentence_vectors"
    assert call["data"]
    assert sorted(row["sentence_id"] for row in call["data"]) == ["snt-1", "snt-2"]
    assert call["schema"] is None  # schema inferred from the rows
    # Every row carries a vector column (dimension inferred from the rows).
    assert all(len(row["vector"]) == 8 for row in table.rows)
    # Exactly the missing sentences were embedded, in sorted sentence_id order.
    assert embedder.embed_calls == [["aaaa", "bbbb"]]


def test_sync_with_zero_sentences_creates_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Sync with no missing sentences on a fresh index is a no-op."""
    index, fake_db, embedder = _make_index(tmp_path, monkeypatch)
    index.sync(session_id="s1", sentences=[])
    assert fake_db.table_names() == []
    assert fake_db.create_calls == []
    assert embedder.embed_calls == []


def test_search_on_never_synced_index_returns_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Search before any sync returns [] instead of raising (no table yet)."""
    index, fake_db, embedder = _make_index(tmp_path, monkeypatch)
    assert index.search(session_id="s1", query="aaaa", limit=10) == []
    assert fake_db.table_names() == []
    assert embedder.query_calls == []  # no query embedding without a table


def test_second_sync_adds_only_missing_and_drops_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Existing behavior pinned: second sync opens the table, adds missing only."""
    index, fake_db, embedder = _make_index(tmp_path, monkeypatch)
    index.sync(
        session_id="s1",
        sentences=[_sentence("snt-1", "aaaa"), _sentence("snt-2", "bbbb")],
    )
    assert len(fake_db.create_calls) == 1
    # Second sync: snt-2 kept, snt-3 added, snt-1 dropped as stale.
    index.sync(
        session_id="s1",
        sentences=[_sentence("snt-2", "bbbb"), _sentence("snt-3", "cccc")],
    )
    assert len(fake_db.create_calls) == 1  # the existing table was opened, not recreated
    assert embedder.embed_calls[-1] == ["cccc"]  # only the missing sentence embedded
    table = fake_db.tables["sentence_vectors"]
    assert sorted(row["sentence_id"] for row in table.rows) == ["snt-2", "snt-3"]
    # Third sync: snt-2 becomes stale and is deleted; nothing new embedded.
    index.sync(session_id="s1", sentences=[_sentence("snt-3", "cccc")])
    assert [row["sentence_id"] for row in table.rows] == ["snt-3"]
    # Fourth sync: identical sentence set -> complete no-op.
    embed_calls_before = len(embedder.embed_calls)
    index.sync(session_id="s1", sentences=[_sentence("snt-3", "cccc")])
    assert len(embedder.embed_calls) == embed_calls_before
    assert [row["sentence_id"] for row in table.rows] == ["snt-3"]


def test_search_returns_negated_l2_best_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Search scores are negated L2 distances (higher = better), best first."""
    index, _fake_db, _ = _make_index(tmp_path, monkeypatch)
    index.sync(
        session_id="s1",
        sentences=[_sentence("snt-1", "aaaa"), _sentence("snt-2", "bbbb")],
    )
    hits = index.search(session_id="s1", query="aaaa", limit=10)
    assert [hit.sentence_id for hit in hits] == ["snt-1", "snt-2"]
    # Identical text -> identical vector -> distance 0 -> negated score -0.0.
    assert hits[0].score == 0.0
    assert hits[0].chunk_id == "chk-1"
    assert hits[0].source_id == "src-1"
    # "bbbb" differs from the "aaaa" query vector -> strictly negative score.
    assert hits[1].score < 0
    expected_distance = math.sqrt(
        sum(
            (a - b) ** 2
            for a, b in zip(
                _FakeTextEmbedding._vector("aaaa"),
                _FakeTextEmbedding._vector("bbbb"),
                strict=True,
            )
        )
    )
    assert hits[1].score == pytest.approx(-expected_distance)
    # The limit is honored.
    assert len(index.search(session_id="s1", query="aaaa", limit=1)) == 1


def test_sync_rejects_a_foreign_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Existing behavior pinned: the index is bound to its construction session."""
    from crucible.errors import CrucibleError

    index, _, _ = _make_index(tmp_path, monkeypatch)
    with pytest.raises(CrucibleError) as excinfo:
        index.sync(session_id="s2", sentences=[])
    assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
    with pytest.raises(CrucibleError) as excinfo:
        index.search(session_id="s2", query="aaaa", limit=10)
    assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"


# --- end-to-end: semantic_search over the real LanceDbVectorIndex -------------


def test_semantic_search_end_to_end_with_fake_lancedb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """backend='lancedb' with no injected index: real LanceDbVectorIndex + fakes.

    Covers BOTH PR #7 findings end-to-end: pre-fix the first sync raised on
    the empty create_table (finding 2), and even with that fixed the > 0
    score filter dropped every negated-L2 hit (finding 1).
    """
    from crucible.corpus import index_source_text, semantic_search

    _install_fake_vector_modules(monkeypatch)
    conn = db.connect_session(tmp_path, "s1")
    try:
        source_id = register_sources(
            conn,
            tmp_path,
            "s1",
            [SourceInput(key="https://a.example/x", url="https://a.example/x")],
        )[0]
        index_source_text(conn, "s1", source_id, "the cat sat on the mat. the dog barked.")
        result = semantic_search(conn, tmp_path, "s1", "cat", backend="lancedb")
        assert result.backend == "lancedb"
        assert result.hits  # never empty once sentences exist
        # Scores stay negated L2 (higher = better, always <= 0).
        assert all(hit.score <= 0 for hit in result.hits)
        assert all(clue.score <= 0 for hit in result.hits for clue in hit.clues)
        # Hits are ordered best first and grouped by parent chunk.
        assert [hit.score for hit in result.hits] == sorted(
            (hit.score for hit in result.hits), reverse=True
        )
        assert all(hit.source_id == source_id for hit in result.hits)
    finally:
        conn.close()
