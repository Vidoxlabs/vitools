"""Disk cache tests (RFC 4.2 Stage 0; correction 26).

Cache hit, edited note (sha256 mismatch -> cache MISS), force_refresh,
language mismatch, and heading lines returned on a hit.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from yt_md.pipeline import TranscribeOptions, Transcriber
from ytmd_testkit import (
    VIDEO_ID,
    FakeCaptionProvider,
    FakeMediaExtractor,
    FakeWhisperBackend,
    make_caption_result,
    make_metadata,
    make_workspace,
)


def make_transcriber(
    workspace: Path,
) -> tuple[Transcriber, FakeCaptionProvider, FakeMediaExtractor]:
    captions = FakeCaptionProvider(result=make_caption_result())
    media = FakeMediaExtractor(metadata=make_metadata())
    transcriber = Transcriber(
        caption_provider=captions,
        media_extractor=media,
        whisper_backend=FakeWhisperBackend(),
        env={"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
    )
    return transcriber, captions, media


def test_second_run_is_a_cache_hit(workspace: Path) -> None:
    transcriber, captions, media = make_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    first = transcriber.transcribe(options)
    assert first.cache_hit is False
    calls_after_first = len(captions.fetch_calls)

    second = transcriber.transcribe(options)
    assert second.cache_hit is True
    assert second.output_path == first.output_path
    assert second.sha256 == first.sha256
    assert second.extraction_tier == first.extraction_tier
    assert len(captions.fetch_calls) == calls_after_first  # no re-extraction
    assert len(media.metadata_calls) == 1


def test_cache_hit_returns_chapter_heading_lines(workspace: Path) -> None:
    transcriber, _, _ = make_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    first = transcriber.transcribe(options)
    second = transcriber.transcribe(options)
    assert second.cache_hit is True
    assert [c.heading_line for c in second.chapters] == [c.heading_line for c in first.chapters]
    assert [c.title for c in second.chapters] == [c.title for c in first.chapters]
    # The heading lines point at the actual chapter headings in the file.
    lines = Path(first.output_path).read_text(encoding="utf-8").splitlines()
    for chapter in second.chapters:
        assert lines[chapter.heading_line - 1].startswith("## ")
        assert chapter.title in lines[chapter.heading_line - 1]


def test_edited_note_is_a_cache_miss(workspace: Path) -> None:
    """A sha256 mismatch between frontmatter and body means cache MISS."""
    transcriber, captions, _ = make_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    first = transcriber.transcribe(options)
    note_path = Path(first.output_path)
    note_path.write_text(
        note_path.read_text(encoding="utf-8") + "\nuser edited this note\n",
        encoding="utf-8",
    )

    calls_before = len(captions.fetch_calls)
    third = transcriber.transcribe(options)
    assert third.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1  # re-extracted


def test_force_refresh_bypasses_cache(workspace: Path) -> None:
    transcriber, captions, _ = make_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    transcriber.transcribe(options)
    calls_before = len(captions.fetch_calls)
    refreshed = transcriber.transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", force_refresh=True)
    )
    assert refreshed.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1


def test_language_mismatch_is_a_cache_miss(workspace: Path) -> None:
    transcriber, captions, _ = make_transcriber(workspace)
    transcriber.transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", languages=["en"])
    )
    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", languages=["de"])
    )
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1


def test_asr_cached_note_misses_when_max_tier_captions(workspace: Path) -> None:
    """An ASR-tier note does not satisfy a captions-only request."""
    from yt_md.errors import YtMdError
    from ytmd_testkit import FakeWhisperBackend, make_asr_result

    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result())
    transcriber = Transcriber(
        caption_provider=captions,
        media_extractor=media,
        whisper_backend=asr,
        env={"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
    )
    first = transcriber.transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
    )
    assert first.extraction_tier.startswith("asr_")

    # A captions-only request must not be served the ASR note from cache.
    captions.error = None
    captions.result = make_caption_result()
    second = transcriber.transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="captions")
    )
    assert second.cache_hit is False
    assert second.extraction_tier == "captions_manual"


def test_corrupt_cache_file_is_ignored(workspace: Path) -> None:
    transcriber, captions, _ = make_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    transcriber.transcribe(options)
    note_path = next((workspace / "notes").glob(f"{VIDEO_ID}-*.md"))
    note_path.write_text("not a note at all\n", encoding="utf-8")
    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1


def test_malformed_yaml_note_is_a_cache_miss(workspace: Path) -> None:
    """A hand-dropped note with invalid YAML frontmatter is a cache MISS, not a crash.

    Regression: the cache reader caught only (ValueError, OSError), so a
    yaml.ScannerError/ParserError from a malformed note escaped and crashed the
    run (CLI exit 1 / non-ToolError over MCP). yaml.YAMLError is now caught and
    treated as a cache miss.
    """
    transcriber, captions, _ = make_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    transcriber.transcribe(options)  # create a valid note first
    note_path = next((workspace / "notes").glob(f"{VIDEO_ID}-*.md"))
    # Well-delimited frontmatter whose YAML is invalid (unclosed flow sequence)
    # so the failure comes from yaml.safe_load, not the structural checks.
    note_path.write_text(
        '---\nschema_version: "1.0"\nbad: [unclosed\n---\nbody text\n',
        encoding="utf-8",
    )
    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1  # re-extracted, no crash


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A temporary workspace directory (never the home folder or a root)."""
    return make_workspace(tmp_path)
