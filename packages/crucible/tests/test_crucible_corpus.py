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
    split_sentences,
)
from crucible.search import count_tokens as m2_count_tokens
from crucible.security import sha256_hex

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
