"""Pipeline tier orchestration tests (RFC 4.2; build-prompt Part 7).

Fully offline via the three Protocol seams: caption fallback into speech,
metadata-failure fallback, ephemeral audio cleanup after a crash, and the
max_tier="captions" policy.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from yt_md.errors import YtMdError
from yt_md.media import YtDlpMediaExtractor
from yt_md.models import CaptionResult, Segment
from yt_md.pipeline import TranscribeOptions, Transcriber
from ytmd_testkit import (
    VIDEO_ID,
    FakeCaptionProvider,
    FakeMediaExtractor,
    FakeWhisperBackend,
    make_asr_result,
    make_caption_result,
    make_metadata,
    make_segments,
    make_workspace,
)


def make_transcriber(
    workspace: Path,
    captions: FakeCaptionProvider,
    media: FakeMediaExtractor,
    asr: FakeWhisperBackend,
) -> Transcriber:
    return Transcriber(
        caption_provider=captions,
        media_extractor=media,
        whisper_backend=asr,
        env={"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
    )


def test_captions_tier_happy_path(workspace: Path) -> None:
    captions = FakeCaptionProvider(result=make_caption_result())
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend()
    result = make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    assert result.cache_hit is False
    assert result.extraction_tier == "captions_manual"
    assert result.asr_model is None
    assert result.language == "en"
    assert asr.calls == []  # ASR never invoked when captions succeed
    assert Path(result.output_path).exists()
    assert result.word_count > 0
    assert result.estimated_tokens == -(-result.word_count * 13 // 10)  # ceil(w * 1.3)
    assert len(result.sha256) == 64
    assert result.inline_preview is not None and len(result.inline_preview) <= 2000


def test_fallback_to_speech_when_captions_unavailable_and_max_tier_asr(
    workspace: Path,
) -> None:
    captions = FakeCaptionProvider(
        error=YtMdError.captions_unavailable("no track for requested languages")
    )
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result())
    result = make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
    )
    assert result.extraction_tier == "asr_faster_whisper"
    assert result.asr_model == "large-v3-turbo"
    assert len(asr.calls) == 1
    assert any("falling back to local ASR" in warning for warning in result.warnings)
    assert Path(result.output_path).exists()


def test_ip_blocked_captions_fall_back_to_asr_with_warning(workspace: Path) -> None:
    captions = FakeCaptionProvider(error=YtMdError.ip_blocked("blocked"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result())
    result = make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
    )
    assert result.extraction_tier == "asr_faster_whisper"
    assert any("YT_IP_BLOCKED" in warning for warning in result.warnings)


def test_captions_unavailable_is_fatal_when_max_tier_captions(workspace: Path) -> None:
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result())
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="captions")
        )
    assert excinfo.value.code == "YT_CAPTIONS_UNAVAILABLE"
    assert excinfo.value.exit_code == 4
    assert asr.calls == []


def test_ip_blocked_is_fatal_when_max_tier_captions(workspace: Path) -> None:
    captions = FakeCaptionProvider(error=YtMdError.ip_blocked("blocked"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result())
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="captions")
        )
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert excinfo.value.exit_code == 5


def test_metadata_failure_falls_back_to_placeholder_title(workspace: Path) -> None:
    """Non-fatal metadata challenge failure while captions succeed (RFC 4.2)."""
    captions = FakeCaptionProvider(result=make_caption_result())
    media = FakeMediaExtractor(error=YtMdError.video_unavailable("challenge failed"))
    asr = FakeWhisperBackend()
    result = make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    assert result.title == f"YouTube Video {VIDEO_ID}"
    assert result.channel == "Unknown channel"
    assert any("metadata extraction failed" in warning for warning in result.warnings)
    assert result.extraction_tier == "captions_manual"


def test_asr_failure_propagates_as_exit_7(workspace: Path) -> None:
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(error=YtMdError.asr_failed("model load failed"))
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
        )
    assert excinfo.value.code == "YT_ASR_FAILED"
    assert excinfo.value.exit_code == 7


def test_temporary_audio_deleted_after_a_crash(workspace: Path) -> None:
    """The ephemeral WAV directory is unlinked even when ASR crashes."""
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(error=RuntimeError("simulated crash inside ASR"))
    with pytest.raises(RuntimeError):
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
        )
    assert media.audio_dirs, "the fake extractor should have created a temp dir"
    for audio_dir in media.audio_dirs:
        assert not audio_dir.exists(), f"temporary audio dir {audio_dir} was not cleaned up"


def test_real_audio_session_cleans_up_on_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    """The real YtDlpMediaExtractor.audio_session removes its temp dir on crash."""
    extractor = YtDlpMediaExtractor()
    recorded: list[Path] = []

    def fake_extract(self: YtDlpMediaExtractor, video_id: str, work_dir: Path) -> Path:
        recorded.append(work_dir)
        (work_dir / "audio.wav").write_bytes(b"RIFFfake")
        raise RuntimeError("simulated crash during extraction")

    monkeypatch.setattr(YtDlpMediaExtractor, "_extract_audio", fake_extract)
    with pytest.raises(RuntimeError), extractor.audio_session(VIDEO_ID):
        pass
    assert recorded
    assert not recorded[0].exists()


def test_real_audio_session_requires_ffmpeg(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without ffmpeg on PATH the real extractor raises YT_MISSING_FFMPEG."""
    monkeypatch.setattr("shutil.which", lambda name: None)
    extractor = YtDlpMediaExtractor()
    with pytest.raises(YtMdError) as excinfo, extractor.audio_session(VIDEO_ID):
        pass
    assert excinfo.value.code == "YT_MISSING_FFMPEG"
    assert excinfo.value.exit_code == 6


