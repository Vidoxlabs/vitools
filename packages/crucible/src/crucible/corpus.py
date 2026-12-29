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
  by ``chunk_id`` ascending). Backend
  ``tfidf`` (default): pure-Python TF-IDF over the session corpus — terms are
  the M2 tokens of the casefolded text; ``tf(t,s) = count(t in s)/len(tokens
  of s)``; ``idf(t) = ln((N+1)/(df(t)+1)) + 1`` over the session's N
  sentences; vectors are L2-normalized and the score is the cosine dot
  product; query terms absent from the corpus contribute nothing; a zero
  query vector yields no hits. Scores are rounded to 6 decimals and
  non-positive rounded scores are omitted. Backend
  ``lancedb``: the :class:`VectorIndex` seam — an injected index (tests: a
  fake) is used as-is; otherwise the real :class:`LanceDbVectorIndex` is
  constructed lazily AFTER :func:`require_vectors_extra` fails fast with
  ``CRUCIBLE_VECTORS_NOT_INSTALLED`` (exit 6) when lancedb/fastembed are not
  importable — BEFORE any indexing work. The index's top-k nearest-neighbor
  hits are kept as-is (only stale sentence ids are skipped):
  :class:`LanceDbVectorIndex` scores are negated L2 distances (higher =
  better, always <= 0), so no positive-score filter applies to this backend.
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

import math
import re
import sqlite3
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from crucible.db import utcnow_iso, write_transaction
from crucible.errors import CrucibleError
from crucible.paths import resolve_within_root, session_dir, validate_session_id
from crucible.search import TOKEN_RE, count_tokens
from crucible.security import BEGIN_MARKER, END_MARKER, sha256_hex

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

#: Sentence-pool multiplier for the lancedb backend: semantic_search asks
#: the VectorIndex for limit * SENTENCE_POOL_MULTIPLIER sentence hits so
#: grouping by parent chunk can still fill `limit` chunk hits.
SENTENCE_POOL_MULTIPLIER = 4

#: Default fastembed model for the real [vectors] backend (ONNX, no torch).
DEFAULT_EMBED_MODEL = "BAAI/bge-small-en-v1.5"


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
    """One keyword-search hit: chunk identity + disk pointer + BM25 score."""

    chunk_id: str
    source_id: str
    chunk_index: int
    token_count: int
    score: float
    source_path: str = ""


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
        "bm25(corpus_chunks_fts) AS rank, COALESCE(s.local_path, '') "
        "FROM corpus_chunks_fts "
        "JOIN corpus_chunks c ON c.rowid = corpus_chunks_fts.rowid "
        "JOIN sources s ON s.source_id = c.source_id "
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
            source_path=str(row[5]),
        )
        for row in rows
    ]


# ---------------------------------------------------------------------------
# Semantic search: sentence derivation, TF-IDF fallback, VectorIndex seam
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SentenceRecord:
    """One sentence derived from a stored chunk (the semantic granularity)."""

    sentence_id: str
    chunk_id: str
    source_id: str
    chunk_index: int
    sentence_index: int
    text: str


def sentence_id_for(chunk_id: str, sentence_index: int) -> str:
    """Deterministic sentence id: ``snt-<sha256(chunk_id\\n<index>)[:16]>``."""
    return f"snt-{sha256_hex(chunk_id + chr(10) + str(sentence_index))[:16]}"


def derive_sentences(chunks: Sequence[Chunk]) -> list[SentenceRecord]:
    """Derive the sentence records of chunks from their STORED text.

    The same :func:`split_sentences` rules apply, so indexing and search
    always agree; hard-split pieces may re-derive as multiple sentences
    (documented in the module docstring). Order follows the chunk order,
    then sentence position within the chunk.
    """
    records: list[SentenceRecord] = []
    for chunk in chunks:
        for index, text in enumerate(split_sentences(chunk.text)):
            records.append(
                SentenceRecord(
                    sentence_id=sentence_id_for(chunk.chunk_id, index),
                    chunk_id=chunk.chunk_id,
                    source_id=chunk.source_id,
                    chunk_index=chunk.chunk_index,
                    sentence_index=index,
                    text=text,
                )
            )
    return records


