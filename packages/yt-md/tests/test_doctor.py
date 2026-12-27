"""Doctor and ASR dispatch tests (correction 15; M5 gate expectations)."""

from __future__ import annotations

from pathlib import Path

import pytest
from yt_md.asr import (
    FASTER_WHISPER_DEFAULT_MODEL,
    MLX_DEFAULT_MODEL,
    LocalWhisperBackend,
    asr_backend_for_platform,
    default_model_for_backend,
)
from yt_md.doctor import run_doctor
from yt_md.errors import YtMdError


def test_backend_dispatch_per_platform() -> None:
    assert asr_backend_for_platform("darwin", "arm64") == "mlx-whisper"
    assert asr_backend_for_platform("darwin", "x86_64") == "unsupported"
    assert asr_backend_for_platform("linux", "x86_64") == "faster-whisper"
    assert asr_backend_for_platform("win32", "AMD64") == "faster-whisper"


def test_default_models_per_backend() -> None:
    assert default_model_for_backend("mlx-whisper") == MLX_DEFAULT_MODEL
    assert default_model_for_backend("faster-whisper") == FASTER_WHISPER_DEFAULT_MODEL
    assert default_model_for_backend("unsupported") is None


def test_intel_macos_asr_unsupported() -> None:
    backend = LocalWhisperBackend(platform="darwin", machine="x86_64")
    assert backend.backend == "unsupported"
    with pytest.raises(YtMdError) as excinfo:
        backend.transcribe(Path("fake.wav"), None, None)
    assert excinfo.value.code == "YT_ASR_FAILED"
    assert "Intel macOS" in excinfo.value.message


def test_doctor_report_structure_on_this_machine() -> None:
    report = run_doctor(env={})
    assert report.tool == "yt-md"
    assert report.version == "0.1.0"
    assert report.platform
    assert report.machine
    assert report.python_version.startswith("3.12")
    assert report.ffmpeg.name == "ffmpeg"
    assert [runtime.name for runtime in report.js_runtimes] == ["deno", "node", "qjs", "bun"]
    assert report.asr.backend in ("mlx-whisper", "faster-whisper", "unsupported")
    assert report.captions.available is True  # installed in the workspace env
    assert report.captions.proxy_configured is False


def test_doctor_reports_missing_ffmpeg_without_failing() -> None:
    """Doctor REPORTS missing optional deps; it does not raise."""
    report = run_doctor(env={})
    # On the build machine ffmpeg is absent; the report still succeeds.
    if not report.ffmpeg.present:
        assert any("ffmpeg" in warning for warning in report.warnings)


def test_doctor_intel_macos_reports_asr_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setattr("platform.machine", lambda: "x86_64")
    report = run_doctor(env={})
    assert report.asr.backend == "unsupported"
    assert report.asr.supported is False
    assert report.asr.available is False
    assert any("Intel macOS" in warning for warning in report.warnings)


def test_doctor_proxy_detection() -> None:
    report = run_doctor(env={"YT_MD_WEBSHARE_USER": "u", "YT_MD_WEBSHARE_PASS": "p"})
    assert report.captions.proxy_configured is True
    report = run_doctor(env={"YT_MD_PROXY_URL": "http://proxy.example.com:8080"})
    assert report.captions.proxy_configured is True
    report = run_doctor(env={"YT_MD_WEBSHARE_USER": "u"})  # incomplete pair
    assert report.captions.proxy_configured is False


def test_doctor_json_serializable() -> None:
    report = run_doctor(env={})
    payload = report.model_dump()
    assert payload["tool"] == "yt-md"
    assert isinstance(payload["warnings"], list)