def test_empty_transcript_rejected(workspace: Path) -> None:
    captions = FakeCaptionProvider(
        result=CaptionResult(
            segments=[],
            language="en",
            source_language="en",
            is_translated=False,
            tier="captions_manual",
        )
    )
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend()
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
        )
    assert excinfo.value.code == "YT_CAPTIONS_UNAVAILABLE"


def test_duration_derived_from_segments_when_metadata_lacks_it(workspace: Path) -> None:
    captions = FakeCaptionProvider(result=make_caption_result(make_segments(count=4, step=10.0)))
    metadata = make_metadata()
    object.__setattr__(metadata, "duration_seconds", 0)
    media = FakeMediaExtractor(metadata=metadata)
    asr = FakeWhisperBackend()
    result = make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    # Last segment ends at 3*10 + 4 = 34 s.
    assert result.duration_seconds == 34


def test_metadata_command_returns_languages(workspace: Path) -> None:
    from yt_md.models import CaptionLanguages

    captions = FakeCaptionProvider(
        result=make_caption_result(),
        languages=CaptionLanguages(manual=["en", "fr"], generated=["en"]),
    )
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend()
    result = make_transcriber(workspace, captions, media, asr).metadata(VIDEO_ID)
    assert result.video_id == VIDEO_ID
    assert result.manual_caption_languages == ["en", "fr"]
    assert result.generated_caption_languages == ["en"]
    assert result.chapter_count == 2
    assert result.chapters == ["Introduction", "Main Topic"]


def test_metadata_command_propagates_errors(workspace: Path) -> None:
    captions = FakeCaptionProvider(error=YtMdError.ip_blocked("blocked"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend()
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).metadata(VIDEO_ID)
    assert excinfo.value.code == "YT_IP_BLOCKED"


def test_invalid_url_rejected_before_any_provider_call(workspace: Path) -> None:
    captions = FakeCaptionProvider(result=make_caption_result())
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend()
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id="-badinput00", output_dir="notes")
        )
    assert excinfo.value.code == "YT_INVALID_URL"
    assert captions.fetch_calls == []
    assert media.metadata_calls == []


def test_whisper_model_override_passed_through(workspace: Path) -> None:
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result())
    make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", whisper_model="tiny-example")
    )
    assert asr.calls[0][1] == "tiny-example"


def test_language_hint_is_none_for_asr(workspace: Path) -> None:
    """ASR auto-detects language; a wrong hint must never be forced."""
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result())
    make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", languages=["de"])
    )
    assert asr.calls[0][2] is None