def _load_session_chunks(conn: sqlite3.Connection, session_id: str) -> list[Chunk]:
    """All of a session's chunks in deterministic order (read-only)."""
    rows = conn.execute(
        "SELECT chunk_id, source_id, chunk_index, token_count, text, sha256 "
        "FROM corpus_chunks WHERE session_id = ? "
        "ORDER BY source_id ASC, chunk_index ASC",
        (session_id,),
    ).fetchall()
    return [
        Chunk(
            chunk_id=str(row[0]),
            source_id=str(row[1]),
            chunk_index=int(row[2]),
            token_count=int(row[3]),
            text=str(row[4]),
            sha256=str(row[5]),
        )
        for row in rows
    ]


def _term_counts(text: str) -> dict[str, int]:
    """Casefolded M2-token term counts of one text (sorted iteration)."""
    counts: dict[str, int] = {}
    for token in TOKEN_RE.findall(text.casefold()):
        counts[token] = counts.get(token, 0) + 1
    return counts


def tfidf_scores(
    query: str, sentences: Sequence[SentenceRecord]
) -> list[tuple[SentenceRecord, float]]:
    """Deterministic pure-Python TF-IDF cosine scores (stdlib math only).

    Terms are the M2 tokens of the casefolded text. ``tf(t,s)`` is the
    term's share of the sentence's tokens; ``idf(t) = ln((N+1)/(df(t)+1))
    + 1`` over the session's N sentences; both vectors are L2-normalized
    and the score is their dot product. Query terms absent from the corpus
    contribute nothing; a zero query vector yields no hits. All summation
    iterates in sorted term order so the float arithmetic is canonical.
    Scores are rounded to :data:`SEMANTIC_SCORE_DECIMALS` decimals;
    non-positive rounded scores are omitted. Returns hits sorted by score
    descending, ties broken by ``sentence_id`` ascending.
    """
    if not sentences:
        return []
    documents = [_term_counts(sentence.text) for sentence in sentences]
    total = len(sentences)
    document_frequency: dict[str, int] = {}
    for counts in documents:
        for term in counts:
            document_frequency[term] = document_frequency.get(term, 0) + 1

    def idf(term: str) -> float:
        return math.log((total + 1) / (document_frequency.get(term, 0) + 1)) + 1.0

    query_counts = _term_counts(query)
    query_total = sum(query_counts.values())
    if query_total == 0:
        return []
    query_weights = {
        term: (count / query_total) * idf(term)
        for term, count in query_counts.items()
        if term in document_frequency
    }
    query_norm = math.sqrt(sum(query_weights[term] ** 2 for term in sorted(query_weights)))
    if query_norm == 0.0:
        return []
    query_vector = {term: query_weights[term] / query_norm for term in query_weights}

    scored: list[tuple[SentenceRecord, float]] = []
    for sentence, counts in zip(sentences, documents, strict=True):
        sentence_total = sum(counts.values())
        if sentence_total == 0:
            continue
        weights = {term: (count / sentence_total) * idf(term) for term, count in counts.items()}
        norm = math.sqrt(sum(weights[term] ** 2 for term in sorted(weights)))
        if norm == 0.0:
            continue
        dot = sum(query_vector.get(term, 0.0) * (weights[term] / norm) for term in sorted(weights))
        score = round(dot, SEMANTIC_SCORE_DECIMALS)
        if score > 0:
            scored.append((sentence, score))
    scored.sort(key=lambda pair: (-pair[1], pair[0].sentence_id))
    return scored


@dataclass(frozen=True)
class VectorHit:
    """One sentence-level hit from a :class:`VectorIndex` (higher = better)."""

    sentence_id: str
    chunk_id: str
    source_id: str
    score: float


