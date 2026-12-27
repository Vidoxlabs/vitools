"""Media download deadline and subprocess hygiene tests (review findings A2/A3).

Fully offline: yt-dlp's ``YoutubeDL`` is replaced by a fake that runs the
configured progress hooks, and ffmpeg presence is faked via ``shutil.which``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, ClassVar

import pytest
from yt_md import media
from yt_md.errors import ERROR_EXIT_CODES, YtMdError
from yt_md.media import YtDlpMediaExtractor
from ytmd_testkit import VIDEO_ID


class FakeYoutubeDL:
    """YoutubeDL stand-in: records options and runs the progress hooks.

    The download loop is bounded (``iterations``) so a MISSING deadline makes
    the test fail cleanly instead of hanging forever. On each iteration a
    partial ``.part`` file is written to simulate an in-flight download.
    """

    instances: ClassVar[list[FakeYoutubeDL]] = []
    iterations: ClassVar[int] = 500
    produce_source: ClassVar[bool] = False

    def __init__(self, options: dict[str, Any]) -> None:
        self.options = options
        self.download_calls: list[list[str]] = []
        FakeYoutubeDL.instances.append(self)

    def __enter__(self) -> FakeYoutubeDL:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = True) -> dict[str, Any]:
        """Metadata-only path (fetch_metadata): return a plausible info dict."""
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
        self.download_calls.append(list(urls))
        hooks = self.options.get("progress_hooks") or []
        work_dir = Path(str(self.options["outtmpl"])).parent
        status: dict[str, Any] = {
            "status": "downloading",
            "downloaded_bytes": 0,
            "total_bytes": 1000,
        }
        for _ in range(FakeYoutubeDL.iterations):
            for hook in hooks:
                hook(dict(status))
            status["downloaded_bytes"] += 10
            # An in-flight partial file (named so it does NOT match the
            # extractor's ``source.*`` glob: no completed download here).
            (work_dir / "download.part").write_bytes(b"partial")
            time.sleep(0.01)
        if FakeYoutubeDL.produce_source:
            # Simulate a completed download: a real source file for ffmpeg.
            (work_dir / "source.mp4").write_bytes(b"fake audio")


def fake_ffmpeg_present(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pretend ffmpeg is on PATH (it is absent on the build machine)."""
    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/ffmpeg" if name == "ffmpeg" else None
    )


