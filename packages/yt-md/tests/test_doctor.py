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
    probe_speech_status,
)
from yt_md.doctor import UNSUPPORTED_PLATFORM_NOTE, run_doctor
from yt_md.errors import ASR_EXTRA_INSTALL_COMMAND, YtMdError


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


# --- Round-2 M2: the speech tri-state probe ---------------------------------


def test_probe_speech_status_unsupported_platform_needs_no_probe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Intel macOS reports unsupported_platform without consulting find_spec."""

    def fail_find_spec(name: str) -> None:
        raise AssertionError("find_spec must not be called on unsupported platforms")

    monkeypatch.setattr("importlib.util.find_spec", fail_find_spec)
    assert probe_speech_status("darwin", "x86_64") == "unsupported_platform"


def test_probe_speech_status_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    assert probe_speech_status("darwin", "arm64") == "not_installed"
    assert probe_speech_status("linux", "x86_64") == "not_installed"


def test_probe_speech_status_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object())
    assert probe_speech_status("darwin", "arm64") == "installed"
    assert probe_speech_status("linux", "x86_64") == "installed"


def test_probe_speech_status_survives_find_spec_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    def raising_find_spec(name: str) -> None:
        raise ImportError("broken meta path")

    monkeypatch.setattr("importlib.util.find_spec", raising_find_spec)
    assert probe_speech_status("linux", "x86_64") == "not_installed"


def test_backend_speech_status_uses_its_own_platform(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("importlib.util.find_spec", lambda name: None)
    assert (
        LocalWhisperBackend(platform="darwin", machine="arm64").speech_status() == "not_installed"
    )
    assert LocalWhisperBackend(platform="darwin", machine="x86_64").speech_status() == (
        "unsupported_platform"
    )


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
    assert report.asr.status in ("installed", "not_installed", "unsupported_platform")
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
    assert report.asr.status == "unsupported_platform"
    assert report.asr.fix_command == UNSUPPORTED_PLATFORM_NOTE
    assert "Intel macOS" in report.asr.fix_command
    assert any("Intel macOS" in warning for warning in report.warnings)


def test_doctor_not_installed_reports_the_install_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Speech absent on a supported platform -> status + the uvx [asr] command."""
    monkeypatch.setattr(
        "yt_md.doctor.probe_speech_status", lambda platform, machine: "not_installed"
    )
    report = run_doctor(env={})
    assert report.asr.supported is True
    assert report.asr.status == "not_installed"
    assert report.asr.fix_command == ASR_EXTRA_INSTALL_COMMAND
    assert "[asr]" in report.asr.fix_command
    assert report.asr.reason  # names the missing module
    assert any("[asr]" in warning for warning in report.warnings)


def test_doctor_installed_reports_no_fix_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("yt_md.doctor.probe_speech_status", lambda platform, machine: "installed")
    report = run_doctor(env={})
    assert report.asr.status == "installed"
    assert report.asr.fix_command == ""
    assert report.asr.reason == ""
    assert not any("[asr]" in warning for warning in report.warnings)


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
    assert payload["asr"]["status"] in ("installed", "not_installed", "unsupported_platform")
    assert "fix_command" in payload["asr"]


# --- Round-3 M1: offline proxy reporting + explicit CLI-only probe -------------

WEBSHARE_ENV = {"YT_MD_WEBSHARE_USER": "test-user", "YT_MD_WEBSHARE_PASS": "test-pass"}
GENERIC_ENV = {"YT_MD_PROXY_URL": "http://proxy.example.com:8080"}


