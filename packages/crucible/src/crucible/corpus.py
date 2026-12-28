"""The local A-RAG three-granularity corpus (M3).

Three granularities over the ingested session sources, all deterministic
(same input -> same output bytes) and all offline in the base install:

1. **Parent chunks** (~1,000 tokens, sentence-aligned) stored raw in
   ``corpus_chunks`` (schema v3) — the read granularity.
2. **Keyword search** — SQLite FTS5 BM25 over chunk text via the
   external-content virtual table ``corpus_chunks_fts`` — the exact
   lexical/symbol granularity.
3. **Semantic search** — sentence-level scored clues grouped by their
   parent chunk, behind the :class:`VectorIndex` Protocol seam — the
   conceptual granularity. Two backends: the default deterministic
   pure-Python TF-IDF fallback (stdlib ``math`` only) and the optional
   ``[vectors]`` lancedb+fastembed backend (lazy imports, used ONLY when
   ``backend="lancedb"`` is explicitly requested AND installed).

Chunking rules (exact, deterministic)
--------------------------------------
- **Tokens** are the M2 definition (:func:`crucible.search.count_tokens`):
  maximal ``\\w+`` runs plus single ``[^\\w\\s]`` characters; whitespace is
  free. ``corpus.count_tokens`` IS ``search.count_tokens`` (same function).
- **Sentence splitting** (:func:`split_sentences`): (1) split the text into
  lines at every ``\\n``; (2) within each line, a boundary occurs immediately
  after every maximal run of one or more ``.``/``!``/``?`` characters that is
  followed by a whitespace character or the end of the line — the punctuation
  stays with the preceding sentence; (3) strip each piece and drop empty
  ones. No abbreviation handling: "Dr. Smith" splits after "Dr.".
- **Parent assembly** (:func:`chunk_text`): greedily accumulate sentences
  while the running token count plus the next sentence stays <=
  :data:`PARENT_CHUNK_TOKENS` (1,000); a sentence that would cross the
  boundary moves WHOLE to the next chunk (never split mid-sentence). The one
  exception: a single sentence longer than the max is hard-split at token
  boundaries (:func:`_hard_split`) — the only non-sentence-aligned case.
  Sentences inside a chunk are joined with ``"\\n"`` (one per line), so
  re-splitting a chunk's text returns exactly its sentences.
- **Chunk identity**: ``chunk_id = "chk-" + sha256(source_id + "\\n" +
  str(chunk_index))[:16]`` (:func:`chunk_id_for`); ``source_id`` is already
  session-scoped, so chunk ids are unique per session. Each chunk carries
  ``chunk_id, source_id, chunk_index, token_count, text, sha256``.

Storage and search
------------------
- :func:`index_source_text` replaces a source's chunks inside ONE
  ``BEGIN IMMEDIATE`` transaction (delete old rows — the schema-v3 triggers
  clean the FTS index — then insert the new chunks). Chunk text is stored
  RAW (no untrusted-content markers); every output that surfaces external
  text re-wraps via :func:`crucible.security.wrap_untrusted`.
- :func:`keyword_search` builds a deterministic FTS5 MATCH expression (each
  whitespace-separated query word that contains at least one word character
  is double-quoted — embedded quotes doubled — and the words are joined with
  ``AND``) and ranks by negated ``bm25()`` (higher = better), ties broken by
  ``chunk_id`` ascending. The FTS5 tokenizer is ``unicode61 tokenchars '_'``:
  identifiers like ``foo_bar`` stay single tokens and match EXACTLY (a query
  for ``foo_bar()`` does not match a document containing "foo bar"), and
  matching is case-folded. Scores are rounded to 9 decimals (BM25 magnitudes
  can be ~1e-6 on small corpora).
- :func:`semantic_search` derives sentences from the stored chunk text with
  the same :func:`split_sentences`, scores them, and groups the scored
  sentence clues by parent chunk (chunk score = max clue score; ties broken
  by ``chunk_id`` ascending; clues with score <= 0 are omitted). Backend
  ``tfidf`` (default): pure-Python TF-IDF over the session corpus — terms are
  the M2 tokens of the casefolded text; ``tf(t,s) = count(t in s)/len(tokens
  of s)``; ``idf(t) = ln((N+1)/(df(t)+1)) + 1`` over the session's N
  sentences; vectors are L2-normalized and the score is the cosine dot
  product; query terms absent from the corpus contribute nothing; a zero
  query vector yields no hits. Scores are rounded to 6 decimals. Backend
  ``lancedb``: the :class:`VectorIndex` seam — an injected index (tests: a
  fake) is used as-is; otherwise the real :class:`LanceDbVectorIndex` is
  constructed lazily AFTER :func:`require_vectors_extra` fails fast with
  ``CRUCIBLE_VECTORS_NOT_INSTALLED`` (exit 6) when lancedb/fastembed are not
  importable — BEFORE any indexing work.
- :func:`chunk_read` returns a chunk plus its +/- 1 neighbors (same source
  only — never across source boundaries) and records every returned chunk in
  the per-agent ``read_chunks`` Context Tracker inside one write transaction.
  Duplicate policy (deterministic): re-reading a chunk this agent already
  read returns the content with ``already_read=True`` and inserts NO new row,
  so the agent's summed ``token_count`` never double-counts.

The fetch seam
--------------
:class:`SqliteCorpusIndexer` implements :class:`crucible.fetch.CorpusIndexer`:
after a successful fetch writes ``corpus/fetched/<source_id>.md`` (wrapped in
untrusted-content markers), it strips exactly one outer marker pair when
present (container metadata, not content) and chunks + indexes the inner
text. :class:`crucible.fetch.NoOpCorpusIndexer` remains available for flows
that must not index.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass

from crucible.db import utcnow_iso, write_transaction
from crucible.errors import CrucibleError
from crucible.paths import validate_session_id
from crucible.search import TOKEN_RE, count_tokens
from crucible.security import sha256_hex

#: Parent-chunk token budget (owner-chosen A-RAG granularity).
PARENT_CHUNK_TOKENS = 1000

#: Default maximum hits returned by one search operation.
DEFAULT_SEARCH_LIMIT = 10

#: Hard cap on one search operation's limit.
MAX_SEARCH_LIMIT = 50

#: Score rounding for deterministic output bytes (BM25 magnitudes ~1e-6).
KEYWORD_SCORE_DECIMALS = 9
SEMANTIC_SCORE_DECIMALS = 6

#: Sentence boundary: a run of [.!?]+ followed by whitespace or end-of-line.
_SENTENCE_BOUNDARY_RE = re.compile(r"[.!?]+(?=\s|$)")

#: Backend names accepted by semantic_search.
SEMANTIC_BACKENDS: tuple[str, ...] = ("tfidf", "lancedb")


# ---------------------------------------------------------------------------
# Chunker
# ---------------------------------------------------------------------------


def split_sentences(text: str) -> list[str]:
    """Split ``text`` into sentences by the exact deterministic rules above."""
    sentences: list[str] = []
    for line in text.split("\n"):
        start = 0
        for match in _SENTENCE_BOUNDARY_RE.finditer(line):
            piece = line[start : match.end()].strip()
            if piece:
                sentences.append(piece)
            start = match.end()
        tail = line[start:].strip()
        if tail:
            sentences.append(tail)
    return sentences


def _hard_split(text: str, max_tokens: int) -> list[str]:
    """Cut an over-long sentence at token boundaries into <= max_tokens pieces."""
    pieces: list[str] = []
    remaining = text
    while count_tokens(remaining) > max_tokens:
        matches = list(TOKEN_RE.finditer(remaining))
        cut = matches[max_tokens - 1].end()
        piece = remaining[:cut].strip()
        if piece:
            pieces.append(piece)
        remaining = remaining[cut:]
    tail = remaining.strip()
    if tail:
        pieces.append(tail)
    return pieces


def chunk_text(text: str, max_tokens: int = PARENT_CHUNK_TOKENS) -> list[str]:
    """Assemble ``text`` into sentence-aligned parent chunks of <= max_tokens.

    Sentences that would cross the boundary move whole to the next chunk; a
    single over-long sentence is hard-split at token boundaries (the only
    non-sentence-aligned case). Sentences inside a chunk are joined with
    newlines. Empty/whitespace-only text yields no chunks.
    """
    if max_tokens < 1:
        raise ValueError(f"max_tokens must be >= 1, got {max_tokens}")
    chunks: list[str] = []
    current: list[str] = []
    current_tokens = 0
    for sentence in split_sentences(text):
        sentence_tokens = count_tokens(sentence)
        if sentence_tokens > max_tokens:
            if current:
                chunks.append("\n".join(current))
                current = []
                current_tokens = 0
            chunks.extend(_hard_split(sentence, max_tokens))
            continue
        if current and current_tokens + sentence_tokens > max_tokens:
            chunks.append("\n".join(current))
            current = []
            current_tokens = 0
        current.append(sentence)
        current_tokens += sentence_tokens
    if current:
        chunks.append("\n".join(current))
    return chunks


def chunk_id_for(source_id: str, chunk_index: int) -> str:
    """Deterministic chunk id: ``chk-<sha256(source_id\\n<index>)[:16]>``."""
    return f"chk-{sha256_hex(source_id + chr(10) + str(chunk_index))[:16]}"


@dataclass(frozen=True)
class Chunk:
    """One parent chunk: identity, position, token count, raw text, hash."""

    chunk_id: str
    source_id: str
    chunk_index: int
    token_count: int
    text: str
    sha256: str


def chunk_source_text(
    source_id: str, text: str, *, max_tokens: int = PARENT_CHUNK_TOKENS
) -> list[Chunk]:
    """Chunk one source's text into :class:`Chunk` rows (deterministic order)."""
    return [
        Chunk(
            chunk_id=chunk_id_for(source_id, index),
            source_id=source_id,
            chunk_index=index,
            token_count=count_tokens(piece),
            text=piece,
            sha256=sha256_hex(piece),
        )
        for index, piece in enumerate(chunk_text(text, max_tokens))
    ]


