"""CLI tests: exit codes per the taxonomy, --json output, stderr discipline."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from yt_md import cli
from yt_md.errors import YtMdError
from yt_md.pipeline import Transcriber
from ytmd_testkit import (
    VIDEO_ID,
    FakeCaptionProvider,
    FakeMediaExtractor,
    FakeWhisperBackend,
    make_caption_result,
    make_metadata,
    make_workspace,
)


def make_cli_transcriber(workspace: Path) -> Transcriber:
    return Transcriber(
        caption_provider=FakeCaptionProvider(result=make_caption_result()),
        media_extractor=FakeMediaExtractor(metadata=make_metadata()),
        whisper_backend=FakeWhisperBackend(),
        env={"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
    )


def test_version_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--version"])
    assert excinfo.value.code == 0
    assert "0.1.0" in capsys.readouterr().out


def test_help_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--help"])
    assert excinfo.value.code == 0


def test_no_subcommand_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main([]) == 2
    assert capsys.readouterr().err  # help goes to stderr


def test_invalid_url_exits_2(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("yt_md.pipeline.Transcriber", lambda: make_cli_transcriber(workspace))
    assert cli.main(["transcribe", "https://example.com/watch?v=abc"]) == 2


def test_leading_hyphen_arg_exits_2_via_argparse(
    workspace: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Argparse rejects leading-hyphen values as flags; the exit code is still 2."""
    monkeypatch.setattr("yt_md.pipeline.Transcriber", lambda: make_cli_transcriber(workspace))
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["transcribe", "-badinput00"])
    assert excinfo.value.code == 2


def test_doctor_exits_zero_even_without_ffmpeg(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The M5 gate expects exit 0 with structured output on this machine."""
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert cli.main(["doctor", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["tool"] == "yt-md"
    assert payload["ffmpeg"]["present"] is False


def test_doctor_human_output_goes_to_stdout(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["doctor"]) == 0
    captured = capsys.readouterr()
    assert "yt-md 0.1.0 doctor" in captured.out


def test_transcribe_json_output(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("yt_md.pipeline.Transcriber", lambda: make_cli_transcriber(workspace))
    exit_code = cli.main(["transcribe", VIDEO_ID, "--output-dir", "notes", "--json"])
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["video_id"] == VIDEO_ID
    assert payload["cache_hit"] is False
    assert payload["chapters"]


def test_transcribe_human_output(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("yt_md.pipeline.Transcriber", lambda: make_cli_transcriber(workspace))
    assert cli.main(["transcribe", VIDEO_ID, "--output-dir", "notes"]) == 0
    out = capsys.readouterr().out
    assert "output_path:" in out
    assert "extraction_tier: captions_manual" in out


@pytest.mark.parametrize(
    ("error", "expected_exit"),
    [
        (YtMdError.invalid_url("bad"), 2),
        (YtMdError.output_path_unsafe("bad"), 2),
        (YtMdError.video_unavailable("bad"), 3),
        (YtMdError.captions_unavailable("bad"), 4),
        (YtMdError.ip_blocked("bad"), 5),
        (YtMdError.missing_ffmpeg("bad"), 6),
        (YtMdError.missing_js_runtime("bad"), 6),
        (YtMdError.asr_not_installed("bad"), 6),
        (YtMdError.asr_failed("bad"), 7),
    ],
)
def test_domain_errors_map_to_exit_codes(
    workspace: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    error: YtMdError,
    expected_exit: int,
) -> None:
    class RaisingTranscriber:
        def transcribe(self, options: object) -> object:
            raise error

        def metadata(self, url_or_id: str) -> object:
            raise error

    monkeypatch.setattr("yt_md.pipeline.Transcriber", RaisingTranscriber)
    assert cli.main(["transcribe", VIDEO_ID]) == expected_exit
    assert cli.main(["metadata", VIDEO_ID]) == expected_exit
    err = capsys.readouterr().err
    assert f"[{error.code}]" in err
    assert "remediation:" in err


def test_internal_error_exits_1(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class CrashingTranscriber:
        def transcribe(self, options: object) -> object:
            raise RuntimeError("unexpected boom")

    monkeypatch.setattr("yt_md.pipeline.Transcriber", CrashingTranscriber)
    assert cli.main(["transcribe", VIDEO_ID]) == 1
    assert "internal error" in capsys.readouterr().err


def test_metadata_json_output(
    workspace: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("yt_md.pipeline.Transcriber", lambda: make_cli_transcriber(workspace))
    assert cli.main(["metadata", VIDEO_ID, "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["video_id"] == VIDEO_ID
    assert payload["manual_caption_languages"] == ["en"]


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A temporary workspace directory (never the home folder or a root)."""
    return make_workspace(tmp_path)


def test_doctor_probe_proxy_flag_runs_the_probe(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """--probe-proxy is the explicit opt-in; the default doctor never probes."""
    monkeypatch.setattr("yt_md.doctor._open_probe_request", lambda url, proxy_url, timeout: 200)
    monkeypatch.setenv("YT_MD_WEBSHARE_USER", "test-user")
    monkeypatch.setenv("YT_MD_WEBSHARE_PASS", "test-pass")

    assert cli.main(["doctor", "--probe-proxy"]) == 0
    out = capsys.readouterr().out
    assert "probe" in out.lower()
    assert "test-pass" not in out  # credentials are never printed
    assert "test-user" not in out

    # The default run performs no probe even with a proxy configured.
    assert cli.main(["doctor"]) == 0
    default_out = capsys.readouterr().out
    assert "reachable" not in default_out.lower()


def test_doctor_json_includes_proxy_mode(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("YT_MD_PROXY_URL", "http://proxy.example.com:8080")
    assert cli.main(["doctor", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["proxy"]["mode"] == "generic"
    assert "proxy.example.com" in payload["proxy"]["endpoint"]
    assert payload["proxy"]["probe"] is None


# --- Round-4 M1: transcribe/batch flag wiring ---------------------------------


class CapturingTranscriber:
    """Transcriber fake that records the TranscribeOptions it receives."""

    def __init__(self) -> None:
        self.options: object | None = None

    def transcribe(self, options: object) -> object:
        from yt_md.pipeline import TranscribeResult

        self.options = options
        return TranscribeResult(
            video_id=VIDEO_ID,
            title="Example Tutorial for Testing",
            channel="Example Channel",
            output_path="/tmp/yt-md-cli-test-note.md",
            cache_hit=False,
            extraction_tier="captions_manual",
            language="en",
            duration_seconds=1,
            word_count=1,
            estimated_tokens=2,
            sha256="0" * 64,
            chapters=[],
        )

    def metadata(self, url_or_id: str) -> object:
        raise AssertionError("metadata is not used by these tests")


def run_transcribe_with_captured_options(
    argv: list[str], monkeypatch: pytest.MonkeyPatch
) -> tuple[int, object]:
    capturing = CapturingTranscriber()
    monkeypatch.setattr("yt_md.pipeline.Transcriber", lambda: capturing)
    exit_code = cli.main(argv)
    assert capturing.options is not None
    return exit_code, capturing.options


def test_allow_low_quality_flag_passes_through(monkeypatch: pytest.MonkeyPatch) -> None:
    exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--allow-low-quality", "--json"], monkeypatch
    )
    assert exit_code == 0
    assert options.allow_low_quality is True  # type: ignore[attr-defined]


def test_allow_low_quality_defaults_to_false(monkeypatch: pytest.MonkeyPatch) -> None:
    exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--json"], monkeypatch
    )
    assert exit_code == 0
    assert options.allow_low_quality is False  # type: ignore[attr-defined]


def test_emit_timeline_defaults_true_and_no_flag_disables(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--json"], monkeypatch
    )
    assert options.emit_timeline is True  # type: ignore[attr-defined]
    _exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--no-emit-timeline", "--json"], monkeypatch
    )
    assert options.emit_timeline is False  # type: ignore[attr-defined]
    _exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--emit-timeline", "--json"], monkeypatch
    )
    assert options.emit_timeline is True  # type: ignore[attr-defined]


def test_keyframes_and_ocr_flags_pass_through(monkeypatch: pytest.MonkeyPatch) -> None:
    _exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--json"], monkeypatch
    )
    assert options.extract_keyframes is False  # type: ignore[attr-defined]
    assert options.ocr_keyframes is False  # type: ignore[attr-defined]
    _exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--keyframes", "--ocr", "--json"], monkeypatch
    )
    assert options.extract_keyframes is True  # type: ignore[attr-defined]
    assert options.ocr_keyframes is True  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    ("raw", "expected"),
    [("0.01", 0.05), ("0.99", 0.95), ("0.5", 0.5), ("0.30", 0.30)],
)
def test_scene_threshold_is_clamped_to_0_05_0_95(
    raw: str, expected: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    _exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--scene-threshold", raw, "--json"], monkeypatch
    )
    assert options.scene_threshold == expected  # type: ignore[attr-defined]


