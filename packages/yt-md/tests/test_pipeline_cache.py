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


def set_frontmatter_field(note_path: Path, field: str, raw_value: str) -> None:
    """Replace one frontmatter line's raw value; the body stays byte-identical.

    The sha256 covers only the body (correction 26), so the note still passes
    the hash check and the cache reader reaches field validation.

    Windows subtlety (caught by CI on windows-latest): the note writer emits
    LF bytes on every OS and the stored sha256 is defined over those exact
    bytes. This helper must therefore read and write BYTES, never text mode:
    ``Path.write_text`` on Windows translates every ``\\n`` to CRLF, which
    rewrites the body bytes, breaks the stored sha256, and pushes the note
    down the silent "edited note" miss path (the sha check runs before field
    validation) instead of the invalid-note warning path — so the warning
    assertions failed on Windows only while the miss/re-extraction assertions
    passed. Reading/writing bytes keeps the fixture LF on every OS, the same
    pattern conftest uses for fixtures (``write_bytes``).
    """
    text = note_path.read_bytes().decode("utf-8")
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if line.startswith(f"{field}:"):
            # Preserve the line's original ending (LF from the writer) so only
            # the value changes, never the body bytes.
            ending = "\r\n" if line.endswith("\r\n") else "\n"
            lines[index] = f"{field}: {raw_value}{ending}"
            break
    else:
        raise AssertionError(f"frontmatter field {field!r} not found in {note_path}")
    note_path.write_bytes("".join(lines).encode("utf-8"))


def corrupt_cached_note(
    workspace: Path, transcriber: Transcriber, field: str, raw_value: str
) -> tuple[TranscribeOptions, Path]:
    """Create a valid note via the Protocol seams, then corrupt one field."""
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    first = transcriber.transcribe(options)
    note_path = Path(first.output_path)
    set_frontmatter_field(note_path, field, raw_value)
    return options, note_path


def test_cached_note_with_non_integer_duration_seconds_is_a_miss(workspace: Path) -> None:
    """A parseable note with a bad duration_seconds must not crash the run (A1).

    Regression: the cache reader called int() on the raw frontmatter value, so
    a non-integer string raised ValueError and crashed the run (exit 1)
    instead of re-extracting.
    """
    transcriber, captions, _ = make_transcriber(workspace)
    options, _ = corrupt_cached_note(workspace, transcriber, "duration_seconds", "not-a-number")

    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1  # re-extracted, no crash
    assert any("cached note invalid" in warning for warning in result.warnings)


def test_cached_note_with_negative_duration_seconds_is_a_miss(workspace: Path) -> None:
    """A negative duration_seconds is out of range: MISS, not a hit (A1)."""
    transcriber, captions, _ = make_transcriber(workspace)
    options, _ = corrupt_cached_note(workspace, transcriber, "duration_seconds", "-5")

    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1
    assert any("cached note invalid" in warning for warning in result.warnings)


def test_cached_note_with_negative_word_count_is_a_miss(workspace: Path) -> None:
    """A negative word_count is out of range: MISS, not a hit (A1)."""
    transcriber, captions, _ = make_transcriber(workspace)
    options, _ = corrupt_cached_note(workspace, transcriber, "word_count", "-3")

    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1
    assert any("cached note invalid" in warning for warning in result.warnings)


def test_cached_note_with_float_word_count_is_a_miss(workspace: Path) -> None:
    """A non-integer word_count must not be truncated into a hit (A1)."""
    transcriber, captions, _ = make_transcriber(workspace)
    options, _ = corrupt_cached_note(workspace, transcriber, "word_count", "4.5")

    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1
    assert any("cached note invalid" in warning for warning in result.warnings)


def test_cached_note_with_unknown_extraction_tier_is_a_miss(workspace: Path) -> None:
    """An unknown extraction_tier string is invalid: MISS + warning (A1)."""
    transcriber, captions, _ = make_transcriber(workspace)
    options, _ = corrupt_cached_note(workspace, transcriber, "extraction_tier", "bogus_tier")

    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1
    assert any("cached note invalid" in warning for warning in result.warnings)