# ---------------------------------------------------------------------------
# Indexing + keyword search (FTS5 BM25)
# ---------------------------------------------------------------------------


def index_source_text(
    conn: sqlite3.Connection,
    session_id: str,
    source_id: str,
    text: str,
    *,
    now: Callable[[], str] = utcnow_iso,
) -> list[Chunk]:
    """Replace one source's chunks with the chunking of ``text``.

    The source must already be registered in the session (fail-closed:
    ``CRUCIBLE_INPUT_INVALID`` otherwise). All writes run inside ONE
    ``BEGIN IMMEDIATE`` transaction: the old chunks are deleted first (the
    schema-v3 triggers remove them from the FTS index atomically), then the
    new chunks are inserted. Empty text clears the source's chunks. Returns
    the new chunks in deterministic order.
    """
    validate_session_id(session_id)
    row = conn.execute(
        "SELECT 1 FROM sources WHERE source_id = ? AND session_id = ?",
        (source_id, session_id),
    ).fetchone()
    if row is None:
        raise CrucibleError.input_invalid(
            f"unknown source id {source_id!r} in session {session_id!r}; "
            "register the source before indexing it"
        )
    chunks = chunk_source_text(source_id, text)
    stamp = now()
    with write_transaction(conn):
        conn.execute(
            "DELETE FROM corpus_chunks WHERE session_id = ? AND source_id = ?",
            (session_id, source_id),
        )
        for chunk in chunks:
            conn.execute(
                "INSERT INTO corpus_chunks (chunk_id, session_id, source_id, "
                "chunk_index, token_count, text, sha256, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    chunk.chunk_id,
                    session_id,
                    chunk.source_id,
                    chunk.chunk_index,
                    chunk.token_count,
                    chunk.text,
                    chunk.sha256,
                    stamp,
                ),
            )
    return chunks