@runtime_checkable
class VectorIndex(Protocol):
    """The mission-mandated external boundary for vector search (M3).

    Implementations store sentence vectors outside state.db (the real one
    uses lancedb under the session dir) and must be deterministic for the
    same inputs. Tests inject fakes through this seam; the real
    :class:`LanceDbVectorIndex` is additionally exercised against fake
    lancedb/fastembed modules injected into ``sys.modules`` (no model
    downloads) — real-LanceDB execution remains unverified.
    """

    def sync(self, *, session_id: str, sentences: Sequence[SentenceRecord]) -> None:
        """Bring the index in line with ``sentences``: add missing, drop stale."""
        ...

    def search(self, *, session_id: str, query: str, limit: int) -> list[VectorHit]:
        """Return up to ``limit`` sentence hits, best first (higher score = better)."""
        ...


@dataclass(frozen=True)
class SentenceClue:
    """One scored sentence clue within a parent chunk hit."""

    sentence_id: str
    sentence_index: int
    score: float


@dataclass(frozen=True)
class SemanticChunkHit:
    """One parent-chunk hit: identity + disk pointer + max clue score + clues."""

    chunk_id: str
    source_id: str
    chunk_index: int
    token_count: int
    score: float
    clues: list[SentenceClue]
    source_path: str = ""


@dataclass(frozen=True)
class SemanticSearchResult:
    """The semantic-search return: backend + query + grouped chunk hits."""

    backend: str
    query: str
    hits: list[SemanticChunkHit]


def require_vectors_extra() -> None:
    """Fail fast with CRUCIBLE_VECTORS_NOT_INSTALLED (exit 6) when missing.

    Checks ``find_spec`` for lancedb and fastembed WITHOUT importing them;
    raises :class:`MissingPrerequisiteError` whose remediation names the
    exact install command (:data:`crucible.errors.VECTORS_EXTRA_INSTALL_COMMAND`).
    Called BEFORE any indexing work when the real lancedb backend is requested.
    """
    missing = [name for name in ("lancedb", "fastembed") if find_spec(name) is None]
    if missing:
        raise CrucibleError.vectors_not_installed(
            f"backend='lancedb' requires the [vectors] extra; not importable: "
            f"{', '.join(missing)}. The base install stays keyword + TF-IDF only."
        )