def test_cached_note_with_corrupted_chapter_count_is_a_miss(workspace: Path) -> None:
    """A chapter_count that contradicts the body headings is invalid (A1)."""
    transcriber, captions, _ = make_transcriber(workspace)
    options, _ = corrupt_cached_note(workspace, transcriber, "chapter_count", "99")

    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1
    assert any("cached note invalid" in warning for warning in result.warnings)


def test_cached_note_with_wrong_typed_asr_model_is_a_miss(workspace: Path) -> None:
    """NO exception from a cached note may escape as an internal error (A1).

    Regression: asr_model was passed raw into the result model, so a non-string
    value raised a pydantic ValidationError that crashed the run (exit 1).
    """
    transcriber, captions, _ = make_transcriber(workspace)
    options, _ = corrupt_cached_note(workspace, transcriber, "asr_model", "123")

    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1
    assert any("cached note invalid" in warning for warning in result.warnings)


def test_edited_note_miss_stays_silent(workspace: Path) -> None:
    """A user-edited note (sha mismatch) is a normal miss, NOT an invalid note.

    Preservation case: correction 26 semantics must not turn every miss into a
    warning — only unreadable/invalid/out-of-range notes warn.
    """
    transcriber, _, _ = make_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    first = transcriber.transcribe(options)
    note_path = Path(first.output_path)
    # Bytes, not text mode: a text-mode write would translate LF to CRLF on
    # Windows and change more than the intended edit (see set_frontmatter_field).
    note_path.write_bytes(note_path.read_bytes() + b"\nuser edited this note\n")

    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert not any("cached note invalid" in warning for warning in result.warnings)


def test_reextracted_note_is_a_clean_hit_after_invalid_cache(workspace: Path) -> None:
    """Re-extraction overwrites the invalid note; the next run is a clean hit."""
    transcriber, captions, _ = make_transcriber(workspace)
    options, _ = corrupt_cached_note(workspace, transcriber, "duration_seconds", "-5")

    second = transcriber.transcribe(options)
    assert second.cache_hit is False
    assert any("cached note invalid" in warning for warning in second.warnings)

    calls_before = len(captions.fetch_calls)
    third = transcriber.transcribe(options)
    assert third.cache_hit is True
    assert third.warnings == []
    assert len(captions.fetch_calls) == calls_before  # no re-extraction


def test_crlf_converted_note_is_an_edited_note_miss_without_warning(workspace: Path) -> None:
    """A note whose body bytes changed (e.g. LF->CRLF) is an EDITED note: silent miss.

    Locks the correction-26 semantics that the windows-latest CI failure
    exercised: the stored sha256 is defined over the writer's exact LF bytes
    and the reader hashes the body bytes as read. Any body byte change —
    including a text-mode rewrite that translates LF to CRLF on Windows — is
    a hash mismatch, i.e. a silent "edited note" miss (the sha check runs
    before field validation), NOT an invalid-note warning. This is
    intentional tamper-evidence over exact bytes: the reader must NOT
    normalize newlines before hashing. Fixtures that need the invalid-note
    warning path must therefore write bytes and keep the body byte-identical
    (see set_frontmatter_field). Deterministic on every OS: the CRLF bytes
    are constructed explicitly here, not produced by text-mode I/O.
    """
    transcriber, captions, _ = make_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    first = transcriber.transcribe(options)
    note_path = Path(first.output_path)
    # Same logical corruption as the warning-path tests (bad duration_seconds),
    # applied with byte-exact I/O so the body hash still matches...
    set_frontmatter_field(note_path, "duration_seconds", "-5")
    # ...then simulate a Windows text-mode rewrite: every LF becomes CRLF,
    # body included, so the stored sha256 no longer matches the body.
    note_path.write_bytes(note_path.read_bytes().replace(b"\n", b"\r\n"))

    calls_before = len(captions.fetch_calls)
    result = transcriber.transcribe(options)
    assert result.cache_hit is False
    assert len(captions.fetch_calls) == calls_before + 1  # re-extracted
    assert not any("cached note invalid" in warning for warning in result.warnings)


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A temporary workspace directory (never the home folder or a root)."""
    return make_workspace(tmp_path)
