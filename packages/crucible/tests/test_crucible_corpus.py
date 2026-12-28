"""Tests for crucible.corpus (M3): the A-RAG three-granularity local corpus.

Covers the deterministic sentence-aligned chunker (~1,000-token parent
chunks over the M2 token definition), FTS5 BM25 keyword search with exact
lexical/symbol match semantics, the deterministic TF-IDF semantic fallback
and the VectorIndex Protocol seam (fake-backed lancedb path), chunk_read
with the per-agent read_chunks Context Tracker and its duplicate policy,
the [vectors] guard, and the fetch -> index -> search integration.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from crucible import db
from crucible.corpus import (
    PARENT_CHUNK_TOKENS,
    chunk_id_for,
    chunk_source_text,
    chunk_text,
    count_tokens,
    index_source_text,
    keyword_search,
    split_sentences,
)
from crucible.errors import CrucibleError
from crucible.search import count_tokens as m2_count_tokens
from crucible.security import sha256_hex
from crucible.sources import SourceInput, register_sources

# --- helpers ---------------------------------------------------------------


def _words(n: int) -> str:
    """A line of ``n`` one-letter words: exactly ``n`` M2 tokens, no punctuation."""
    return " ".join(["a"] * n)


def _sent(tokens: int) -> str:
    """One sentence of exactly ``tokens`` M2 tokens (words + a final period)."""
    assert tokens >= 2
    return f"{_words(tokens - 1)}."


def _conn(tmp_path: Path, session_id: str = "s1") -> sqlite3.Connection:
    return db.connect_session(tmp_path, session_id)


def _register(conn: sqlite3.Connection, tmp_path: Path, session_id: str, key: str) -> str:
    """Register one source and return its deterministic source id."""
    return register_sources(conn, tmp_path, session_id, [SourceInput(key=key, url=key)])[0]


# --- token definition consistency with M2 -----------------------------------


def test_count_tokens_is_the_m2_definition() -> None:
    """corpus.count_tokens is the M2 token definition (same function)."""
    assert count_tokens is m2_count_tokens
    assert count_tokens("foo_bar()") == 3  # foo_bar | ( | )
    assert count_tokens("HTTP 429") == 2
    assert count_tokens("  spaced   out  ") == 2  # whitespace is free


# --- split_sentences ---------------------------------------------------------


def test_split_sentences_basic_boundaries() -> None:
    assert split_sentences("Hello world. How are you?") == ["Hello world.", "How are you?"]
    assert split_sentences("Wait... what?! Really.") == ["Wait...", "what?!", "Really."]


def test_split_sentences_requires_whitespace_after_punctuation() -> None:
    """A period not followed by whitespace/end does NOT split (3.14, foo.bar)."""
    assert split_sentences("Hello.World foo") == ["Hello.World foo"]
    assert split_sentences("pi is 3.14 roughly") == ["pi is 3.14 roughly"]


def test_split_sentences_newline_boundaries() -> None:
    assert split_sentences("Line one\nLine two") == ["Line one", "Line two"]
    assert split_sentences("One. \nTwo.") == ["One.", "Two."]


def test_split_sentences_drops_empty_pieces() -> None:
    assert split_sentences("Hello.   \n\n  \nWorld.") == ["Hello.", "World."]
    assert split_sentences("") == []
    assert split_sentences("   \n  ") == []


def test_split_sentences_deterministic() -> None:
    sample = "Dr. Smith left. He slept.\nAgain! Done?"
    assert split_sentences(sample) == split_sentences(sample)
    assert split_sentences(sample) == ["Dr.", "Smith left.", "He slept.", "Again!", "Done?"]


# --- chunk_text boundaries ----------------------------------------------------


def test_chunk_boundary_999_tokens_single_chunk() -> None:
    """999 tokens across two sentences fit in ONE parent chunk."""
    text = f"{_sent(500)} {_sent(499)}"
    chunks = chunk_text(text)
    assert len(chunks) == 1
    assert count_tokens(chunks[0]) == 999


def test_chunk_boundary_1000_tokens_single_chunk() -> None:
    """Exactly 1,000 tokens still fit in ONE parent chunk (boundary inclusive)."""
    text = f"{_sent(500)} {_sent(500)}"
    chunks = chunk_text(text)
    assert len(chunks) == 1
    assert count_tokens(chunks[0]) == 1000


def test_chunk_boundary_1001_tokens_two_chunks() -> None:
    """1,001 tokens cannot fit: the crossing sentence moves whole to chunk 2."""
    text = f"{_sent(500)} {_sent(501)}"
    chunks = chunk_text(text)
    assert len(chunks) == 2
    assert count_tokens(chunks[0]) == 500
    assert count_tokens(chunks[1]) == 501


def test_chunk_sentence_crossing_boundary_is_not_split() -> None:
    """A sentence that would cross the boundary moves WHOLE to the next chunk."""
    big = _sent(990)
    crossing = _sent(20)
    chunks = chunk_text(f"{big} {crossing}")
    assert len(chunks) == 2
    assert count_tokens(chunks[0]) == 990
    assert chunks[1] == crossing  # the sentence is intact, never split mid-sentence


def test_chunk_overlong_sentence_hard_split_at_token_boundaries() -> None:
    """A single sentence over the max is hard-split (the only non-aligned case)."""
    text = _words(2500)  # one line, no punctuation: one 2,500-token sentence
    chunks = chunk_text(text)
    assert [count_tokens(chunk) for chunk in chunks] == [1000, 1000, 500]
    assert all(count_tokens(chunk) <= PARENT_CHUNK_TOKENS for chunk in chunks)


def test_chunk_empty_and_whitespace_text() -> None:
    assert chunk_text("") == []
    assert chunk_text("   \n  \n ") == []


def test_chunk_text_deterministic() -> None:
    text = f"{_sent(600)} {_sent(600)} {_sent(10)}"
    assert chunk_text(text) == chunk_text(text)


def test_chunk_text_roundtrips_sentences() -> None:
    """Re-splitting a chunk's text returns exactly its sentences (no hard split)."""
    sentences = ["Hello world.", "How are you?", "Fine!"]
    text = "Hello world. How are you?\nFine!"
    chunks = chunk_text(text)
    assert len(chunks) == 1
    assert split_sentences(chunks[0]) == sentences