@pytest.mark.parametrize(("raw", "expected"), [("0", 1), ("500", 100), ("10", 10), ("40", 40)])
def test_max_keyframes_is_clamped_to_1_100(
    raw: str, expected: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    _exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--max-keyframes", raw, "--json"], monkeypatch
    )
    assert options.max_keyframes == expected  # type: ignore[attr-defined]


def test_scene_threshold_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    _exit_code, options = run_transcribe_with_captured_options(
        ["transcribe", VIDEO_ID, "--json"], monkeypatch
    )
    assert options.scene_threshold == 0.30  # type: ignore[attr-defined]
    assert options.max_keyframes == 40  # type: ignore[attr-defined]


def test_non_numeric_scene_threshold_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["transcribe", VIDEO_ID, "--scene-threshold", "abc"])
    assert excinfo.value.code == 2


def test_doctor_json_includes_tesseract_available(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["doctor", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert isinstance(payload["tesseract_available"], bool)


def test_batch_allow_low_quality_flag_passes_through(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from types import SimpleNamespace

    captured: dict[str, object] = {}

    def fake_run_batch(source: object, options: object, *, argv: object = None) -> object:
        captured["options"] = options
        return SimpleNamespace(exit_code=0)

    monkeypatch.setattr("yt_md.batch.run_batch", fake_run_batch)
    manifest = tmp_path / "manifest.txt"
    manifest.write_text(f"{VIDEO_ID}\n", encoding="utf-8")

    assert cli.main(["batch", str(manifest), "--allow-low-quality"]) == 0
    assert captured["options"].allow_low_quality is True  # type: ignore[attr-defined]

    assert cli.main(["batch", str(manifest)]) == 0
    assert captured["options"].allow_low_quality is False  # type: ignore[attr-defined]