class LanceDbVectorIndex:
    """The real [vectors] backend: lancedb + fastembed (ONNX, NO torch).

    ALL heavy imports are lazy (inside ``__init__``/methods) and guarded by
    :func:`require_vectors_extra`; the base install never imports them.
    Vectors live under ``<session>/corpus/vectors/`` (derived, regenerable
    data). Scores are negated L2 distances (higher = better). The table is
    created lazily by :meth:`sync` from the first real batch of rows — real
    LanceDB cannot infer a schema from an empty data list, so no empty table
    is ever created up front — and :meth:`search` returns no hits while the
    table does not exist yet. Tests exercise this class through fake
    lancedb/fastembed modules injected into ``sys.modules`` (no model
    downloads); real-LanceDB execution remains unverified.
    """

    def __init__(self, root: Path, session_id: str, *, model: str = DEFAULT_EMBED_MODEL) -> None:
        require_vectors_extra()
        import lancedb  # lazy optional import; mypy override in root pyproject.toml
        from fastembed import TextEmbedding  # lazy optional import, same override

        self._session_id = session_id
        self._db: Any = lancedb.connect(str(session_dir(root, session_id) / "corpus" / "vectors"))
        self._embedder: Any = TextEmbedding(model_name=model)
        self._table_name = "sentence_vectors"

    def _table(self) -> Any | None:
        """Open the sentence-vector table; None when it does not exist yet.

        The table is created lazily by :meth:`sync` from the first real batch
        of rows (real LanceDB infers the schema — including the vector column
        dimension — from real rows, never from an empty data list).
        """
        if self._table_name in self._db.table_names():
            return self._db.open_table(self._table_name)
        return None

    def sync(self, *, session_id: str, sentences: Sequence[SentenceRecord]) -> None:
        """Embed only the missing sentences; drop rows whose sentence is gone."""
        if session_id != self._session_id:
            raise CrucibleError.input_invalid(
                f"vector index is bound to session {self._session_id!r}, not {session_id!r}"
            )
        table = self._table()
        existing: set[str] = set()
        if table is not None:
            existing = {
                str(row["sentence_id"])
                for row in table.to_arrow().to_pylist()
                if str(row.get("session_id", "")) == session_id
            }
        wanted = {sentence.sentence_id: sentence for sentence in sentences}
        stale = sorted(existing - set(wanted))
        if stale:
            # Stale rows can only exist when the table exists.
            assert table is not None
            quoted = ", ".join(f"'{sid}'" for sid in stale)
            table.delete(f"sentence_id IN ({quoted})")
        missing = [wanted[sid] for sid in sorted(set(wanted) - existing)]
        if not missing:
            return  # nothing to sync; never create an empty table
        vectors = list(self._embedder.embed([sentence.text for sentence in missing]))
        rows = [
            {
                "sentence_id": sentence.sentence_id,
                "chunk_id": sentence.chunk_id,
                "source_id": sentence.source_id,
                "session_id": session_id,
                "sentence_index": sentence.sentence_index,
                "text": sentence.text,
                "vector": [float(value) for value in vector],
            }
            for sentence, vector in zip(missing, vectors, strict=True)
        ]
        if table is None:
            # First sync with data: create the table from the real rows so
            # LanceDB infers the schema (including the vector dimension).
            self._db.create_table(self._table_name, data=rows)
        else:
            table.add(rows)

    def search(self, *, session_id: str, query: str, limit: int) -> list[VectorHit]:
        """Embed the query and return the nearest sentence hits (negated L2)."""
        if session_id != self._session_id:
            raise CrucibleError.input_invalid(
                f"vector index is bound to session {self._session_id!r}, not {session_id!r}"
            )
        table = self._table()
        if table is None:
            return []  # never synced: no table yet, so no hits
        query_vector = [float(value) for value in next(self._embedder.query_embed(query))]
        rows = (
            table.search(query_vector).where(f"session_id = '{session_id}'").limit(limit).to_list()
        )
        return [
            VectorHit(
                sentence_id=str(row["sentence_id"]),
                chunk_id=str(row["chunk_id"]),
                source_id=str(row["source_id"]),
                score=-float(row["_distance"]),
            )
            for row in rows
        ]