def test_segments_sorted_into_chapters(workspace: Path) -> None:
    """Segments before/after chapter starts land under the right headings."""
    segments = [
        Segment(start=0.0, end=4.0, text="intro words here"),
        Segment(start=35.0, end=39.0, text="main topic words here"),
    ]
    captions = FakeCaptionProvider(result=make_caption_result(segments))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend()
    result = make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    assert [chapter.title for chapter in result.chapters] == ["Introduction", "Main Topic"]
    body = Path(result.output_path).read_text(encoding="utf-8")
    intro_at = body.index("## 00:00:00 — Introduction")
    main_at = body.index("## 00:00:30 — Main Topic")
    assert intro_at < body.index("intro words here") < main_at
    assert main_at < body.index("main topic words here")


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A temporary workspace directory (never the home folder or a root)."""
    return make_workspace(tmp_path)


# --- Round-2 M2: the [asr] speech extra pre-download check -------------------


def test_asr_not_installed_fails_fast_before_any_download(workspace: Path) -> None:
    """Captions missing + max_tier=asr + speech absent -> exit 6, NO download."""
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result(), status="not_installed")
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
        )
    assert excinfo.value.code == "YT_ASR_NOT_INSTALLED"
    assert excinfo.value.exit_code == 6
    assert media.audio_dirs == [], "no audio session may start when speech is absent"
    assert asr.calls == []
    assert "[asr]" in excinfo.value.remediation


def test_asr_not_installed_also_covers_ip_blocked_fallback(workspace: Path) -> None:
    """Behavior changed by the 2026-12-27 owner report fix: an IP block is the
    root cause and is surfaced as YT_IP_BLOCKED (exit 5) with the missing-extra
    detail chained in the message — installing the extra would not help until
    the block clears. The no-download guarantee is preserved and asserted."""
    captions = FakeCaptionProvider(error=YtMdError.ip_blocked("blocked"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result(), status="not_installed")
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
        )
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert excinfo.value.exit_code == 5
    assert "YT_ASR_NOT_INSTALLED" in excinfo.value.message
    assert media.audio_dirs == [], "no audio download may be attempted"


def test_captions_max_tier_unaffected_by_absent_speech(workspace: Path) -> None:
    """max_tier=captions never consults the speech probe: exit 4 as before."""
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result(), status="not_installed")
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="captions")
        )
    assert excinfo.value.code == "YT_CAPTIONS_UNAVAILABLE"
    assert excinfo.value.exit_code == 4
    assert asr.calls == []


def test_captions_success_needs_no_speech_extra(workspace: Path) -> None:
    """The base install transcribes fine when captions exist, speech absent."""
    captions = FakeCaptionProvider(result=make_caption_result())
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(status="not_installed")
    result = make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
    )
    assert result.extraction_tier == "captions_manual"
    assert asr.calls == []
    assert media.audio_dirs == []


def test_speech_present_proceeds_to_asr_path(workspace: Path) -> None:
    """Speech installed -> the ASR fallback runs exactly as before."""
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(result=make_asr_result(), status="installed")
    result = make_transcriber(workspace, captions, media, asr).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
    )
    assert result.extraction_tier == "asr_faster_whisper"
    assert len(asr.calls) == 1
    assert len(media.audio_dirs) == 1


def test_unsupported_platform_keeps_existing_flow(workspace: Path) -> None:
    """Intel macOS (unsupported_platform) still reaches the backend's own error.

    Recorded choice (docs/decisions.md): the pre-download check fires only on
    "not_installed"; an unsupported platform keeps the pre-M2 behavior where
    the backend raises YT_ASR_FAILED with the platform explanation.
    """
    captions = FakeCaptionProvider(error=YtMdError.captions_unavailable("none"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(
        error=YtMdError.asr_failed("local ASR is not supported on Intel macOS"),
        status="unsupported_platform",
    )
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
        )
    assert excinfo.value.code == "YT_ASR_FAILED"
    assert excinfo.value.exit_code == 7


def test_ip_blocked_root_cause_survives_failed_asr_fallback(workspace: Path) -> None:
    """Owner report 2026-12-27: with max_tier="asr" an IP block must not be
    masked by a generic fallback error — the user needs the block guidance."""
    captions = FakeCaptionProvider(error=YtMdError.ip_blocked("blocked"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(error=YtMdError.asr_failed("audio download failed"))
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
        )
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert excinfo.value.exit_code == 5
    assert "ASR fallback" in excinfo.value.message
    assert "YT_ASR_FAILED" in excinfo.value.message


def test_ip_blocked_root_cause_survives_missing_speech_extra(workspace: Path) -> None:
    """With max_tier="asr" and no [asr] extra, an IP block is still the root
    cause: installing the extra would not help until the block clears."""
    captions = FakeCaptionProvider(error=YtMdError.ip_blocked("blocked"))
    media = FakeMediaExtractor(metadata=make_metadata())
    asr = FakeWhisperBackend(status="not_installed")
    with pytest.raises(YtMdError) as excinfo:
        make_transcriber(workspace, captions, media, asr).transcribe(
            TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", max_tier="asr")
        )
    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert excinfo.value.exit_code == 5
    assert "YT_ASR_NOT_INSTALLED" in excinfo.value.message
