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
from collections.abc import Sequence
from pathlib import Path

import pytest
from crucible import db, state
from crucible.corpus import (
    PARENT_CHUNK_TOKENS,
    SentenceRecord,
    VectorHit,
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
        # M5b: both sessions are initialized explicitly (no auto-provision).
        state.init_session(conn, tmp_path, "sA")
        state.init_session(conn, tmp_path, "sB")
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


# --- sentence derivation + TF-IDF (pure, hand-computed) -----------------------


def _sentence(chunk_id: str, source_id: str, index: int, text: str) -> SentenceRecord:
    from crucible.corpus import SentenceRecord, sentence_id_for

    return SentenceRecord(
        sentence_id=sentence_id_for(chunk_id, index),
        chunk_id=chunk_id,
        source_id=source_id,
        chunk_index=0,
        sentence_index=index,
        text=text,
    )


def test_sentence_id_for_deterministic() -> None:
    from crucible.corpus import sentence_id_for

    first = sentence_id_for("chk-abc", 0)
    assert first == sentence_id_for("chk-abc", 0)
    assert first.startswith("snt-")
    assert first != sentence_id_for("chk-abc", 1)
    assert first != sentence_id_for("chk-other", 0)


def test_derive_sentences_from_chunks_deterministic() -> None:
    """Sentences are derived from stored chunk text, in stable order."""
    from crucible.corpus import derive_sentences

    chunks = chunk_source_text("src-abc", "Hello world. How are you?\nFine!")
    sentences = derive_sentences(chunks)
    assert [s.text for s in sentences] == ["Hello world.", "How are you?", "Fine!"]
    assert [s.sentence_index for s in sentences] == [0, 1, 2]
    assert all(s.chunk_id == chunks[0].chunk_id for s in sentences)
    assert derive_sentences(chunks) == sentences


def test_tfidf_hand_computed_cosine() -> None:
    """TF-IDF matches a hand-computed cosine (stdlib math, deterministic)."""
    import math

    from crucible.corpus import tfidf_scores

    s1 = _sentence("chk-1", "src-1", 0, "cat cat dog")
    s2 = _sentence("chk-2", "src-2", 0, "dog bird")
    sentences = [s1, s2]
    # Corpus: N=2; df(cat)=1, df(dog)=2, df(bird)=1.
    idf_cat = math.log(3 / 2) + 1.0
    # Query "cat": single term -> normalized query vector {cat: 1.0}.
    # s1: tf(cat)=2/3, tf(dog)=1/3; idf(dog)=ln(3/3)+1=1.
    w_cat = (2 / 3) * idf_cat
    w_dog = 1 / 3
    norm_s1 = math.sqrt(w_cat * w_cat + w_dog * w_dog)
    expected_s1 = round(w_cat / norm_s1, 6)
    scored = tfidf_scores("cat", sentences)
    assert [s.sentence_id for s, _ in scored] == [s1.sentence_id]
    assert scored[0][1] == expected_s1
    # Query "dog" scores BOTH sentences; ordering matches hand computation.
    idf_bird = math.log(3 / 2) + 1.0
    norm_s2 = math.sqrt((0.5**2) + ((0.5 * idf_bird) ** 2))
    expected_s1_dog = round((1 / 3) / norm_s1, 6)
    expected_s2_dog = round(0.5 / norm_s2, 6)
    scored_dog = tfidf_scores("dog", sentences)
    assert {s.sentence_id for s, _ in scored_dog} == {s1.sentence_id, s2.sentence_id}
    by_id = {s.sentence_id: score for s, score in scored_dog}
    assert by_id[s1.sentence_id] == expected_s1_dog
    assert by_id[s2.sentence_id] == expected_s2_dog
    expected_order = sorted(
        [s1.sentence_id, s2.sentence_id],
        key=lambda sid: (-by_id[sid], sid),
    )
    assert [s.sentence_id for s, _ in scored_dog] == expected_order


def test_tfidf_unknown_query_terms_and_empty_inputs() -> None:
    from crucible.corpus import tfidf_scores

    s1 = _sentence("chk-1", "src-1", 0, "cat dog")
    assert tfidf_scores("zebra", [s1]) == []  # no corpus terms -> no hits
    assert tfidf_scores("cat", []) == []
    assert tfidf_scores("", [s1]) == []


def test_tfidf_deterministic_exact_repeat() -> None:
    from crucible.corpus import tfidf_scores

    sentences = [
        _sentence("chk-1", "src-1", 0, "the cat sat on the mat"),
        _sentence("chk-2", "src-2", 0, "the dog sat on the log"),
        _sentence("chk-3", "src-3", 0, "quantum chromodynamics"),
    ]
    assert tfidf_scores("sat", sentences) == tfidf_scores("sat", sentences)


# --- semantic_search: TF-IDF backend -------------------------------------------


def _two_topics(tmp_path: Path) -> tuple[sqlite3.Connection, str, str]:
    conn = _conn(tmp_path)
    src_cats = _register(conn, tmp_path, "s1", "https://a.example/cats")
    src_quantum = _register(conn, tmp_path, "s1", "https://b.example/quantum")
    index_source_text(conn, "s1", src_cats, "the cat sat on the mat. the cat slept.")
    index_source_text(conn, "s1", src_quantum, "quantum chromodynamics lattice theory.")
    return conn, src_cats, src_quantum


def test_semantic_search_tfidf_ranks_topical_chunk_first(tmp_path: Path) -> None:
    from crucible.corpus import semantic_search

    conn, src_cats, src_quantum = _two_topics(tmp_path)
    try:
        result = semantic_search(conn, tmp_path, "s1", "cat sat mat")
        assert result.backend == "tfidf"
        assert result.query == "cat sat mat"
        assert result.hits
        assert result.hits[0].source_id == src_cats
        assert all(hit.source_id != src_quantum for hit in result.hits)
        top = result.hits[0]
        assert 0 < top.score <= 1
        assert top.score == round(top.score, 6)
        assert top.clues
        for clue in top.clues:
            assert 0 < clue.score <= 1
            assert clue.score == round(clue.score, 6)
    finally:
        conn.close()


def test_semantic_search_tfidf_groups_clues_by_parent_chunk(tmp_path: Path) -> None:
    """One chunk with two matching sentences -> ONE hit with TWO clues."""
    from crucible.corpus import semantic_search

    conn = _conn(tmp_path)
    try:
        src = _register(conn, tmp_path, "s1", "https://a.example/x")
        index_source_text(conn, "s1", src, "cats are great animals. cats are lovely pets.")
        result = semantic_search(conn, tmp_path, "s1", "cats")
        assert len(result.hits) == 1
        hit = result.hits[0]
        assert len(hit.clues) == 2
        assert hit.score == max(clue.score for clue in hit.clues)
        # Clues are ordered deterministically: score desc, sentence_id asc.
        assert hit.clues == sorted(hit.clues, key=lambda c: (-c.score, c.sentence_id))
    finally:
        conn.close()


def test_semantic_search_tfidf_deterministic_across_reconnects(tmp_path: Path) -> None:
    from crucible.corpus import semantic_search

    conn, _, _ = _two_topics(tmp_path)
    try:
        first = semantic_search(conn, tmp_path, "s1", "cat")
        second = semantic_search(conn, tmp_path, "s1", "cat")
        assert first == second
    finally:
        conn.close()
    again = _conn(tmp_path)
    try:
        assert semantic_search(again, tmp_path, "s1", "cat") == first
    finally:
        again.close()


def test_semantic_search_tfidf_no_match_and_empty_corpus(tmp_path: Path) -> None:
    from crucible.corpus import semantic_search

    conn, _, _ = _two_topics(tmp_path)
    try:
        assert semantic_search(conn, tmp_path, "s1", "zebra unicorn").hits == []
    finally:
        conn.close()
    empty = _conn(tmp_path / "other", "s2")
    try:
        assert semantic_search(empty, tmp_path / "other", "s2", "cat").hits == []
    finally:
        empty.close()


def test_semantic_search_input_validation(tmp_path: Path) -> None:
    from crucible.corpus import semantic_search

    conn, _, _ = _two_topics(tmp_path)
    try:
        with pytest.raises(CrucibleError) as excinfo:
            semantic_search(conn, tmp_path, "s1", "  ")
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            semantic_search(conn, tmp_path, "s1", "cat", limit=0)
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            semantic_search(conn, tmp_path, "s1", "cat", backend="bogus")
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            semantic_search(conn, tmp_path, "../escape", "cat")
        assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
    finally:
        conn.close()


# --- semantic_search: VectorIndex Protocol seam (fake lancedb path) -----------


class FakeVectorIndex:
    """Deterministic VectorIndex fake: word-overlap scoring, no network/models."""

    def __init__(self) -> None:
        self.synced: dict[str, list[SentenceRecord]] = {}
        self.search_calls: list[tuple[str, str, int]] = []

    def sync(self, *, session_id: str, sentences: Sequence[SentenceRecord]) -> None:
        self.synced[session_id] = list(sentences)

    def search(self, *, session_id: str, query: str, limit: int) -> list[VectorHit]:
        self.search_calls.append((session_id, query, limit))
        query_words = set(query.casefold().split())
        scored: list[tuple[SentenceRecord, float]] = []
        for sentence in self.synced.get(session_id, []):
            words = set(sentence.text.casefold().split())
            overlap = len(query_words & words)
            if overlap and query_words:
                scored.append((sentence, overlap / len(query_words)))
        scored.sort(key=lambda pair: (-pair[1], pair[0].sentence_id))
        return [
            VectorHit(
                sentence_id=s.sentence_id,
                chunk_id=s.chunk_id,
                source_id=s.source_id,
                score=round(score, 6),
            )
            for s, score in scored[:limit]
        ]


def test_fake_vector_index_satisfies_the_protocol() -> None:
    from crucible.corpus import VectorIndex

    assert isinstance(FakeVectorIndex(), VectorIndex)


def test_semantic_search_lancedb_with_fake_index(tmp_path: Path) -> None:
    """backend='lancedb' over the Protocol seam: sync + search + grouping."""
    from crucible.corpus import SENTENCE_POOL_MULTIPLIER, semantic_search

    conn, src_cats, _ = _two_topics(tmp_path)
    try:
        fake = FakeVectorIndex()
        result = semantic_search(
            conn, tmp_path, "s1", "cat sat", backend="lancedb", vector_index=fake
        )
        assert result.backend == "lancedb"
        assert result.hits
        assert result.hits[0].source_id == src_cats
        # The index was synced with every derived sentence of the session.
        synced_ids = [s.sentence_id for s in fake.synced["s1"]]
        assert len(synced_ids) >= 3
        assert len(synced_ids) == len(set(synced_ids))
        # Search was asked for a sentence pool (limit * multiplier).
        assert fake.search_calls == [("s1", "cat sat", 10 * SENTENCE_POOL_MULTIPLIER)]
        # Grouping: chunk score = max clue score; clues sorted deterministically.
        for hit in result.hits:
            assert hit.score == max(clue.score for clue in hit.clues)
    finally:
        conn.close()


def test_semantic_search_lancedb_limit_passed_through(tmp_path: Path) -> None:
    from crucible.corpus import SENTENCE_POOL_MULTIPLIER, semantic_search

    conn, _, _ = _two_topics(tmp_path)
    try:
        fake = FakeVectorIndex()
        result = semantic_search(
            conn, tmp_path, "s1", "cat", backend="lancedb", vector_index=fake, limit=1
        )
        assert len(result.hits) <= 1
        assert fake.search_calls == [("s1", "cat", 1 * SENTENCE_POOL_MULTIPLIER)]
    finally:
        conn.close()


class NegatedL2FakeVectorIndex:
    """VectorIndex fake with the REAL backend's score shape: negated L2 (<= 0).

    LanceDbVectorIndex returns negated L2 distances (higher = better, always
    <= 0); this fake returns canned hits with exactly that score shape.
    """

    def __init__(self, hits: list[VectorHit]) -> None:
        self._hits = hits
        self.synced: dict[str, list[SentenceRecord]] = {}

    def sync(self, *, session_id: str, sentences: Sequence[SentenceRecord]) -> None:
        self.synced[session_id] = list(sentences)

    def search(self, *, session_id: str, query: str, limit: int) -> list[VectorHit]:
        return self._hits[:limit]


def test_semantic_search_lancedb_keeps_negated_l2_hits(tmp_path: Path) -> None:
    """Real-backend score shape: negated-L2 (<= 0) hits must NOT be dropped.

    Regression (cursor bot finding, PR #7): the lancedb branch kept hits only
    ``if score > 0``, which discards every negated-L2 score, so real
    backend='lancedb' searches always returned zero hits.
    """
    from crucible.corpus import derive_sentences, semantic_search

    conn = _conn(tmp_path)
    try:
        src_cats = _register(conn, tmp_path, "s1", "https://a.example/cats")
        src_quantum = _register(conn, tmp_path, "s1", "https://b.example/quantum")
        chunks = index_source_text(conn, "s1", src_cats, "the cat sat on the mat. the cat slept.")
        chunks += index_source_text(
            conn, "s1", src_quantum, "quantum chromodynamics lattice theory."
        )
        sentences = derive_sentences(chunks)
        assert len(sentences) == 3
        by_text = {sentence.text: sentence for sentence in sentences}
        cat_sat = by_text["the cat sat on the mat."]
        cat_slept = by_text["the cat slept."]
        quantum = by_text["quantum chromodynamics lattice theory."]
        fake = NegatedL2FakeVectorIndex(
            [
                VectorHit(cat_sat.sentence_id, cat_sat.chunk_id, src_cats, -0.5),
                VectorHit(quantum.sentence_id, quantum.chunk_id, src_quantum, -1.2),
                VectorHit(cat_slept.sentence_id, cat_slept.chunk_id, src_cats, -0.0),
                # Stale row: sentence id not in the current sentence set.
                VectorHit("snt-stale000000000", "chk-stale", src_cats, -0.1),
            ]
        )
        result = semantic_search(
            conn, tmp_path, "s1", "cat", backend="lancedb", vector_index=fake
        )
        assert result.backend == "lancedb"
        # All three real negated-L2 hits survive, grouped into two chunks.
        assert len(result.hits) == 2
        # Chunk score = max clue score; the -0.0 perfect match beats -1.2.
        assert result.hits[0].chunk_id == cat_sat.chunk_id
        assert result.hits[0].score == 0.0  # -0.0 == 0.0
        assert result.hits[1].chunk_id == quantum.chunk_id
        assert result.hits[1].score == -1.2
        # Clues keep the negated-L2 scores, sorted score desc then sentence_id.
        top_clues = result.hits[0].clues
        assert [clue.sentence_id for clue in top_clues] == [
            cat_slept.sentence_id,
            cat_sat.sentence_id,
        ]
        assert [clue.score for clue in top_clues] == [0.0, -0.5]
        # The stale sentence id is still skipped (existing behavior).
        assert all(
            clue.sentence_id != "snt-stale000000000"
            for hit in result.hits
            for clue in hit.clues
        )
    finally:
        conn.close()


def test_lancedb_guard_fires_before_any_indexing_work(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Missing [vectors] extra -> exit 6 BEFORE the backend is constructed."""
    from crucible import corpus
    from crucible.corpus import semantic_search
    from crucible.errors import VECTORS_EXTRA_INSTALL_COMMAND, MissingPrerequisiteError

    conn, _, _ = _two_topics(tmp_path)
    constructed: list[bool] = []

    class SpyIndex:
        def __init__(self, *args: object, **kwargs: object) -> None:
            constructed.append(True)

    monkeypatch.setattr(corpus, "LanceDbVectorIndex", SpyIndex)
    monkeypatch.setattr(corpus, "find_spec", lambda name: None)
    try:
        with pytest.raises(CrucibleError) as excinfo:
            semantic_search(conn, tmp_path, "s1", "cat", backend="lancedb")
        assert excinfo.value.code == "CRUCIBLE_VECTORS_NOT_INSTALLED"
        assert excinfo.value.exit_code == 6
        assert isinstance(excinfo.value, MissingPrerequisiteError)
        assert VECTORS_EXTRA_INSTALL_COMMAND in excinfo.value.remediation
        assert constructed == []  # fail-fast: the backend was never constructed
    finally:
        conn.close()


def test_lancedb_injected_fake_bypasses_the_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An injected VectorIndex is used as-is even when deps look missing."""
    from crucible import corpus
    from crucible.corpus import semantic_search

    conn, src_cats, _ = _two_topics(tmp_path)
    monkeypatch.setattr(corpus, "find_spec", lambda name: None)
    try:
        result = semantic_search(
            conn, tmp_path, "s1", "cat", backend="lancedb", vector_index=FakeVectorIndex()
        )
        assert result.backend == "lancedb"
        assert result.hits
        assert result.hits[0].source_id == src_cats
    finally:
        conn.close()


def test_require_vectors_extra_passes_when_importable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from crucible import corpus
    from crucible.corpus import require_vectors_extra

    monkeypatch.setattr(corpus, "find_spec", lambda name: object())
    require_vectors_extra()  # must not raise


# --- chunk_read + the per-agent read_chunks Context Tracker -------------------


def _three_chunk_source(tmp_path: Path) -> tuple[sqlite3.Connection, str]:
    """One source whose text chunks into exactly three parent chunks."""
    conn = _conn(tmp_path)
    src = _register(conn, tmp_path, "s1", "https://a.example/three")
    text = f"{_sent(600)} {_sent(600)} {_sent(600)}"
    chunks = index_source_text(conn, "s1", src, text)
    assert len(chunks) == 3
    return conn, src


def test_chunk_read_returns_chunk_and_neighbors(tmp_path: Path) -> None:
    from crucible.corpus import chunk_read

    conn, src = _three_chunk_source(tmp_path)
    try:
        middle = chunk_id_for(src, 1)
        result = chunk_read(conn, "s1", middle, agent_id="agent-1")
        assert result.chunk.chunk_id == middle
        assert result.chunk.already_read is False
        assert [n.chunk_index for n in result.neighbors] == [0, 2]
        assert all(n.source_id == src for n in result.neighbors)
        assert all(n.already_read is False for n in result.neighbors)
        # Every returned chunk was recorded with its tokens.
        assert result.agent_tokens_read == sum(
            [result.chunk.token_count, *[n.token_count for n in result.neighbors]]
        )
    finally:
        conn.close()


def test_chunk_read_neighbors_respect_source_boundaries(tmp_path: Path) -> None:
    """No neighbor across different sources, even at adjacent chunk indexes."""
    from crucible.corpus import chunk_read

    conn = _conn(tmp_path)
    try:
        src_a = _register(conn, tmp_path, "s1", "https://a.example/a")
        src_b = _register(conn, tmp_path, "s1", "https://b.example/b")
        index_source_text(conn, "s1", src_a, f"{_sent(600)} {_sent(600)}")
        index_source_text(conn, "s1", src_b, f"{_sent(600)} {_sent(600)}")
        # Last chunk of source A: the +1 neighbor must NOT be source B's chunk 0.
        result = chunk_read(conn, "s1", chunk_id_for(src_a, 1), agent_id="agent-1")
        assert [n.chunk_index for n in result.neighbors] == [0]
        assert all(n.source_id == src_a for n in result.neighbors)
        # First chunk of source B: only its own +1 neighbor.
        result_b = chunk_read(conn, "s1", chunk_id_for(src_b, 0), agent_id="agent-1")
        assert [n.chunk_index for n in result_b.neighbors] == [1]
        assert all(n.source_id == src_b for n in result_b.neighbors)
    finally:
        conn.close()


def test_chunk_read_single_chunk_has_no_neighbors(tmp_path: Path) -> None:
    from crucible.corpus import chunk_read

    conn = _conn(tmp_path)
    try:
        src = _register(conn, tmp_path, "s1", "https://a.example/one")
        index_source_text(conn, "s1", src, "only one chunk here.")
        result = chunk_read(conn, "s1", chunk_id_for(src, 0), agent_id="agent-1")
        assert result.neighbors == []
        assert result.agent_tokens_read == result.chunk.token_count
    finally:
        conn.close()


def test_chunk_read_duplicate_policy_never_double_counts(tmp_path: Path) -> None:
    """Re-reading returns content with already_read=True and adds NO tokens."""
    from crucible.corpus import agent_tokens_read, chunk_read

    conn, src = _three_chunk_source(tmp_path)
    try:
        chunk_id = chunk_id_for(src, 1)
        first = chunk_read(conn, "s1", chunk_id, agent_id="agent-1")
        assert first.chunk.already_read is False
        rows_after_first = int(conn.execute("SELECT COUNT(*) FROM read_chunks").fetchone()[0])
        assert rows_after_first == 3  # requested + 2 neighbors recorded
        tokens_after_first = agent_tokens_read(conn, "s1", "agent-1")
        assert tokens_after_first == first.agent_tokens_read

        second = chunk_read(conn, "s1", chunk_id, agent_id="agent-1")
        assert second.chunk.already_read is True
        assert all(n.already_read for n in second.neighbors)
        assert second.chunk.text == first.chunk.text  # content still returned
        rows_after_second = int(conn.execute("SELECT COUNT(*) FROM read_chunks").fetchone()[0])
        assert rows_after_second == rows_after_first  # NO new rows
        assert agent_tokens_read(conn, "s1", "agent-1") == tokens_after_first  # NO double count
        assert second.agent_tokens_read == tokens_after_first
    finally:
        conn.close()


def test_chunk_read_tracker_is_per_agent(tmp_path: Path) -> None:
    """The same chunk read by a DIFFERENT agent is a fresh read for them."""
    from crucible.corpus import agent_tokens_read, chunk_read

    conn, src = _three_chunk_source(tmp_path)
    try:
        chunk_id = chunk_id_for(src, 0)
        chunk_read(conn, "s1", chunk_id, agent_id="agent-1")
        tokens_a = agent_tokens_read(conn, "s1", "agent-1")
        other = chunk_read(conn, "s1", chunk_id, agent_id="agent-2")
        assert other.chunk.already_read is False  # fresh for agent-2
        assert agent_tokens_read(conn, "s1", "agent-2") == other.agent_tokens_read
        assert agent_tokens_read(conn, "s1", "agent-1") == tokens_a  # agent-1 unchanged
        assert agent_tokens_read(conn, "s1", "agent-2") > 0
    finally:
        conn.close()


def test_chunk_read_partial_reread_marks_only_seen_chunks(tmp_path: Path) -> None:
    """Reading an edge chunk after the middle: only unseen chunks are recorded."""
    from crucible.corpus import chunk_read

    conn, src = _three_chunk_source(tmp_path)
    try:
        chunk_read(conn, "s1", chunk_id_for(src, 1), agent_id="agent-1")  # records 0,1,2
        edge = chunk_read(conn, "s1", chunk_id_for(src, 0), agent_id="agent-1")
        assert edge.chunk.already_read is True
        assert all(n.already_read for n in edge.neighbors)
        # A fresh agent reading the edge records only what it returns.
        fresh = chunk_read(conn, "s1", chunk_id_for(src, 0), agent_id="agent-9")
        assert fresh.chunk.already_read is False
        assert [n.chunk_index for n in fresh.neighbors] == [1]
        assert fresh.neighbors[0].already_read is False
    finally:
        conn.close()


def test_chunk_read_unknown_chunk_and_blank_agent_raise(tmp_path: Path) -> None:
    from crucible.corpus import chunk_read

    conn, src = _three_chunk_source(tmp_path)
    try:
        with pytest.raises(CrucibleError) as excinfo:
            chunk_read(conn, "s1", "chk-nonexistent", agent_id="agent-1")
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            chunk_read(conn, "s1", chunk_id_for(src, 0), agent_id="  ")
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            chunk_read(conn, "../escape", chunk_id_for(src, 0), agent_id="agent-1")
        assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
    finally:
        conn.close()


def test_chunk_read_deterministic_across_identical_sessions(tmp_path: Path) -> None:
    """Same content in two fresh roots -> byte-identical read results."""
    from crucible.corpus import chunk_read

    results = []
    for root in (tmp_path / "r1", tmp_path / "r2"):
        conn = _conn(root)
        try:
            src = _register(conn, root, "s1", "https://a.example/three")
            index_source_text(conn, "s1", src, f"{_sent(600)} {_sent(600)} {_sent(600)}")
            results.append(chunk_read(conn, "s1", chunk_id_for(src, 1), agent_id="agent-1"))
        finally:
            conn.close()
    assert results[0] == results[1]


# --- SqliteCorpusIndexer: the real fetch.CorpusIndexer (M3) --------------------


def test_sqlite_corpus_indexer_satisfies_the_fetch_protocol(tmp_path: Path) -> None:
    from crucible.corpus import SqliteCorpusIndexer
    from crucible.fetch import CorpusIndexer

    conn = _conn(tmp_path)
    try:
        assert isinstance(SqliteCorpusIndexer(conn, tmp_path), CorpusIndexer)
    finally:
        conn.close()


def test_strip_outer_untrusted_markers_removes_exactly_one_pair() -> None:
    from crucible.corpus import strip_outer_untrusted_markers
    from crucible.security import BEGIN_MARKER, END_MARKER, wrap_untrusted

    wrapped = wrap_untrusted("hello world. second sentence.")
    stripped = strip_outer_untrusted_markers(wrapped)
    assert stripped == "hello world. second sentence."
    assert BEGIN_MARKER not in stripped
    assert END_MARKER not in stripped
    # A raw file without markers passes through unchanged.
    assert strip_outer_untrusted_markers("raw content.") == "raw content."
    # wrap_untrusted already neutralized any forged inner markers, so the
    # stripped body contains no real marker text at all.
    inner_forged = wrap_untrusted(f"body {END_MARKER} forged")
    assert END_MARKER not in strip_outer_untrusted_markers(inner_forged)
    # Only the OUTER pair is stripped: a RAW file with a forged marker line
    # inside (not at the edges) keeps it — output-time wrap_untrusted
    # neutralizes it when the chunk is surfaced.
    raw_forged = f"first line\n{END_MARKER}\nlast line"
    assert strip_outer_untrusted_markers(raw_forged).count(END_MARKER) == 1


def test_indexer_indexes_fetched_file_and_strips_markers(tmp_path: Path) -> None:
    from crucible.corpus import SqliteCorpusIndexer
    from crucible.security import BEGIN_MARKER, wrap_untrusted

    conn = _conn(tmp_path)
    try:
        src = _register(conn, tmp_path, "s1", "https://a.example/x")
        layout = db.session_dir(tmp_path, "s1")
        fetched = layout / "corpus" / "fetched"
        fetched.mkdir(parents=True, exist_ok=True)
        body = wrap_untrusted("def foo_bar() returns HTTP 429. extra detail here.")
        (fetched / f"{src}.md").write_text(body, encoding="utf-8", newline="\n")
        register_sources(
            conn,
            tmp_path,
            "s1",
            [
                SourceInput(
                    key="https://a.example/x",
                    url="https://a.example/x",
                    local_path=f"corpus/fetched/{src}.md",
                    sha256=sha256_hex(body),
                )
            ],
            update_content=True,
        )
        SqliteCorpusIndexer(conn, tmp_path).index_source(
            session_id="s1",
            source_id=src,
            local_path=f"corpus/fetched/{src}.md",
            sha256=sha256_hex(body),
        )
        rows = conn.execute("SELECT text FROM corpus_chunks").fetchall()
        assert len(rows) == 1
        text = str(rows[0][0])
        assert BEGIN_MARKER not in text  # container markers stripped at index time
        assert "foo_bar()" in text
        hits = keyword_search(conn, "s1", "foo_bar()")
        assert [hit.source_id for hit in hits] == [src]
        assert hits[0].source_path == f"corpus/fetched/{src}.md"  # disk pointer
        # Semantic hits carry the same disk pointer.
        from crucible.corpus import semantic_search

        sem = semantic_search(conn, tmp_path, "s1", "foo_bar HTTP")
        assert sem.hits
        assert sem.hits[0].source_path == f"corpus/fetched/{src}.md"
    finally:
        conn.close()


def test_fetch_waterfall_with_real_indexer_chunks_into_fts5(tmp_path: Path) -> None:
    """MANDATED integration: fetch fake -> chunks in FTS5 -> keyword finds them."""
    import httpx
    from crucible.corpus import SqliteCorpusIndexer
    from crucible.fetch import fetch_url

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="# Title\n\ndef foo_bar() returns HTTP 429 errors.")

    conn = _conn(tmp_path)
    try:
        result = fetch_url(
            conn,
            tmp_path,
            "s1",
            "https://example.com/page",
            env={},
            transport=httpx.MockTransport(handler),
            indexer=SqliteCorpusIndexer(conn, tmp_path),
        )
        assert result.tier == "jina"
        rows = conn.execute("SELECT COUNT(*) FROM corpus_chunks").fetchone()
        assert int(rows[0]) >= 1
        hits = keyword_search(conn, "s1", "foo_bar()")
        assert [hit.source_id for hit in hits] == [result.source_id]
        hits_429 = keyword_search(conn, "s1", "HTTP 429")
        assert [hit.chunk_id for hit in hits_429] == [hit.chunk_id for hit in hits]
    finally:
        conn.close()


def test_fetch_default_keeps_the_noop_indexer(tmp_path: Path) -> None:
    """Without an explicit indexer, fetch stays a no-op (M2 behavior preserved)."""
    import httpx
    from crucible.fetch import fetch_url

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="# Title\n\nbody content here.")

    conn = _conn(tmp_path)
    try:
        fetch_url(
            conn,
            tmp_path,
            "s1",
            "https://example.com/page",
            env={},
            transport=httpx.MockTransport(handler),
        )
        assert int(conn.execute("SELECT COUNT(*) FROM corpus_chunks").fetchone()[0]) == 0
    finally:
        conn.close()