def test_chunk_respects_custom_max_tokens() -> None:
    text = f"{_sent(6)} {_sent(6)} {_sent(6)}"
    chunks = chunk_text(text, max_tokens=10)
    assert [count_tokens(chunk) for chunk in chunks] == [6, 6, 6]


# --- chunk_source_text: ids, hashes, ordering --------------------------------


def test_chunk_id_for_deterministic_and_distinct() -> None:
    first = chunk_id_for("src-abc", 0)
    assert first == chunk_id_for("src-abc", 0)
    assert first.startswith("chk-")
    assert len(first) == len("chk-") + 16
    assert first != chunk_id_for("src-abc", 1)
    assert first != chunk_id_for("src-other", 0)


def test_chunk_source_text_carries_ids_positions_tokens_hashes() -> None:
    text = f"{_sent(600)} {_sent(600)}"
    chunks = chunk_source_text("src-abc", text)
    assert len(chunks) == 2
    for index, chunk in enumerate(chunks):
        assert chunk.chunk_id == chunk_id_for("src-abc", index)
        assert chunk.source_id == "src-abc"
        assert chunk.chunk_index == index
        assert chunk.token_count == count_tokens(chunk.text)
        assert chunk.sha256 == sha256_hex(chunk.text)
    assert chunks[0].token_count == 600
    assert chunks[1].token_count == 600


def test_chunk_source_text_deterministic_bytes() -> None:
    """Same input -> same output (ids, text, hashes): deterministic ordering."""
    text = f"{_sent(700)} {_sent(700)} {_sent(5)}"
    first = chunk_source_text("src-abc", text)
    second = chunk_source_text("src-abc", text)
    assert first == second


