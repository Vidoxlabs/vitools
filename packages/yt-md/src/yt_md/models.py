"""Shared data types for the yt-md pipeline (RFC Sections 4.2-4.3)."""

from __future__ import annotations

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