@dataclass(frozen=True)
class ChunkHit:
    """One keyword-search hit: chunk identity + negated-BM25 score."""

    chunk_id: str
    source_id: str
    chunk_index: int
    token_count: int
    score: float


def _match_expression(query: str) -> str:
    """Build the deterministic FTS5 MATCH expression for a raw query.

    Each whitespace-separated word containing at least one word character is
    double-quoted (embedded quotes doubled, which also neutralizes FTS5
    operators like AND/OR/NOT inside the word) and the words are joined with
    explicit ``AND`` — every query word must be present. Words with no word
    character (``!!!``) tokenize to nothing under unicode61 and are dropped;
    when none remain the query is rejected upstream.
    """
    words = [word for word in query.split() if re.search(r"\w", word)]
    if not words:
        raise CrucibleError.input_invalid(
            "query must contain at least one word character (letters, digits, _)"
        )
    return " AND ".join('"' + word.replace('"', '""') + '"' for word in words)


def _validate_search_input(session_id: str, query: str, limit: int) -> None:
    """Shared fail-closed validation for the search operations."""
    validate_session_id(session_id)
    if not query.strip():
        raise CrucibleError.input_invalid("query must not be blank")
    if not 1 <= limit <= MAX_SEARCH_LIMIT:
        raise CrucibleError.input_invalid(f"limit must be within 1..{MAX_SEARCH_LIMIT}")