def test_doctor_default_performs_no_network_io(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default doctor path must be provably offline (open_world_hint=False).

    Every socket-level and urllib-level entry point is booby-trapped; any
    network attempt fails the test with AssertionError.
    """

    def _no_network(*args: object, **kwargs: object) -> None:
        raise AssertionError("network I/O attempted during the default doctor run")

    monkeypatch.setattr("socket.socket", _no_network)
    monkeypatch.setattr("socket.create_connection", _no_network)
    monkeypatch.setattr("urllib.request.urlopen", _no_network)
    monkeypatch.setattr("urllib.request.build_opener", _no_network)

    report = run_doctor(env=WEBSHARE_ENV)
    assert report.tool == "yt-md"
    assert report.proxy.probe is None  # no probe unless explicitly requested


def test_doctor_reports_proxy_mode_and_redacted_endpoint() -> None:
    report = run_doctor(env=WEBSHARE_ENV)
    assert report.proxy.mode == "webshare_sticky"
    assert report.proxy.configured is True
    assert report.proxy.endpoint is not None
    assert "p.webshare.io" in report.proxy.endpoint
    assert "***" in report.proxy.endpoint
    assert "test-pass" not in report.proxy.endpoint  # password never shown
    assert "test-user" not in report.proxy.endpoint  # username masked

    report = run_doctor(env=GENERIC_ENV)
    assert report.proxy.mode == "generic"
    assert report.proxy.endpoint is not None
    assert "proxy.example.com" in report.proxy.endpoint

    report = run_doctor(env={})
    assert report.proxy.mode == "none"
    assert report.proxy.configured is False
    assert report.proxy.endpoint is None


def test_doctor_proxy_mode_matches_caption_proxy_configured() -> None:
    """Back-compat: captions.proxy_configured keeps its old meaning."""
    assert run_doctor(env=WEBSHARE_ENV).captions.proxy_configured is True
    assert run_doctor(env=GENERIC_ENV).captions.proxy_configured is True
    assert run_doctor(env={}).captions.proxy_configured is False
    assert run_doctor(env=WEBSHARE_ENV).proxy.configured is True


def test_doctor_proxy_syntax_validation_valid_configs() -> None:
    assert run_doctor(env=WEBSHARE_ENV).proxy.valid is True
    assert run_doctor(env=GENERIC_ENV).proxy.valid is True
    assert run_doctor(env={}).proxy.valid is True  # "none" is a valid configuration


def test_doctor_proxy_syntax_validation_incomplete_pair() -> None:
    report = run_doctor(env={"YT_MD_WEBSHARE_USER": "test-user"})
    assert report.proxy.configured is False
    assert report.proxy.valid is False
    assert any("YT_MD_WEBSHARE_PASS" in note for note in report.proxy.notes)


def test_doctor_proxy_syntax_validation_bad_generic_url() -> None:
    report = run_doctor(env={"YT_MD_PROXY_URL": "not-a-url"})
    assert report.proxy.mode == "generic"
    assert report.proxy.valid is False
    assert report.proxy.notes  # explains what is wrong


def test_doctor_proxy_syntax_validation_username_delimiters() -> None:
    """A username containing URL userinfo delimiters would corrupt the proxy URL."""
    report = run_doctor(env={"YT_MD_WEBSHARE_USER": "bad@user", "YT_MD_WEBSHARE_PASS": "p"})
    assert report.proxy.valid is False
    assert report.proxy.notes


def test_doctor_probe_without_proxy_is_a_noop(monkeypatch: pytest.MonkeyPatch) -> None:
    def _boom(*args: object, **kwargs: object) -> None:
        raise AssertionError("the probe must not run when no proxy is configured")

    monkeypatch.setattr("yt_md.doctor._open_probe_request", _boom)
    report = run_doctor(env={}, probe_proxy=True)
    assert report.proxy.probe is not None
    assert report.proxy.probe.attempted is False
    assert report.proxy.probe.reachable is None


def test_doctor_probe_reports_unreachable_with_sanitized_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing probe reports unreachable; raw error text is never echoed."""

    def _failing_probe(url: str, proxy_url: str, timeout: float) -> int:
        # Simulate an error whose text embeds the credential-bearing proxy URL.
        raise OSError(f"cannot reach {proxy_url}")

    monkeypatch.setattr("yt_md.doctor._open_probe_request", _failing_probe)
    report = run_doctor(env=WEBSHARE_ENV, probe_proxy=True)
    probe = report.proxy.probe
    assert probe is not None
    assert probe.attempted is True
    assert probe.reachable is False
    assert "OSError" in probe.detail  # class name only
    assert "test-pass" not in probe.detail  # credentials never leak
    assert "test-user" not in probe.detail
    assert "p.webshare.io" not in probe.detail  # raw error text never echoed


def test_doctor_probe_reports_reachable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("yt_md.doctor._open_probe_request", lambda url, proxy_url, timeout: 200)
    report = run_doctor(env=WEBSHARE_ENV, probe_proxy=True)
    probe = report.proxy.probe
    assert probe is not None
    assert probe.attempted is True
    assert probe.reachable is True
    assert "200" in probe.detail


def test_doctor_probe_uses_a_neutral_non_youtube_endpoint() -> None:
    """The probe target must never be YouTube (zero YouTube calls from doctor)."""
    from yt_md import doctor

    assert "youtube" not in doctor.PROBE_URL.lower()
    assert doctor.PROBE_URL.startswith("https://")
    assert 0 < doctor.PROBE_TIMEOUT_SECONDS <= 30
