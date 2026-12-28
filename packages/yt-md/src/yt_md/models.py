"""Shared data types for the yt-md pipeline (RFC Sections 4.2-4.3)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

ExtractionTier = Literal[
    "captions_manual",
    "captions_generated",
    "captions_translated",
    "asr_mlx_whisper",
    "asr_faster_whisper",
]

CAPTION_TIERS: tuple[ExtractionTier, ...] = (
    "captions_manual",
    "captions_generated",
    "captions_translated",
)
ASR_TIERS: tuple[ExtractionTier, ...] = ("asr_mlx_whisper", "asr_faster_whisper")

#: Shared defaults (kept in this stdlib-only module so the CLI can parse
#: ``--version``/``--help`` without importing pydantic or any heavy dependency).
DEFAULT_LANGUAGES: list[str] = ["en", "en-US", "en-GB"]
DEFAULT_OUTPUT_DIR = "./notes/transcripts"

#: Default pause between two processed videos in ``yt-md batch`` (round-3 M2).
#: 1.0 s is a small, sensible pace that reduces per-IP block risk without
#: making large batches tedious; override with ``--delay-seconds``.
DEFAULT_BATCH_DELAY_SECONDS = 1.0

#: Schema pattern for a note's ``upload_date`` (schemas/yt-md-note.schema.json).
UPLOAD_DATE_PATTERN = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
_UPLOAD_DATE_RE = re.compile(UPLOAD_DATE_PATTERN)
#: Fallback upload date when metadata yields no schema-valid value.
UNKNOWN_UPLOAD_DATE = "1970-01-01"


def normalize_upload_date(raw: object) -> str:
    """Return a schema-valid ``YYYY-MM-DD`` upload date or the epoch fallback.

    Accepts yt-dlp's compact ``YYYYMMDD`` or an already-shaped ``YYYY-MM-DD``.
    Anything that does not match the note schema's ``^[0-9]{4}-[0-9]{2}-[0-9]{2}$``
    pattern (for example ``aaaa-bb-cc``) falls back to ``1970-01-01`` so emitted
    frontmatter always validates against the schema. Shared by the metadata
    boundary (media.py) and the note writer (formatter.py) so both enforce the
    same rule from one definition.
    """
    text = str(raw or "").strip()
    if len(text) == 8 and text.isdigit():
        text = f"{text[0:4]}-{text[4:6]}-{text[6:8]}"
    if _UPLOAD_DATE_RE.fullmatch(text):
        return text
    return UNKNOWN_UPLOAD_DATE


@dataclass(frozen=True)
class Segment:
    """One transcript utterance with start/end offsets in seconds."""

    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Chapter:
    """A creator-supplied chapter (or a synthetic window)."""

    title: str
    start_seconds: float


@dataclass(frozen=True)
class VideoMetadata:
    """Non-downloading metadata about a video (yt-dlp ``sanitize_info``)."""

    video_id: str
    title: str
    channel: str
    upload_date: str  # YYYY-MM-DD
    duration_seconds: int
    chapters: list[Chapter] = field(default_factory=list)
    webpage_url: str = ""


@dataclass(frozen=True)
class CaptionResult:
    """The resolved caption track plus its provenance."""

    segments: list[Segment]
    language: str
    source_language: str
    is_translated: bool
    tier: ExtractionTier


@dataclass(frozen=True)
class CaptionLanguages:
    """Language codes available on a video, split by track kind."""

    manual: list[str]
    generated: list[str]


@dataclass(frozen=True)
class AsrResult:
    """Local Whisper output plus the backend that produced it."""

    segments: list[Segment]
    model: str
    tier: ExtractionTier
    language: str