def test_download_deadline_raises_typed_error_and_cleans_temp_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A download exceeding DOWNLOAD_TIMEOUT_SECONDS fails typed, not hung (A2).

    Monkeypatching the constant to a tiny value is also the regression guard:
    if DOWNLOAD_TIMEOUT_SECONDS were never referenced again, the fake download
    would run to completion, no deadline error would raise, and this test
    would fail.
    """
    monkeypatch.setattr("yt_md.media.DOWNLOAD_TIMEOUT_SECONDS", 0.05)
    fake_ffmpeg_present(monkeypatch)
    monkeypatch.setattr("yt_dlp.YoutubeDL", FakeYoutubeDL)
    FakeYoutubeDL.instances.clear()
    FakeYoutubeDL.iterations = 500

    extractor = YtDlpMediaExtractor()
    started = time.monotonic()
    with pytest.raises(YtMdError) as excinfo, extractor.audio_session(VIDEO_ID):
        pass
    elapsed = time.monotonic() - started

    assert excinfo.value.code == "YT_ASR_FAILED"
    assert excinfo.value.exit_code == ERROR_EXIT_CODES["YT_ASR_FAILED"]
    assert excinfo.value.exit_code != 1  # typed domain error, not internal error
    assert elapsed < 30  # no hang
    # The TemporaryDirectory cleanup held: work dir and partial files are gone.
    work_dir = Path(str(FakeYoutubeDL.instances[0].options["outtmpl"])).parent
    assert not work_dir.exists(), f"temporary download dir {work_dir} was not cleaned"


def test_download_options_bound_socket_timeouts_and_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """socket_timeout, bounded retries, and the deadline hook are wired (A2).

    Fails if the constants are ever unreferenced again (KeyError/AttributeError).
    """
    fake_ffmpeg_present(monkeypatch)
    monkeypatch.setattr("yt_dlp.YoutubeDL", FakeYoutubeDL)
    FakeYoutubeDL.instances.clear()
    FakeYoutubeDL.iterations = 2  # the fake download "completes" immediately

    extractor = YtDlpMediaExtractor()
    with pytest.raises(YtMdError), extractor.audio_session(VIDEO_ID):
        pass  # no source file produced -> typed error; options already recorded

    options = FakeYoutubeDL.instances[0].options
    assert options["socket_timeout"] == media.DOWNLOAD_SOCKET_TIMEOUT_SECONDS
    assert options["retries"] == media.DOWNLOAD_MAX_RETRIES
    assert options["progress_hooks"], "the deadline progress hook must be wired"
    assert media.DOWNLOAD_TIMEOUT_SECONDS > 0
    assert media.DOWNLOAD_SOCKET_TIMEOUT_SECONDS > 0
    assert media.DOWNLOAD_MAX_RETRIES >= 0


def complete_fake_download(monkeypatch: pytest.MonkeyPatch) -> None:
    """Wire the fake YoutubeDL to complete instantly with a source file."""
    monkeypatch.setattr("yt_dlp.YoutubeDL", FakeYoutubeDL)
    FakeYoutubeDL.instances.clear()
    FakeYoutubeDL.iterations = 1
    FakeYoutubeDL.produce_source = True


def test_ffmpeg_timeout_maps_to_asr_failed_and_stdin_is_devnull(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ffmpeg TimeoutExpired -> YT_ASR_FAILED (not exit 1); stdin detached (A3).

    Note on exit codes: the task text said "exit code 6", but the repo's fixed
    taxonomy (correction 27, RFC 4.4) maps YT_ASR_FAILED to 7 (6 is
    YT_MISSING_FFMPEG/YT_MISSING_JS_RUNTIME); the taxonomy is not changed.
    """
    fake_ffmpeg_present(monkeypatch)
    complete_fake_download(monkeypatch)

    run_kwargs: list[dict[str, Any]] = []

    def fake_run(*args: Any, **kwargs: Any) -> Any:
        run_kwargs.append(kwargs)
        raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=kwargs.get("timeout"))

    monkeypatch.setattr("yt_md.media.subprocess.run", fake_run)

    extractor = YtDlpMediaExtractor()
    with pytest.raises(YtMdError) as excinfo, extractor.audio_session(VIDEO_ID):
        pass

    assert excinfo.value.code == "YT_ASR_FAILED"
    assert excinfo.value.exit_code == ERROR_EXIT_CODES["YT_ASR_FAILED"]
    assert excinfo.value.exit_code != 1  # typed domain error, not internal error
    assert run_kwargs, "the ffmpeg subprocess must have been invoked"
    assert run_kwargs[0].get("stdin") is subprocess.DEVNULL
    assert run_kwargs[0].get("timeout") == media.FFMPEG_TIMEOUT_SECONDS


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="needs a POSIX shell script on PATH (capability guard, like the symlink tests)",
)
def test_ffmpeg_hang_raises_asr_failed_end_to_end(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A real hanging ffmpeg child is cut short and mapped to YT_ASR_FAILED (A3).

    Uses a real fake `ffmpeg` executable on PATH (exec sleep, so the timeout
    kill hits the sleeping process directly and leaves no orphan).
    """
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    ffmpeg = bin_dir / "ffmpeg"
    ffmpeg.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    ffmpeg.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr("yt_md.media.FFMPEG_TIMEOUT_SECONDS", 0.5)
    complete_fake_download(monkeypatch)

    extractor = YtDlpMediaExtractor()
    started = time.monotonic()
    with pytest.raises(YtMdError) as excinfo, extractor.audio_session(VIDEO_ID):
        pass
    elapsed = time.monotonic() - started

    assert excinfo.value.code == "YT_ASR_FAILED"
    assert excinfo.value.exit_code == ERROR_EXIT_CODES["YT_ASR_FAILED"]
    assert excinfo.value.exit_code != 1
    assert elapsed < 15  # the 30 s hang was cut short by the 0.5 s timeout


def test_metadata_options_bound_socket_timeouts_and_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """fetch_metadata carries the same socket_timeout/retries bounds (Task 2).

    Same hang class as A2 (an unbounded yt-dlp call), minus the overall
    deadline: progress hooks do not fire during metadata-only extraction, so
    only the per-operation socket timeout and the retry bound apply there
    (limitation recorded in docs/decisions.md).
    """
    monkeypatch.setattr("yt_dlp.YoutubeDL", FakeYoutubeDL)
    FakeYoutubeDL.instances.clear()

    extractor = YtDlpMediaExtractor()
    metadata = extractor.fetch_metadata(VIDEO_ID)
    assert metadata.video_id == VIDEO_ID
    assert metadata.duration_seconds == 60

    options = FakeYoutubeDL.instances[0].options
    assert options["socket_timeout"] == media.DOWNLOAD_SOCKET_TIMEOUT_SECONDS
    assert options["retries"] == media.DOWNLOAD_MAX_RETRIES