def test_indexer_refetch_replaces_chunks(tmp_path: Path) -> None:
    """Re-fetching a URL with new content replaces its chunks atomically."""
    import httpx
    from crucible.corpus import SqliteCorpusIndexer
    from crucible.fetch import fetch_url

    responses = {"body": "first version alpha."}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=responses["body"])

    conn = _conn(tmp_path)
    try:
        indexer = SqliteCorpusIndexer(conn, tmp_path)
        first = fetch_url(
            conn,
            tmp_path,
            "s1",
            "https://example.com/page",
            env={},
            transport=httpx.MockTransport(handler),
            indexer=indexer,
        )
        responses["body"] = "second version beta."
        second = fetch_url(
            conn,
            tmp_path,
            "s1",
            "https://example.com/page",
            env={},
            transport=httpx.MockTransport(handler),
            indexer=indexer,
        )
        assert first.source_id == second.source_id
        texts = [str(row[0]) for row in conn.execute("SELECT text FROM corpus_chunks").fetchall()]
        assert any("second version" in text for text in texts)
        assert not any("first version" in text for text in texts)
        assert keyword_search(conn, "s1", "alpha") == []
        assert keyword_search(conn, "s1", "beta")
    finally:
        conn.close()


def test_indexer_missing_file_and_unsafe_path_raise(tmp_path: Path) -> None:
    from crucible.corpus import SqliteCorpusIndexer

    conn = _conn(tmp_path)
    try:
        src = _register(conn, tmp_path, "s1", "https://a.example/x")
        indexer = SqliteCorpusIndexer(conn, tmp_path)
        with pytest.raises(CrucibleError) as excinfo:
            indexer.index_source(
                session_id="s1", source_id=src, local_path="corpus/fetched/missing.md", sha256="x"
            )
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            indexer.index_source(
                session_id="s1", source_id=src, local_path="../escape.md", sha256="x"
            )
        assert excinfo.value.code == "CRUCIBLE_PATH_UNSAFE"
    finally:
        conn.close()