def _source_path_map(conn: sqlite3.Connection, session_id: str) -> dict[str, str]:
    """source_id -> session-relative local_path (disk pointer) for a session."""
    rows = conn.execute(
        "SELECT source_id, COALESCE(local_path, '') FROM sources WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    return {str(row[0]): str(row[1]) for row in rows}


def _group_by_chunk(
    scored: Sequence[tuple[SentenceRecord, float]],
    chunks_by_id: dict[str, Chunk],
    source_paths: dict[str, str],
    limit: int,
) -> list[SemanticChunkHit]:
    """Group scored sentence clues by parent chunk (max score wins).

    Chunks whose id is unknown (stale index rows) are skipped; clues are
    ordered by score descending then sentence_id; hits by score descending
    then chunk_id; the top ``limit`` hits are returned.
    """
    grouped: dict[str, list[tuple[SentenceRecord, float]]] = {}
    for sentence, score in scored:
        grouped.setdefault(sentence.chunk_id, []).append((sentence, score))
    hits: list[SemanticChunkHit] = []
    for chunk_id, clues in grouped.items():
        chunk = chunks_by_id.get(chunk_id)
        if chunk is None:
            continue
        clue_models = [
            SentenceClue(
                sentence_id=sentence.sentence_id,
                sentence_index=sentence.sentence_index,
                score=score,
            )
            for sentence, score in clues
        ]
        clue_models.sort(key=lambda clue: (-clue.score, clue.sentence_id))
        hits.append(
            SemanticChunkHit(
                chunk_id=chunk.chunk_id,
                source_id=chunk.source_id,
                chunk_index=chunk.chunk_index,
                token_count=chunk.token_count,
                score=max(clue.score for clue in clue_models),
                clues=clue_models,
                source_path=source_paths.get(chunk.source_id, ""),
            )
        )
    hits.sort(key=lambda hit: (-hit.score, hit.chunk_id))
    return hits[:limit]


def semantic_search(
    conn: sqlite3.Connection,
    root: Path,
    session_id: str,
    query: str,
    *,
    backend: str = "tfidf",
    limit: int = DEFAULT_SEARCH_LIMIT,
    vector_index: VectorIndex | None = None,
) -> SemanticSearchResult:
    """Sentence-level semantic search grouped by parent chunk.

    ``backend="tfidf"`` (default) is the deterministic base-install
    fallback: pure-Python TF-IDF over the session's derived sentences.
    ``backend="lancedb"`` uses the :class:`VectorIndex` seam: an injected
    index (tests) is used as-is; otherwise the real
    :class:`LanceDbVectorIndex` is constructed AFTER
    :func:`require_vectors_extra` fails fast with
    ``CRUCIBLE_VECTORS_NOT_INSTALLED`` (exit 6) when lancedb/fastembed are
    not importable — before any indexing work. Read-only against state.db.
    """
    _validate_search_input(session_id, query, limit)
    if backend not in SEMANTIC_BACKENDS:
        raise CrucibleError.input_invalid(
            f"unknown semantic backend {backend!r}; expected one of {SEMANTIC_BACKENDS}"
        )
    index: VectorIndex | None = None
    if backend == "lancedb":
        # Resolve the index FIRST: the guard must fire before any corpus work.
        if vector_index is not None:
            index = vector_index  # injected seam (tests): used as-is, no guard
        else:
            require_vectors_extra()  # fail fast BEFORE constructing the backend
            index = LanceDbVectorIndex(root, session_id)
    chunks = _load_session_chunks(conn, session_id)
    chunks_by_id = {chunk.chunk_id: chunk for chunk in chunks}
    source_paths = _source_path_map(conn, session_id)
    sentences = derive_sentences(chunks)
    if backend == "tfidf":
        scored = tfidf_scores(query, sentences)
        return SemanticSearchResult(
            backend="tfidf",
            query=query,
            hits=_group_by_chunk(scored, chunks_by_id, source_paths, limit),
        )
    assert index is not None  # resolved above for the lancedb backend
    index.sync(session_id=session_id, sentences=sentences)
    raw_hits = index.search(
        session_id=session_id, query=query, limit=limit * SENTENCE_POOL_MULTIPLIER
    )
    by_sentence_id = {sentence.sentence_id: sentence for sentence in sentences}
    scored_lancedb: list[tuple[SentenceRecord, float]] = []
    for hit in raw_hits:
        sentence = by_sentence_id.get(hit.sentence_id)
        if sentence is None:
            continue  # stale index row for a since-reindexed sentence
        # Keep every hit: the index already returned its top-k nearest
        # neighbors. LanceDbVectorIndex scores are negated L2 distances
        # (higher = better, always <= 0), so no positive-score filter applies
        # here — the tfidf backend filters its own non-positive cosine scores
        # inside tfidf_scores.
        scored_lancedb.append((sentence, round(hit.score, SEMANTIC_SCORE_DECIMALS)))
    scored_lancedb.sort(key=lambda pair: (-pair[1], pair[0].sentence_id))
    return SemanticSearchResult(
        backend="lancedb",
        query=query,
        hits=_group_by_chunk(scored_lancedb, chunks_by_id, source_paths, limit),
    )


# ---------------------------------------------------------------------------
# chunk_read + the per-agent read_chunks Context Tracker
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChunkRead:
    """One chunk returned by :func:`chunk_read` (raw text; see module notes).

    ``text`` is the RAW stored chunk text. Tool/CLI outputs that surface it
    must wrap it with :func:`crucible.security.wrap_untrusted` (the MCP
    layer does); storage in ``corpus_chunks`` stays raw by design.
    """

    chunk_id: str
    source_id: str
    chunk_index: int
    token_count: int
    text: str
    already_read: bool


@dataclass(frozen=True)
class ChunkReadResult:
    """The chunk_read return: requested chunk + same-source neighbors + totals."""

    chunk: ChunkRead
    neighbors: list[ChunkRead]
    agent_tokens_read: int


def read_record_id_for(session_id: str, agent_id: str, source_id: str, chunk_index: int) -> str:
    """Deterministic read-record id: ``rc-<sha256(session\\nagent\\nsrc\\nidx)[:16]>``."""
    material = chr(10).join([session_id, agent_id, source_id, str(chunk_index)])
    return f"rc-{sha256_hex(material)[:16]}"


def agent_tokens_read(conn: sqlite3.Connection, session_id: str, agent_id: str) -> int:
    """The agent's total recorded read tokens in the session (read-only SUM)."""
    row = conn.execute(
        "SELECT COALESCE(SUM(token_count), 0) FROM read_chunks "
        "WHERE session_id = ? AND agent_id = ?",
        (session_id, agent_id),
    ).fetchone()
    return int(row[0])


def _load_chunk_row(conn: sqlite3.Connection, session_id: str, chunk_id: str) -> Chunk | None:
    """One chunk row of a session (read-only); None when unknown."""
    row = conn.execute(
        "SELECT chunk_id, source_id, chunk_index, token_count, text, sha256 "
        "FROM corpus_chunks WHERE session_id = ? AND chunk_id = ?",
        (session_id, chunk_id),
    ).fetchone()
    if row is None:
        return None
    return Chunk(
        chunk_id=str(row[0]),
        source_id=str(row[1]),
        chunk_index=int(row[2]),
        token_count=int(row[3]),
        text=str(row[4]),
        sha256=str(row[5]),
    )


def chunk_read(
    conn: sqlite3.Connection,
    session_id: str,
    chunk_id: str,
    *,
    agent_id: str,
    now: Callable[[], str] = utcnow_iso,
) -> ChunkReadResult:
    """Read one chunk plus its +/- 1 same-source neighbors, with tracking.

    Every RETURNED chunk (the requested one and each existing neighbor) is
    recorded in the per-agent ``read_chunks`` Context Tracker inside ONE
    ``BEGIN IMMEDIATE`` transaction. Duplicate policy (deterministic): a
    chunk this agent already read is returned with ``already_read=True``
    and inserts NO new row (``INSERT OR IGNORE`` on the
    ``UNIQUE(session_id, agent_id, source_id, chunk_index)`` constraint,
    so concurrent re-reads are race-safe), which means the agent's summed
    ``token_count`` never double-counts re-reads. Neighbors never cross
    source boundaries. Unknown chunk ids and blank agent ids raise
    ``CRUCIBLE_INPUT_INVALID``.
    """
    validate_session_id(session_id)
    if not agent_id.strip():
        raise CrucibleError.input_invalid("agent_id must not be blank")
    with write_transaction(conn):
        chunk = _load_chunk_row(conn, session_id, chunk_id)
        if chunk is None:
            raise CrucibleError.input_invalid(
                f"unknown chunk id {chunk_id!r} in session {session_id!r}; "
                "index a source first (crucible_corpus action='index')"
            )
        neighbor_rows = conn.execute(
            "SELECT chunk_id, source_id, chunk_index, token_count, text, sha256 "
            "FROM corpus_chunks WHERE session_id = ? AND source_id = ? "
            "AND chunk_index IN (?, ?) ORDER BY chunk_index ASC",
            (session_id, chunk.source_id, chunk.chunk_index - 1, chunk.chunk_index + 1),
        ).fetchall()
        stamp = now()

        def record(row: Chunk) -> ChunkRead:
            cursor = conn.execute(
                "INSERT OR IGNORE INTO read_chunks (chunk_id, session_id, agent_id, "
                "source_id, chunk_index, sha256, read_at, token_count) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    read_record_id_for(session_id, agent_id, row.source_id, row.chunk_index),
                    session_id,
                    agent_id,
                    row.source_id,
                    row.chunk_index,
                    row.sha256,
                    stamp,
                    row.token_count,
                ),
            )
            return ChunkRead(
                chunk_id=row.chunk_id,
                source_id=row.source_id,
                chunk_index=row.chunk_index,
                token_count=row.token_count,
                text=row.text,
                already_read=cursor.rowcount == 0,
            )

        requested = record(chunk)
        neighbors = [
            record(
                Chunk(
                    chunk_id=str(row[0]),
                    source_id=str(row[1]),
                    chunk_index=int(row[2]),
                    token_count=int(row[3]),
                    text=str(row[4]),
                    sha256=str(row[5]),
                )
            )
            for row in neighbor_rows
        ]
        total = agent_tokens_read(conn, session_id, agent_id)
    return ChunkReadResult(chunk=requested, neighbors=neighbors, agent_tokens_read=total)