def keyword_search(
    conn: sqlite3.Connection,
    session_id: str,
    query: str,
    *,
    limit: int = DEFAULT_SEARCH_LIMIT,
) -> list[ChunkHit]:
    """FTS5 BM25 keyword search over the session's chunk text.

    Exact lexical/symbol semantics: the FTS5 tokenizer is
    ``unicode61 tokenchars '_'``, so identifiers like ``foo_bar`` are single
    tokens and match exactly (``foo_bar()`` does not match "foo bar"), and
    matching is case-folded. Ranking is negated ``bm25()`` (higher = better),
    ties broken by ``chunk_id`` ascending; scores are rounded to
    :data:`KEYWORD_SCORE_DECIMALS` decimals for deterministic output bytes.
    Read-only: no writes, no transactions.
    """
    _validate_search_input(session_id, query, limit)
    expression = _match_expression(query)
    rows = conn.execute(
        "SELECT c.chunk_id, c.source_id, c.chunk_index, c.token_count, "
        "bm25(corpus_chunks_fts) AS rank "
        "FROM corpus_chunks_fts "
        "JOIN corpus_chunks c ON c.rowid = corpus_chunks_fts.rowid "
        "WHERE corpus_chunks_fts MATCH ? AND c.session_id = ? "
        "ORDER BY rank ASC, c.chunk_id ASC LIMIT ?",
        (expression, session_id, limit),
    ).fetchall()
    return [
        ChunkHit(
            chunk_id=str(row[0]),
            source_id=str(row[1]),
            chunk_index=int(row[2]),
            token_count=int(row[3]),
            score=round(-float(row[4]), KEYWORD_SCORE_DECIMALS),
        )
        for row in rows
    ]


__all__ = [
    "DEFAULT_SEARCH_LIMIT",
    "KEYWORD_SCORE_DECIMALS",
    "MAX_SEARCH_LIMIT",
    "PARENT_CHUNK_TOKENS",
    "SEMANTIC_BACKENDS",
    "SEMANTIC_SCORE_DECIMALS",
    "Chunk",
    "ChunkHit",
    "chunk_id_for",
    "chunk_source_text",
    "chunk_text",
    "count_tokens",
    "index_source_text",
    "keyword_search",
    "split_sentences",
]
