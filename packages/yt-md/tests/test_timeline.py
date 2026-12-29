"""Timeline sidecar tests (round-4 M1, step 3).

Pins the ``<note-stem>.timeline.json`` sidecar written next to every newly
written note when ``emit_timeline`` is True (the default): schema shape,
atomic write (tempfile.mkstemp + os.replace, no leftover temp files),
chapter parity with the note, and compatibility with the downstream
crucible consumer contract (re-implemented here read-only; no cross-package
imports). Cache hits do not rewrite the sidecar.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from yt_md.models import Segment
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


def make_timeline_transcriber(
    workspace: Path, caption_segments: list[Segment] | None = None
) -> Transcriber:
    return Transcriber(
        caption_provider=FakeCaptionProvider(
            result=(
                make_caption_result(caption_segments)
                if caption_segments is not None
                else make_caption_result()
            )
        ),
        media_extractor=FakeMediaExtractor(metadata=make_metadata()),
        whisper_backend=FakeWhisperBackend(),
        env={"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
    )


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    return make_workspace(tmp_path)


def sidecar_path_for(note_path: Path) -> Path:
    return note_path.parent / f"{note_path.stem}.timeline.json"


def read_sidecar(note_path: Path) -> dict[str, Any]:
    return json.loads(sidecar_path_for(note_path).read_text(encoding="utf-8"))


def test_sidecar_written_on_fresh_transcribe(workspace: Path) -> None:
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    note_path = Path(result.output_path)
    sidecar = sidecar_path_for(note_path)
    assert sidecar.is_file()
    data = read_sidecar(note_path)
    assert data["schema_version"] == "1.0"
    assert data["video_id"] == VIDEO_ID
    assert data["source_url"] == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert data["quality_status"] == "pass"
    assert data["keyframes"] == []
    assert isinstance(data["chapters"], list) and data["chapters"]
    for entry in data["chapters"]:
        assert set(entry) == {"title", "start_seconds"}
        assert isinstance(entry["title"], str) and entry["title"]
        assert isinstance(entry["start_seconds"], (int, float))
        assert not isinstance(entry["start_seconds"], bool)


def test_sidecar_chapters_match_the_note_chapters(workspace: Path) -> None:
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    data = read_sidecar(Path(result.output_path))
    note_chapters = [(chapter.title, chapter.start_seconds) for chapter in result.chapters]
    sidecar_chapters = [(entry["title"], entry["start_seconds"]) for entry in data["chapters"]]
    assert sidecar_chapters == note_chapters


def test_sidecar_satisfies_the_crucible_consumer_contract(workspace: Path) -> None:
    """Read-only re-implementation of the downstream crucible.enrich
    _load_timeline validation (no cross-package import): schema_version
    "1.0", matching video_id, chapters as objects with a string title and a
    numeric (non-bool) start_seconds."""
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    data = read_sidecar(Path(result.output_path))
    assert data.get("schema_version") == "1.0"
    timeline_video = data.get("video_id")
    assert timeline_video is None or timeline_video == VIDEO_ID
    raw_chapters = data.get("chapters")
    assert isinstance(raw_chapters, list)
    for entry in raw_chapters:
        assert isinstance(entry, dict)
        title = entry.get("title")
        start = entry.get("start_seconds")
        assert isinstance(title, str)
        assert not isinstance(start, bool) and isinstance(start, (int, float))


def test_no_sidecar_when_emit_timeline_is_false(workspace: Path) -> None:
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes", emit_timeline=False)
    )
    note_path = Path(result.output_path)
    assert note_path.is_file()
    assert not sidecar_path_for(note_path).exists()


def test_sidecar_write_is_atomic(workspace: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    replace_calls: list[tuple[str, str]] = []
    real_replace = os.replace

    def _spy(src: str, dst: str) -> None:
        replace_calls.append((str(src), str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _spy)
    result = make_timeline_transcriber(workspace).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    sidecar = sidecar_path_for(Path(result.output_path))
    assert any(dst == str(sidecar) for _src, dst in replace_calls)
    leftovers = [path.name for path in sidecar.parent.iterdir() if path.suffix == ".tmp"]
    assert leftovers == []


def test_cache_hit_does_not_rewrite_the_sidecar(workspace: Path) -> None:
    """The sidecar belongs to newly written notes; a cache hit leaves the
    directory untouched (a deleted sidecar is not recreated)."""
    transcriber = make_timeline_transcriber(workspace)
    options = TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    first = transcriber.transcribe(options)
    sidecar = sidecar_path_for(Path(first.output_path))
    assert sidecar.is_file()
    sidecar.unlink()
    second = transcriber.transcribe(options)
    assert second.cache_hit is True
    assert not sidecar.exists()


def test_sidecar_quality_status_reflects_the_gate(workspace: Path) -> None:
    phrase = "welcome back everyone today we learn"
    looped = [Segment(start=0.0, end=30.0, text=" ".join([phrase] * 4))]
    result = make_timeline_transcriber(workspace, looped).transcribe(
        TranscribeOptions(url_or_id=VIDEO_ID, output_dir="notes")
    )
    assert result.quality_status == "warning"
    data = read_sidecar(Path(result.output_path))
    assert data["quality_status"] == "warning"


# --- Round-4 M1 surface tests: MCP params, doctor probe, manifest -------------
# (test_mcp_contract.py and test_doctor.py are outside this change's file
# allowlist, so the new-surface assertions live here.)


def test_yt_transcribe_mcp_tool_exposes_quality_and_timeline_params() -> None:
    import inspect

    from yt_md import mcp_server

    signature = inspect.signature(mcp_server.yt_transcribe)
    assert signature.parameters["allow_low_quality"].default is False
    assert signature.parameters["emit_timeline"].default is True


def test_doctor_reports_tesseract_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    from yt_md.doctor import run_doctor

    monkeypatch.setattr(
        "shutil.which", lambda name: "/usr/bin/tesseract" if name == "tesseract" else None
    )
    assert run_doctor(env={}).tesseract_available is True
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert run_doctor(env={}).tesseract_available is False


def test_vitool_manifest_declares_tesseract_optional_binary() -> None:
    import tomllib

    from ytmd_testkit import REPO_ROOT

    manifest = tomllib.loads(
        (REPO_ROOT / "packages" / "yt-md" / "vitool.toml").read_text(encoding="utf-8")
    )
    binaries = manifest["runtime"]["system_dependencies"]["optional_binaries"]
    by_name = {entry["name"]: entry for entry in binaries}
    assert "tesseract" in by_name
    assert by_name["tesseract"]["check_cmd"] == ["tesseract", "--version"]
    # The pre-existing binaries are untouched.
    assert "ffmpeg" in by_name and "deno" in by_name