# ---------------------------------------------------------------------------
# The real fetch.CorpusIndexer (M3 wiring)
# ---------------------------------------------------------------------------


def strip_outer_untrusted_markers(text: str) -> str:
    """Remove exactly ONE outer ``wrap_untrusted`` marker pair when present.

    The fetched file's markers are container metadata, not content, so they
    are stripped before chunking (chunk text is stored raw). Only the
    outermost first/last lines are removed — a forged marker line inside a
    RAW file stays in the text and is neutralized later by
    :func:`crucible.security.wrap_untrusted` when the chunk is surfaced.
    Trailing blank lines after the END marker are tolerated.
    """
    lines = text.split("\n")
    while lines and lines[-1] == "":
        lines.pop()
    if len(lines) >= 2 and lines[0] == BEGIN_MARKER and lines[-1] == END_MARKER:
        return "\n".join(lines[1:-1])
    return text


class SqliteCorpusIndexer:
    """The real :class:`crucible.fetch.CorpusIndexer`: chunk + index a fetch.

    Called by :func:`crucible.fetch.fetch_url` after the fetched markdown
    file is written and the source row upserted. Reads the session-relative
    ``local_path`` fail-closed (:func:`crucible.paths.resolve_within_root`
    anchored at the session dir), strips one outer untrusted-marker pair,
    and replaces the source's chunks via :func:`index_source_text` (one
    write transaction). ``NoOpCorpusIndexer`` remains the fetch default for
    flows that must not index; session flows (the MCP tools) pass this one.
    """

    def __init__(
        self,
        conn: sqlite3.Connection,
        root: Path,
        *,
        now: Callable[[], str] = utcnow_iso,
    ) -> None:
        self._conn = conn
        self._root = root
        self._now = now

    def index_source(
        self, *, session_id: str, source_id: str, local_path: str, sha256: str
    ) -> None:
        """Chunk + index one fetched source file (the fetch.py seam signature)."""
        validate_session_id(session_id)
        layout = session_dir(self._root, session_id)
        path = resolve_within_root(layout, local_path)
        if not path.is_file():
            raise CrucibleError.input_invalid(f"{local_path}: fetched file not found")
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise CrucibleError.input_invalid(f"{local_path}: unreadable as UTF-8 text") from exc
        index_source_text(
            self._conn,
            session_id,
            source_id,
            strip_outer_untrusted_markers(text),
            now=self._now,
        )


__all__ = [
    "DEFAULT_EMBED_MODEL",
    "DEFAULT_SEARCH_LIMIT",
    "KEYWORD_SCORE_DECIMALS",
    "MAX_SEARCH_LIMIT",
    "PARENT_CHUNK_TOKENS",
    "SEMANTIC_BACKENDS",
    "SEMANTIC_SCORE_DECIMALS",
    "SENTENCE_POOL_MULTIPLIER",
    "Chunk",
    "ChunkHit",
    "ChunkRead",
    "ChunkReadResult",
    "LanceDbVectorIndex",
    "SemanticChunkHit",
    "SemanticSearchResult",
    "SentenceClue",
    "SentenceRecord",
    "SqliteCorpusIndexer",
    "VectorHit",
    "VectorIndex",
    "agent_tokens_read",
    "chunk_id_for",
    "chunk_read",
    "chunk_source_text",
    "chunk_text",
    "count_tokens",
    "derive_sentences",
    "index_source_text",
    "keyword_search",
    "read_record_id_for",
    "require_vectors_extra",
    "semantic_search",
    "sentence_id_for",
    "split_sentences",
    "strip_outer_untrusted_markers",
    "tfidf_scores",
]
