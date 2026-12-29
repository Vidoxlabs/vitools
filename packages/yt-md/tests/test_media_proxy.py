"""Stage 1/3 proxy wiring and yt-dlp IP-block error mapping (round-3 M1, Task 2).

Fully offline: yt-dlp's ``YoutubeDL`` is replaced by a recording fake, ffmpeg
presence and the ffmpeg subprocess are faked, and the caption provider's
``_build_api`` seam returns a scripted fake api. No network I/O occurs.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest
from yt_dlp.utils import DownloadError
from yt_md.captions import YouTubeCaptionProvider
from yt_md.errors import YtMdError
from yt_md.media import YtDlpMediaExtractor
from yt_md.models import CaptionLanguages
from yt_md.pipeline import TranscribeOptions, Transcriber
from yt_md.proxy import ProxySessionResolver
from ytmd_testkit import (
    VIDEO_ID,
    FakeCaptionProvider,
    FakeMediaExtractor,
    FakeWhisperBackend,
    make_asr_result,
    make_metadata,
    make_workspace,
    write_tiny_wav,
)

WEBSHARE_ENV = {
    "YT_MD_WEBSHARE_USER": "test-user",
    "YT_MD_WEBSHARE_PASS": "test-pass",
}
GENERIC_ENV = {"YT_MD_PROXY_URL": "http://proxy.example.com:8080"}
OTHER_VIDEO_ID = "jNQXAC9IVRw"


def seeded_sessions(*ids: str) -> Callable[[], str]:
    iterator = iter(ids)

    def _next() -> str:
        return next(iterator)

    return _next


class RecordingYoutubeDL:
    """YoutubeDL stand-in: records options; scriptable extract/download behavior."""

    instances: ClassVar[list[RecordingYoutubeDL]] = []
    extract_error: ClassVar[Exception | None] = None
    download_error: ClassVar[Exception | None] = None
    produce_source: ClassVar[bool] = False

    def __init__(self, options: dict[str, Any]) -> None:
        self.options = options
        RecordingYoutubeDL.instances.append(self)

    def __enter__(self) -> RecordingYoutubeDL:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
        if RecordingYoutubeDL.extract_error is not None:
            raise RecordingYoutubeDL.extract_error
        return {
            "id": VIDEO_ID,
            "title": "Example Title",
            "channel": "Example Channel",
            "upload_date": "20260115",
            "duration": 60,
            "webpage_url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "chapters": None,
        }

    def sanitize_info(self, info: dict[str, Any]) -> dict[str, Any]:
        return info

    def download(self, urls: list[str]) -> None:
        if RecordingYoutubeDL.download_error is not None:
            raise RecordingYoutubeDL.download_error
        if RecordingYoutubeDL.produce_source:
            work_dir = Path(str(self.options["outtmpl"])).parent
            (work_dir / "source.mp4").write_bytes(b"fake audio")


@pytest.fixture(autouse=True)
def _reset_recording_youtubedl() -> Iterator[None]:
    RecordingYoutubeDL.instances.clear()
    RecordingYoutubeDL.extract_error = None
    RecordingYoutubeDL.download_error = None
    RecordingYoutubeDL.produce_source = False
    yield
    RecordingYoutubeDL.instances.clear()
    RecordingYoutubeDL.extract_error = None
    RecordingYoutubeDL.download_error = None
    RecordingYoutubeDL.produce_source = False


def fake_ffmpeg_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None
    )


def fake_ffmpeg_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the ffmpeg subprocess: write the WAV it was asked to produce."""

    def _run(cmd: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        write_tiny_wav(Path(cmd[-1]))
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr("yt_md.media.subprocess.run", _run)


# --- Stage 1 (fetch_metadata) proxy wiring ------------------------------------


def test_fetch_metadata_passes_sticky_proxy_option(monkeypatch: pytest.MonkeyPatch) -> None:
    """Stage 1 runs before captions on every cache miss: it must not leak the IP."""
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1"))
    resolver.new_session()
    extractor = YtDlpMediaExtractor(env=WEBSHARE_ENV, proxy_resolver=resolver)

    metadata = extractor.fetch_metadata(VIDEO_ID)

    assert metadata.video_id == VIDEO_ID
    options = RecordingYoutubeDL.instances[0].options
    assert options["proxy"] == "http://test-user-s1:test-pass@p.webshare.io:80/"


def test_fetch_metadata_generic_proxy_passed_through(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    extractor = YtDlpMediaExtractor(env=GENERIC_ENV)

    extractor.fetch_metadata(VIDEO_ID)

    options = RecordingYoutubeDL.instances[0].options
    assert options["proxy"] == "http://proxy.example.com:8080"


def test_fetch_metadata_no_proxy_option_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    extractor = YtDlpMediaExtractor(env={})

    extractor.fetch_metadata(VIDEO_ID)

    options = RecordingYoutubeDL.instances[0].options
    assert "proxy" not in options


# --- Stage 3 (_extract_audio) proxy wiring --------------------------------------


def test_extract_audio_uses_the_same_sticky_session_as_fetch_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One session per video across Stage 1 and Stage 3 (Stage 2 tested separately)."""
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    fake_ffmpeg_present(monkeypatch)
    fake_ffmpeg_run(monkeypatch)
    RecordingYoutubeDL.produce_source = True
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2"))
    resolver.new_session()
    extractor = YtDlpMediaExtractor(env=WEBSHARE_ENV, proxy_resolver=resolver)

    extractor.fetch_metadata(VIDEO_ID)
    with extractor.audio_session(VIDEO_ID):
        pass

    assert len(RecordingYoutubeDL.instances) == 2
    stage1_proxy = RecordingYoutubeDL.instances[0].options["proxy"]
    stage3_proxy = RecordingYoutubeDL.instances[1].options["proxy"]
    assert stage1_proxy == stage3_proxy
    assert "-s1:" in str(stage3_proxy)


def test_extract_audio_no_proxy_option_when_unconfigured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    fake_ffmpeg_present(monkeypatch)
    fake_ffmpeg_run(monkeypatch)
    RecordingYoutubeDL.produce_source = True
    extractor = YtDlpMediaExtractor(env={})

    with extractor.audio_session(VIDEO_ID):
        pass

    options = RecordingYoutubeDL.instances[0].options
    assert "proxy" not in options


# --- yt-dlp IP-block error mapping ----------------------------------------------


@pytest.mark.parametrize(
    "message",
    [
        "HTTP Error 429: Too Many Requests",
        "ERROR: [youtube] dQw4w9WgXcQ: Sign in to confirm you're not a bot",
        "ERROR: [youtube] dQw4w9WgXcQ: This video may be inappropriate for some users"
        " — sign in to confirm you're not a bot",
    ],
)
def test_fetch_metadata_bot_block_maps_to_ip_blocked(
    monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    """429 / bot-wall from yt-dlp is an IP block (exit 5), not a missing video."""
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    RecordingYoutubeDL.extract_error = DownloadError(message)
    extractor = YtDlpMediaExtractor(env={})

    with pytest.raises(YtMdError) as excinfo:
        extractor.fetch_metadata(VIDEO_ID)

    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert excinfo.value.exit_code == 5
    # Raw yt-dlp text (which can embed URLs) is never echoed into the message.
    assert "youtube.com" not in excinfo.value.message
    assert "dQw4w9WgXcQ" not in excinfo.value.message


@pytest.mark.parametrize(
    "message",
    [
        "HTTP Error 429: Too Many Requests",
        "Sign in to confirm you're not a bot",
    ],
)
def test_extract_audio_bot_block_maps_to_ip_blocked(
    monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    """Stage 3 maps the same block signals to YT_IP_BLOCKED (exit 5)."""
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    fake_ffmpeg_present(monkeypatch)
    RecordingYoutubeDL.download_error = DownloadError(message)
    extractor = YtDlpMediaExtractor(env={})

    with pytest.raises(YtMdError) as excinfo, extractor.audio_session(VIDEO_ID):
        pass

    assert excinfo.value.code == "YT_IP_BLOCKED"
    assert excinfo.value.exit_code == 5


@pytest.mark.parametrize(
    "message",
    [
        "Video unavailable",
        "This video is private",
        "This video has been deleted",
        "This video is members-only",
    ],
)
def test_fetch_metadata_unavailable_still_maps_to_exit_3(
    monkeypatch: pytest.MonkeyPatch, message: str
) -> None:
    """Preservation: genuine unavailability keeps YT_VIDEO_UNAVAILABLE (exit 3)."""
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    RecordingYoutubeDL.extract_error = DownloadError(message)
    extractor = YtDlpMediaExtractor(env={})

    with pytest.raises(YtMdError) as excinfo:
        extractor.fetch_metadata(VIDEO_ID)

    assert excinfo.value.code == "YT_VIDEO_UNAVAILABLE"
    assert excinfo.value.exit_code == 3


# --- Pipeline: shared resolver wiring and per-video session minting --------------


def test_transcriber_shares_one_resolver_between_default_providers() -> None:
    """The caption provider and media extractor must see the SAME resolver."""
    transcriber = Transcriber(env=dict(WEBSHARE_ENV))
    captions = transcriber._captions
    media = transcriber._media
    assert isinstance(captions, YouTubeCaptionProvider)
    assert isinstance(media, YtDlpMediaExtractor)
    assert captions._proxy is media._proxy
    assert transcriber._proxy is captions._proxy


def test_transcribe_mints_a_fresh_session_per_video(tmp_path: Path) -> None:
    """Each transcribe() run mints a new session id (fresh session per video)."""
    workspace = make_workspace(tmp_path)
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2"))
    transcriber = Transcriber(
        caption_provider=FakeCaptionProvider(error=YtMdError.captions_unavailable("no captions")),
        media_extractor=FakeMediaExtractor(metadata=make_metadata()),
        whisper_backend=FakeWhisperBackend(result=make_asr_result()),
        env={"YT_MD_WORKSPACE": str(workspace), **WEBSHARE_ENV},
        cwd=workspace,
        proxy_resolver=resolver,
    )

    transcriber.transcribe(TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes"))
    assert resolver.session_id == "s1"
    transcriber.transcribe(TranscribeOptions(url_or_id=OTHER_VIDEO_ID, output_dir="notes"))
    assert resolver.session_id == "s2"


def test_one_sticky_session_shared_across_all_three_stages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Integrated offline proof: Stage 1, Stage 2, Stage 3 use ONE session id.

    Stage 1+3 run through the real YtDlpMediaExtractor with a recording fake
    yt-dlp; Stage 2 runs through the real YouTubeCaptionProvider with a
    scripted fake api (captions unavailable -> ASR fallback so Stage 3 runs).
    """
    workspace = make_workspace(tmp_path)
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2"))
    monkeypatch.setattr("yt_dlp.YoutubeDL", RecordingYoutubeDL)
    fake_ffmpeg_present(monkeypatch)
    fake_ffmpeg_run(monkeypatch)
    RecordingYoutubeDL.produce_source = True

    from youtube_transcript_api._errors import TranscriptsDisabled

    build_sessions: list[str | None] = []

    class _FakeApi:
        def list(self, video_id: str) -> Any:
            raise TranscriptsDisabled(video_id)

    provider = YouTubeCaptionProvider(env=WEBSHARE_ENV, proxy_resolver=resolver)

    def _recording_build_api() -> Any:
        build_sessions.append(resolver.session_id)
        return _FakeApi()

    monkeypatch.setattr(provider, "_build_api", _recording_build_api)

    transcriber = Transcriber(
        caption_provider=provider,
        media_extractor=YtDlpMediaExtractor(env=WEBSHARE_ENV, proxy_resolver=resolver),
        whisper_backend=FakeWhisperBackend(result=make_asr_result()),
        env={"YT_MD_WORKSPACE": str(workspace), **WEBSHARE_ENV},
        cwd=workspace,
        proxy_resolver=resolver,
    )

    result = transcriber.transcribe(TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes"))
    assert result.extraction_tier == "asr_faster_whisper"

    # Stage 2 saw the same session the pipeline minted for this video.
    assert build_sessions == ["s1"]
    # Stage 1 and Stage 3 both routed through that same sticky session.
    assert len(RecordingYoutubeDL.instances) == 2
    stage1_proxy = RecordingYoutubeDL.instances[0].options["proxy"]
    stage3_proxy = RecordingYoutubeDL.instances[1].options["proxy"]
    assert stage1_proxy == stage3_proxy == "http://test-user-s1:test-pass@p.webshare.io:80/"

    # The NEXT video mints a fresh session, used by all its stages again.
    RecordingYoutubeDL.instances.clear()
    build_sessions.clear()
    transcriber.transcribe(TranscribeOptions(url_or_id=OTHER_VIDEO_ID, output_dir="notes"))
    assert build_sessions == ["s2"]
    assert RecordingYoutubeDL.instances[0].options["proxy"] == (
        "http://test-user-s2:test-pass@p.webshare.io:80/"
    )


def test_metadata_mints_a_fresh_session(tmp_path: Path) -> None:
    """The metadata() entry point also mints one session per call."""
    workspace = make_workspace(tmp_path)
    resolver = ProxySessionResolver(WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2"))
    transcriber = Transcriber(
        caption_provider=FakeCaptionProvider(
            languages=CaptionLanguages(manual=["en"], generated=[])
        ),
        media_extractor=FakeMediaExtractor(metadata=make_metadata()),
        whisper_backend=FakeWhisperBackend(),
        env={"YT_MD_WORKSPACE": str(workspace), **WEBSHARE_ENV},
        cwd=workspace,
        proxy_resolver=resolver,
    )

    transcriber.metadata(VIDEO_ID)
    assert resolver.session_id == "s1"
    transcriber.metadata(OTHER_VIDEO_ID)
    assert resolver.session_id == "s2"
