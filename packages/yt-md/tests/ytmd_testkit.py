"""Shared offline fixtures and Protocol fakes for the yt-md test suite.

Everything here is deterministic and fully offline: no network, no model
downloads, no real transcripts. Author names are neutral and URLs use
example.com per the repository's fixture hygiene rules.
"""

from __future__ import annotations

import json
import struct
import wave
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from yt_md.asr import SpeechStatus
from yt_md.models import AsrResult, CaptionLanguages, CaptionResult, Segment, VideoMetadata

FIXTURES_DIR = Path(__file__).parent / "fixtures"
REPO_ROOT = Path(__file__).parents[3]
NOTE_SCHEMA_PATH = REPO_ROOT / "schemas" / "yt-md-note.schema.json"

VIDEO_ID = "dQw4w9WgXcQ"


def load_fixture(name: str) -> Any:
    """Load a JSON fixture from tests/fixtures/."""
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def make_segments(count: int = 12, step: float = 5.0) -> list[Segment]:
    """Deterministic segments: 5 s apart, 4 s long, neutral lorem text."""
    return [
        Segment(
            start=i * step,
            end=i * step + 4.0,
            text=f"utterance number {i} about example topic",
        )
        for i in range(count)
    ]


def write_tiny_wav(path: Path, seconds: float = 0.25, rate: int = 16000) -> Path:
    """Synthesize a tiny mono WAV with stdlib wave+struct (no downloads)."""
    frames = bytearray()
    total = int(seconds * rate)
    for i in range(total):
        # A quiet deterministic ramp; content is irrelevant, shape is not.
        sample = int(1000 * ((i % 100) / 100.0))
        frames += struct.pack("<h", sample)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(frames))
    return path


class FakeCaptionProvider:
    """CaptionProvider fake with programmable behavior and call counting."""

    def __init__(
        self,
        result: CaptionResult | None = None,
        error: Exception | None = None,
        languages: CaptionLanguages | None = None,
    ) -> None:
        self.result = result
        self.error = error
        self.languages = languages or CaptionLanguages(manual=["en"], generated=[])
        self.fetch_calls: list[tuple[str, list[str], bool]] = []
        self.list_calls: list[str] = []

    def fetch_captions(
        self, video_id: str, languages: list[str], allow_translation: bool
    ) -> CaptionResult:
        self.fetch_calls.append((video_id, list(languages), allow_translation))
        if self.error is not None:
            raise self.error
        if self.result is None:
            raise AssertionError("FakeCaptionProvider has no result and no error")
        return self.result

    def list_languages(self, video_id: str) -> CaptionLanguages:
        self.list_calls.append(video_id)
        if self.error is not None:
            raise self.error
        return self.languages


class FakeMediaExtractor:
    """MediaExtractor fake; audio_session uses a real TemporaryDirectory."""

    def __init__(
        self, metadata: VideoMetadata | None = None, error: Exception | None = None
    ) -> None:
        self.metadata = metadata
        self.error = error
        self.metadata_calls: list[str] = []
        self.audio_dirs: list[Path] = []

    def fetch_metadata(self, video_id: str) -> VideoMetadata:
        self.metadata_calls.append(video_id)
        if self.error is not None:
            raise self.error
        if self.metadata is None:
            raise AssertionError("FakeMediaExtractor has no metadata and no error")
        return self.metadata

    @contextmanager
    def audio_session(self, video_id: str) -> Iterator[Path]:
        import tempfile

        with tempfile.TemporaryDirectory(prefix="yt_md_") as tmp:
            work_dir = Path(tmp)
            self.audio_dirs.append(work_dir)
            wav = write_tiny_wav(work_dir / "audio.wav")
            yield wav


class FakeWhisperBackend:
    """WhisperBackend fake with programmable output and call counting.

    ``status`` programs the round-2 M2 ``speech_status()`` probe; it defaults
    to ``"installed"`` so existing ASR-path tests keep their meaning, and
    tests for the YT_ASR_NOT_INSTALLED pre-download check pass
    ``"not_installed"``.
    """

    def __init__(
        self,
        result: AsrResult | None = None,
        error: Exception | None = None,
        status: SpeechStatus = "installed",
    ) -> None:
        self.result = result
        self.error = error
        self.status = status
        self.calls: list[tuple[Path, str | None, str | None]] = []

    def speech_status(self) -> SpeechStatus:
        return self.status

    def transcribe(self, wav_path: Path, model_id: str | None, language: str | None) -> AsrResult:
        self.calls.append((wav_path, model_id, language))
        if self.error is not None:
            raise self.error
        if self.result is None:
            raise AssertionError("FakeWhisperBackend has no result and no error")
        return self.result


def make_metadata(video_id: str = VIDEO_ID, chapters: bool = True) -> VideoMetadata:
    """Deterministic metadata with neutral authorship."""
    from yt_md.models import Chapter

    return VideoMetadata(
        video_id=video_id,
        title="Example Tutorial for Testing",
        channel="Example Channel",
        upload_date="2026-01-15",
        duration_seconds=3600,
        chapters=(
            [
                Chapter(title="Introduction", start_seconds=0.0),
                Chapter(title="Main Topic", start_seconds=30.0),
            ]
            if chapters
            else []
        ),
        webpage_url=f"https://www.youtube.com/watch?v={video_id}",
    )


def make_caption_result(segments: list[Segment] | None = None) -> CaptionResult:
    return CaptionResult(
        segments=segments if segments is not None else make_segments(),
        language="en",
        source_language="en",
        is_translated=False,
        tier="captions_manual",
    )


def make_asr_result(segments: list[Segment] | None = None) -> AsrResult:
    return AsrResult(
        segments=segments if segments is not None else make_segments(),
        model="large-v3-turbo",
        tier="asr_faster_whisper",
        language="en",
    )


# ---------------------------------------------------------------------------
# Fixture helpers (registered as fixtures inside each test module; the
# package-root conftest.py handles env scrubbing only — see docs/decisions.md)
# ---------------------------------------------------------------------------


def make_workspace(tmp_path: Path) -> Path:
    """A temporary workspace directory (never the home folder or a root)."""
    root = tmp_path / "workspace"
    root.mkdir()
    return root


def load_note_schema() -> dict[str, Any]:
    """The repo's yt-md-note JSON schema, loaded from schemas/."""
    return json.loads(NOTE_SCHEMA_PATH.read_text(encoding="utf-8"))