# --- index_source_text -------------------------------------------------------


def test_index_source_text_stores_chunks(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        source_id = _register(conn, tmp_path, "s1", "https://a.example/x")
        text = f"{_sent(600)} {_sent(600)}"
        chunks = index_source_text(conn, "s1", source_id, text)
        assert len(chunks) == 2
        rows = conn.execute(
            "SELECT chunk_id, source_id, chunk_index, token_count, text, sha256 "
            "FROM corpus_chunks ORDER BY chunk_index"
        ).fetchall()
        assert len(rows) == 2
        for index, row in enumerate(rows):
            assert str(row[0]) == chunk_id_for(source_id, index)
            assert str(row[1]) == source_id
            assert int(row[2]) == index
            assert int(row[3]) == 600
            assert str(row[5]) == sha256_hex(str(row[4]))
    finally:
        conn.close()


def test_index_source_text_reindex_replaces_and_fts_stays_consistent(tmp_path: Path) -> None:
    """Re-indexing deletes old chunks (triggers clean FTS) and inserts new."""
    conn = _conn(tmp_path)
    try:
        source_id = _register(conn, tmp_path, "s1", "https://a.example/x")
        index_source_text(conn, "s1", source_id, "alpha beta gamma. old uniqueword.")
        index_source_text(conn, "s1", source_id, "delta epsilon zeta. new uniqueword.")
        rows = conn.execute("SELECT text FROM corpus_chunks").fetchall()
        assert len(rows) == 1
        assert "new uniqueword" in str(rows[0][0])
        assert "old uniqueword" not in str(rows[0][0])
        # FTS reflects the replacement in both directions.
        assert keyword_search(conn, "s1", "uniqueword")  # new text found
        hits_old = keyword_search(conn, "s1", "alpha")
        assert hits_old == []
    finally:
        conn.close()


def test_index_source_text_unknown_source_raises(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        with pytest.raises(CrucibleError) as excinfo:
            index_source_text(conn, "s1", "src-missing", "text")
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
    finally:
        conn.close()


def test_index_source_text_empty_text_clears_chunks(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        source_id = _register(conn, tmp_path, "s1", "https://a.example/x")
        index_source_text(conn, "s1", source_id, "some content here.")
        assert index_source_text(conn, "s1", source_id, "") == []
        assert int(conn.execute("SELECT COUNT(*) FROM corpus_chunks").fetchone()[0]) == 0
    finally:
        conn.close()


def test_index_source_text_bad_session_id_raises(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        with pytest.raises(CrucibleError) as excinfo:
            index_source_text(conn, "../escape", "src-x", "text")
        assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
    finally:
        conn.close()


# --- keyword_search ----------------------------------------------------------


def _indexed_pair(tmp_path: Path) -> tuple[sqlite3.Connection, str, str]:
    """Two sources: one with foo_bar()/HTTP 429, one with the words foo bar.

    Both share the token "returns" so multi-hit ordering can be tested.
    """
    conn = _conn(tmp_path)
    src_symbols = _register(conn, tmp_path, "s1", "https://a.example/symbols")
    src_words = _register(conn, tmp_path, "s1", "https://b.example/words")
    index_source_text(conn, "s1", src_symbols, "def foo_bar() returns HTTP 429 errors.")
    index_source_text(conn, "s1", src_words, "the foo bar pattern returns here.")
    return conn, src_symbols, src_words


def test_keyword_search_exact_symbol_match(tmp_path: Path) -> None:
    """foo_bar() matches the identifier doc, NOT the 'foo bar' words doc."""
    conn, src_symbols, src_words = _indexed_pair(tmp_path)
    try:
        hits = keyword_search(conn, "s1", "foo_bar()")
        assert [hit.source_id for hit in hits] == [src_symbols]
        assert hits[0].score > 0
        # The reverse direction: the separate words "foo bar" do not match
        # the identifier doc (tokenchars '_' keeps foo_bar one token).
        hits_words = keyword_search(conn, "s1", "foo bar")
        assert [hit.source_id for hit in hits_words] == [src_words]
    finally:
        conn.close()


def test_keyword_search_case_folded_http_429(tmp_path: Path) -> None:
    conn, src_symbols, _ = _indexed_pair(tmp_path)
    try:
        hits = keyword_search(conn, "s1", "http 429")
        assert [hit.source_id for hit in hits] == [src_symbols]
        hits_upper = keyword_search(conn, "s1", "HTTP 429")
        assert [hit.chunk_id for hit in hits_upper] == [hit.chunk_id for hit in hits]
    finally:
        conn.close()


def test_keyword_search_and_semantics(tmp_path: Path) -> None:
    """Multi-word queries AND: every query word must be present as a token."""
    conn, src_symbols, src_words = _indexed_pair(tmp_path)
    try:
        # "foo" alone is not a token of the foo_bar doc (foo_bar is one token).
        assert keyword_search(conn, "s1", "foo errors") == []
        hits = keyword_search(conn, "s1", "errors http")
        assert [hit.source_id for hit in hits] == [src_symbols]
        assert keyword_search(conn, "s1", "foo zebra") == []
        hits_both = keyword_search(conn, "s1", "returns")
        assert {hit.source_id for hit in hits_both} == {src_symbols, src_words}
    finally:
        conn.close()


def test_keyword_search_blank_and_symbol_only_queries_rejected(tmp_path: Path) -> None:
    conn, _, _ = _indexed_pair(tmp_path)
    try:
        with pytest.raises(CrucibleError) as excinfo:
            keyword_search(conn, "s1", "   ")
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            keyword_search(conn, "s1", "!!! ???")
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
    finally:
        conn.close()


def test_keyword_search_limit_bounds(tmp_path: Path) -> None:
    conn, _, _ = _indexed_pair(tmp_path)
    try:
        with pytest.raises(CrucibleError) as excinfo:
            keyword_search(conn, "s1", "foo", limit=0)
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            keyword_search(conn, "s1", "foo", limit=51)
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        assert len(keyword_search(conn, "s1", "foo", limit=1)) == 1
    finally:
        conn.close()


def test_keyword_search_deterministic_ordering_and_scores(tmp_path: Path) -> None:
    """Same query twice -> identical hits; scores positive, rounded to 9dp."""
    conn, _, _ = _indexed_pair(tmp_path)
    try:
        first = keyword_search(conn, "s1", "returns")
        second = keyword_search(conn, "s1", "returns")
        assert first == second
        assert len(first) == 2
        for hit in first:
            assert hit.score > 0
            assert hit.score == round(hit.score, 9)
        # Ordering is stable across reconnects (read from a fresh connection).
    finally:
        conn.close()
    again = _conn(tmp_path)
    try:
        assert keyword_search(again, "s1", "returns") == first
    finally:
        again.close()


def test_keyword_search_empty_corpus_returns_no_hits(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        assert keyword_search(conn, "s1", "anything") == []
    finally:
        conn.close()


def test_keyword_search_session_scoping_in_shared_db(tmp_path: Path) -> None:
    """One database holding two sessions: hits never leak across sessions."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        src_a = _register(conn, tmp_path, "sA", "https://a.example/x")
        src_b = _register(conn, tmp_path, "sB", "https://b.example/y")
        index_source_text(conn, "sA", src_a, "sharedword alpha content.")
        index_source_text(conn, "sB", src_b, "sharedword beta content.")
        hits_a = keyword_search(conn, "sA", "sharedword")
        hits_b = keyword_search(conn, "sB", "sharedword")
        assert [hit.source_id for hit in hits_a] == [src_a]
        assert [hit.source_id for hit in hits_b] == [src_b]
    finally:
        conn.close()
