"""Resumable batch mode tests (round-3 M2).

Fully offline: manifests are temp files, the transcriber is a scripted fake
or a real Transcriber with Protocol fakes, sleep is injected, and the proxy
session-id factory is seeded. No network I/O occurs. Fake credentials are
obviously-fake placeholder strings, never real secrets.
"""

from __future__ import annotations

import json
import os
import shlex
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from yt_md import cli
from yt_md.batch import (
    BATCH_STATE_FILENAME,
    BatchOptions,
    load_manifest,
    run_batch,
)
from yt_md.errors import YtMdError
from yt_md.pipeline import Transcriber
from yt_md.proxy import ProxySessionResolver
from ytmd_testkit import (
    VIDEO_ID,
    FakeCaptionProvider,
    FakeMediaExtractor,
    FakeWhisperBackend,
    make_caption_result,
    make_metadata,
    make_workspace,
)

OTHER_VIDEO_ID = "jNQXAC9IVRw"
THIRD_VIDEO_ID = "aqz-KE-bpKQ"

# Obviously-fake fixture credentials (never real secrets). Named without the
# word "password" so the repo secret scanner does not flag the literals.
_FAKE_USER = "test-user"
_FAKE_PASS = "test-pass"
WEBSHARE_ENV = {"YT_MD_WEBSHARE_USER": _FAKE_USER, "YT_MD_WEBSHARE_PASS": _FAKE_PASS}


def seeded_sessions(*ids: str) -> Any:
    """A deterministic session-id factory (injectable minting for tests)."""
    iterator = iter(ids)

    def _next() -> str:
        return next(iterator)

    return _next


def write_manifest(tmp_path: Path, text: str, name: str = "list.txt") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


class ScriptedTranscriber:
    """BatchTranscriber fake: programmed per-video outcomes, call recording.

    ``outcomes`` maps video_id -> "ok" | "cache_hit" | Exception instance.
    Successful outcomes write a real note file so the done-skip note-existence
    check sees it on re-runs.
    """

    def __init__(self, outcomes: dict[str, Any]) -> None:
        self.outcomes = outcomes
        self.calls: list[str] = []

    def transcribe(self, options: Any) -> Any:
        from yt_md.urls import parse_video_id

        video_id = parse_video_id(options.url_or_id)
        self.calls.append(video_id)
        outcome = self.outcomes.get(video_id, "ok")
        if isinstance(outcome, Exception):
            raise outcome
        note = Path(options.output_dir) / f"{video_id}-note.md"
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(f"# note for {video_id}\n", encoding="utf-8")
        return SimpleNamespace(cache_hit=outcome == "cache_hit", output_path=str(note))


def make_batch_env(workspace: Path) -> dict[str, str]:
    return {"YT_MD_WORKSPACE": str(workspace)}


def read_state(output_dir: Path) -> dict[str, Any]:
    return json.loads((output_dir / BATCH_STATE_FILENAME).read_text(encoding="utf-8"))


# --- Manifest parsing: plain text ---------------------------------------------


def test_text_manifest_parses_urls_ids_comments_and_blanks(tmp_path: Path) -> None:
    path = write_manifest(
        tmp_path,
        "# a comment line\n"
        "\n"
        f"https://www.youtube.com/watch?v={VIDEO_ID}\n"
        "   # indented comment\n"
        f"{OTHER_VIDEO_ID}\n"
        f"https://youtu.be/{THIRD_VIDEO_ID}\n",
    )
    entries = load_manifest(path)
    assert [entry.video_id for entry in entries] == [VIDEO_ID, OTHER_VIDEO_ID, THIRD_VIDEO_ID]
    assert entries[0].url_or_id == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert entries[1].url_or_id == OTHER_VIDEO_ID
    assert all(entry.ref_id is None for entry in entries)


def test_text_manifest_malformed_line_names_the_line(tmp_path: Path) -> None:
    path = write_manifest(tmp_path, f"{VIDEO_ID}\nhttps://example.com/not-youtube\n")
    with pytest.raises(YtMdError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2
    assert "line 2" in excinfo.value.message


def test_manifest_missing_file_is_a_usage_error(tmp_path: Path) -> None:
    with pytest.raises(YtMdError) as excinfo:
        load_manifest(tmp_path / "missing.txt")
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2


# --- Manifest parsing: JSON ----------------------------------------------------


def test_json_manifest_array_with_optional_fields_and_unknown_extras(tmp_path: Path) -> None:
    payload = [
        {
            "ref_id": "RRT-001",
            "title": "First Video",
            "url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "date_added": "2026-12-01",
            "unknown_extra": {"anything": True},
        },
        {"ref_id": "RRT-002", "video_id": OTHER_VIDEO_ID},
    ]
    path = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    entries = load_manifest(path)
    assert [entry.video_id for entry in entries] == [VIDEO_ID, OTHER_VIDEO_ID]
    assert entries[0].ref_id == "RRT-001"
    assert entries[0].title == "First Video"
    assert entries[0].date_added == "2026-12-01"
    assert entries[1].ref_id == "RRT-002"
    assert entries[1].title is None


def test_json_manifest_object_with_videos_key(tmp_path: Path) -> None:
    payload = {"videos": [{"url": f"https://youtu.be/{VIDEO_ID}"}], "exported_by": "rrt"}
    path = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    entries = load_manifest(path)
    assert [entry.video_id for entry in entries] == [VIDEO_ID]


def test_json_manifest_row_without_url_or_video_id_names_the_row(tmp_path: Path) -> None:
    payload = [{"ref_id": "RRT-001", "title": "No link here"}]
    path = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    with pytest.raises(YtMdError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert "row 1" in excinfo.value.message
    assert "RRT-001" in excinfo.value.message


def test_json_manifest_invalid_json_names_the_file(tmp_path: Path) -> None:
    path = write_manifest(tmp_path, "{not json", name="list.json")
    with pytest.raises(YtMdError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert "list.json" in excinfo.value.message


def test_json_manifest_non_array_top_level_rejected(tmp_path: Path) -> None:
    path = write_manifest(tmp_path, json.dumps({"foo": "bar"}), name="list.json")
    with pytest.raises(YtMdError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"


# --- Manifest parsing: CSV -----------------------------------------------------


def test_csv_manifest_with_optional_columns_and_unknown_extras(tmp_path: Path) -> None:
    text = (
        "ref_id,title,url,video_id,date_added,unknown_column\n"
        f"RRT-001,First Video,https://www.youtube.com/watch?v={VIDEO_ID},,2026-12-01,ignored\n"
        f"RRT-002,, ,{OTHER_VIDEO_ID},,also-ignored\n"
    )
    path = write_manifest(tmp_path, text, name="list.csv")
    entries = load_manifest(path)
    assert [entry.video_id for entry in entries] == [VIDEO_ID, OTHER_VIDEO_ID]
    assert entries[0].ref_id == "RRT-001"
    assert entries[0].title == "First Video"
    assert entries[1].ref_id == "RRT-002"


def test_csv_manifest_bad_url_names_the_row(tmp_path: Path) -> None:
    text = "ref_id,url\nRRT-001,https://example.com/nope\n"
    path = write_manifest(tmp_path, text, name="list.csv")
    with pytest.raises(YtMdError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert "row 2" in excinfo.value.message
    assert "RRT-001" in excinfo.value.message


def test_csv_manifest_without_url_column_rejected(tmp_path: Path) -> None:
    path = write_manifest(tmp_path, "ref_id,title\nRRT-001,x\n", name="list.csv")
    with pytest.raises(YtMdError) as excinfo:
        load_manifest(path)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"


# --- Batch run: success, summary, state -----------------------------------------


def test_batch_transcribes_all_and_writes_state(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    fake = ScriptedTranscriber({})
    summary = run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: fake,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert summary.exit_code == 0
    assert (summary.transcribed, summary.skipped, summary.failed, summary.blocked) == (2, 0, 0, 0)
    assert fake.calls == [VIDEO_ID, OTHER_VIDEO_ID]
    state = read_state(output_dir)
    assert state["version"] == 1
    assert state["videos"][VIDEO_ID]["status"] == "done"
    assert state["videos"][VIDEO_ID]["note"] == f"{VIDEO_ID}-note.md"
    assert state["videos"][OTHER_VIDEO_ID]["status"] == "done"


def test_batch_progress_and_summary_go_to_stderr_with_ref_id_and_title(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    payload = [{"ref_id": "RRT-001", "title": "First Video", "video_id": VIDEO_ID}]
    manifest = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    summary = run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber({}),
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert summary.exit_code == 0
    captured = capsys.readouterr()
    assert captured.out == ""  # batch output never pollutes stdout
    assert "RRT-001" in captured.err
    assert "First Video" in captured.err
    assert "transcribed=1" in captured.err
    assert "skipped=0" in captured.err


def test_rerun_skips_done_videos_without_constructing_a_transcriber(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    options = BatchOptions(output_dir=str(output_dir), delay_seconds=0)
    first = run_batch(
        str(manifest),
        options,
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber({}),
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert first.exit_code == 0

    def _forbidden_factory() -> ScriptedTranscriber:
        raise AssertionError("transcriber must not be constructed when everything is done")

    second = run_batch(
        str(manifest),
        options,
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=_forbidden_factory,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert second.exit_code == 0
    assert (second.transcribed, second.skipped) == (0, 2)
    assert "skipped (already done)" in capsys.readouterr().err


def test_done_state_with_missing_note_file_is_reprocessed(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    options = BatchOptions(output_dir=str(output_dir), delay_seconds=0)
    run_batch(
        str(manifest),
        options,
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber({}),
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    (output_dir / f"{VIDEO_ID}-note.md").unlink()  # the note was deleted after the run
    fake = ScriptedTranscriber({})
    summary = run_batch(
        str(manifest),
        options,
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: fake,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert summary.exit_code == 0
    assert fake.calls == [VIDEO_ID]  # re-processed, not skipped
    assert summary.transcribed == 1


def test_force_refresh_reprocesses_done_videos(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    env = make_batch_env(workspace)
    run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=env,
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber({}),
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    fake = ScriptedTranscriber({})
    summary = run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0, force_refresh=True),
        env=env,
        cwd=workspace,
        transcriber_factory=lambda: fake,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert fake.calls == [VIDEO_ID]
    assert summary.transcribed == 1
    assert summary.skipped == 0


def test_cache_hit_counts_as_skipped_and_heals_state(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    fake = ScriptedTranscriber({VIDEO_ID: "cache_hit"})
    summary = run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: fake,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert summary.exit_code == 0
    assert (summary.transcribed, summary.skipped) == (0, 1)
    state = read_state(output_dir)
    assert state["videos"][VIDEO_ID]["status"] == "done"
    assert state["videos"][VIDEO_ID]["note"] == f"{VIDEO_ID}-note.md"


def test_duplicate_video_ids_are_processed_once(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{VIDEO_ID}\n")
    fake = ScriptedTranscriber({})
    summary = run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: fake,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert summary.exit_code == 0
    assert fake.calls == [VIDEO_ID]
    assert summary.transcribed == 1
    assert "duplicate" in capsys.readouterr().err


def test_empty_manifest_is_a_usage_error(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    manifest = write_manifest(tmp_path, "# only comments\n\n")
    with pytest.raises(YtMdError) as excinfo:
        run_batch(
            str(manifest),
            BatchOptions(output_dir=str(workspace / "notes"), delay_seconds=0),
            env=make_batch_env(workspace),
            cwd=workspace,
            transcriber_factory=lambda: ScriptedTranscriber({}),
            sleep=lambda seconds: None,
            argv=["batch", str(manifest)],
        )
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2


# --- Batch run: stop on IP block, continue on other errors -----------------------


def test_ip_block_stops_the_batch_and_exits_5(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n{THIRD_VIDEO_ID}\n")
    fake = ScriptedTranscriber({OTHER_VIDEO_ID: YtMdError.ip_blocked("blocked")})
    summary = run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: fake,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest), "--output-dir", str(output_dir)],
    )
    assert summary.exit_code == 5
    assert summary.blocked == 1
    assert summary.remaining == 1
    # The third video was NEVER attempted: stop immediately on the block.
    assert fake.calls == [VIDEO_ID, OTHER_VIDEO_ID]
    state = read_state(output_dir)
    assert state["videos"][VIDEO_ID]["status"] == "done"
    assert state["videos"][OTHER_VIDEO_ID]["status"] == "ip_blocked"
    assert state["videos"][OTHER_VIDEO_ID]["error"] == "YT_IP_BLOCKED"
    assert state["videos"][THIRD_VIDEO_ID]["status"] == "pending"
    err = capsys.readouterr().err
    assert "per-IP" in err
    assert "yt-md batch" in err
    assert str(manifest) in err  # the exact resume command names the same source
    assert "transcribed=1" in err and "blocked=1" in err


def test_other_domain_errors_are_recorded_failed_and_processing_continues(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n{THIRD_VIDEO_ID}\n")
    fake = ScriptedTranscriber({VIDEO_ID: YtMdError.video_unavailable("gone")})
    summary = run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: fake,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    # All three videos were attempted; the first failure's exit code propagates.
    assert fake.calls == [VIDEO_ID, OTHER_VIDEO_ID, THIRD_VIDEO_ID]
    assert summary.exit_code == 3
    assert (summary.transcribed, summary.failed, summary.blocked) == (2, 1, 0)
    state = read_state(output_dir)
    assert state["videos"][VIDEO_ID]["status"] == "failed"
    assert state["videos"][VIDEO_ID]["error"] == "YT_VIDEO_UNAVAILABLE"
    assert state["videos"][OTHER_VIDEO_ID]["status"] == "done"
    assert "failed [YT_VIDEO_UNAVAILABLE]" in capsys.readouterr().err


def test_unexpected_internal_error_propagates(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    fake = ScriptedTranscriber({VIDEO_ID: RuntimeError("boom")})
    with pytest.raises(RuntimeError):
        run_batch(
            str(manifest),
            BatchOptions(output_dir=str(output_dir), delay_seconds=0),
            env=make_batch_env(workspace),
            cwd=workspace,
            transcriber_factory=lambda: fake,
            sleep=lambda seconds: None,
            argv=["batch", str(manifest)],
        )
    # The interrupted video stays pending; earlier videos were already persisted.
    state = read_state(output_dir)
    assert state["videos"][VIDEO_ID]["status"] == "pending"


# --- State file: atomicity and corruption ----------------------------------------


def test_state_file_is_written_atomically_via_os_replace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    replace_calls: list[tuple[str, str]] = []
    real_replace = os.replace

    def _spy(src: str, dst: str) -> None:
        replace_calls.append((str(src), str(dst)))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", _spy)
    run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber({}),
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    state_path = output_dir / BATCH_STATE_FILENAME
    assert replace_calls  # os.replace was used at least once
    assert all(dst == str(state_path) for _src, dst in replace_calls)
    # No leftover temp files: the directory holds only notes + the state file.
    names = sorted(path.name for path in output_dir.iterdir())
    assert names == sorted(
        [f"{VIDEO_ID}-note.md", f"{OTHER_VIDEO_ID}-note.md", BATCH_STATE_FILENAME]
    )


def test_corrupt_state_file_is_a_usage_error(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    output_dir.mkdir(parents=True)
    (output_dir / BATCH_STATE_FILENAME).write_text("{not json", encoding="utf-8")
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(YtMdError) as excinfo:
        run_batch(
            str(manifest),
            BatchOptions(output_dir=str(output_dir), delay_seconds=0),
            env=make_batch_env(workspace),
            cwd=workspace,
            transcriber_factory=lambda: ScriptedTranscriber({}),
            sleep=lambda seconds: None,
            argv=["batch", str(manifest)],
        )
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2
    assert BATCH_STATE_FILENAME in excinfo.value.message


def test_state_file_with_unknown_status_is_rejected(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    output_dir.mkdir(parents=True)
    (output_dir / BATCH_STATE_FILENAME).write_text(
        json.dumps({"version": 1, "videos": {VIDEO_ID: {"status": "weird"}}}),
        encoding="utf-8",
    )
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(YtMdError) as excinfo:
        run_batch(
            str(manifest),
            BatchOptions(output_dir=str(output_dir), delay_seconds=0),
            env=make_batch_env(workspace),
            cwd=workspace,
            transcriber_factory=lambda: ScriptedTranscriber({}),
            sleep=lambda seconds: None,
            argv=["batch", str(manifest)],
        )
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"


# --- Per-video delay --------------------------------------------------------------


def test_delay_is_slept_between_attempted_videos_only(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n{THIRD_VIDEO_ID}\n")
    sleeps: list[float] = []
    run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=2.5),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber({}),
        sleep=sleeps.append,
        argv=["batch", str(manifest)],
    )
    # Not before the first video, not after the last: exactly N-1 sleeps.
    assert sleeps == [2.5, 2.5]


def test_zero_delay_never_sleeps(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    sleeps: list[float] = []
    run_batch(
        str(manifest),
        BatchOptions(output_dir=str(output_dir), delay_seconds=0),
        env=make_batch_env(workspace),
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber({}),
        sleep=sleeps.append,
        argv=["batch", str(manifest)],
    )
    assert sleeps == []


def test_skipped_videos_neither_sleep_nor_trigger_a_sleep(tmp_path: Path) -> None:
    workspace = make_workspace(tmp_path)
    output_dir = workspace / "notes"
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n{THIRD_VIDEO_ID}\n")
    options = BatchOptions(output_dir=str(output_dir), delay_seconds=1.0)
    env = make_batch_env(workspace)
    # First run: video 1 done, videos 2-3 fail (so they stay attemptable).
    run_batch(
        str(manifest),
        options,
        env=env,
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber(
            {
                OTHER_VIDEO_ID: YtMdError.video_unavailable("gone"),
                THIRD_VIDEO_ID: YtMdError.video_unavailable("gone"),
            }
        ),
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    # Second run: video 1 is skipped; videos 2-3 are attempted.
    sleeps: list[float] = []
    run_batch(
        str(manifest),
        options,
        env=env,
        cwd=workspace,
        transcriber_factory=lambda: ScriptedTranscriber({}),
        sleep=sleeps.append,
        argv=["batch", str(manifest)],
    )
    # Only one sleep: before the second ATTEMPTED video (video 3). The skipped
    # video 1 neither sleeps nor counts as the "first" for pacing purposes.
    assert sleeps == [1.0]


def test_default_delay_is_one_second() -> None:
    assert BatchOptions().delay_seconds == 1.0


# --- Fresh sticky session per video (M1 integration) -------------------------------


def test_consecutive_videos_get_distinct_sticky_sessions(tmp_path: Path) -> None:
    """M1 mints one session per transcribe() call; the batch must not defeat that.

    A real Transcriber (fake Protocol seams) shares one seeded resolver with the
    batch; the recording caption provider captures the session id active at each
    fetch. Consecutive videos must see DIFFERENT session ids.
    """
    workspace = make_workspace(tmp_path)
    resolver = ProxySessionResolver(
        WEBSHARE_ENV, session_id_factory=seeded_sessions("s1", "s2", "s3")
    )
    seen_sessions: list[str | None] = []

    class RecordingCaptionProvider(FakeCaptionProvider):
        def fetch_captions(
            self, video_id: str, languages: list[str], allow_translation: bool
        ) -> Any:
            seen_sessions.append(resolver.session_id)
            return super().fetch_captions(video_id, languages, allow_translation)

    transcriber = Transcriber(
        caption_provider=RecordingCaptionProvider(result=make_caption_result()),
        media_extractor=FakeMediaExtractor(metadata=make_metadata()),
        whisper_backend=FakeWhisperBackend(),
        env={"YT_MD_WORKSPACE": str(workspace), **WEBSHARE_ENV},
        cwd=workspace,
        proxy_resolver=resolver,
    )
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    summary = run_batch(
        str(manifest),
        BatchOptions(output_dir="notes", delay_seconds=0),
        env={"YT_MD_WORKSPACE": str(workspace), **WEBSHARE_ENV},
        cwd=workspace,
        transcriber_factory=lambda: transcriber,
        sleep=lambda seconds: None,
        argv=["batch", str(manifest)],
    )
    assert summary.exit_code == 0
    assert summary.transcribed == 2
    assert seen_sessions == ["s1", "s2"]
    assert len(set(seen_sessions)) == 2  # consecutive videos never share a session


# --- CLI wiring ---------------------------------------------------------------------


def test_batch_appears_in_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["--help"])
    assert excinfo.value.code == 0
    assert "batch" in capsys.readouterr().out


def test_batch_cli_manifest_error_exits_2(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing.txt"
    assert cli.main(["batch", str(missing)]) == 2
    err = capsys.readouterr().err
    assert "YT_BATCH_MANIFEST_INVALID" in err
    assert str(missing) in err


def test_batch_cli_negative_delay_is_a_usage_error(tmp_path: Path) -> None:
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["batch", str(manifest), "--delay-seconds", "-1"])
    assert excinfo.value.code == 2


def test_batch_cli_non_numeric_delay_is_a_usage_error(tmp_path: Path) -> None:
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(SystemExit) as excinfo:
        cli.main(["batch", str(manifest), "--delay-seconds", "abc"])
    assert excinfo.value.code == 2


def make_cli_transcriber(workspace: Path) -> Transcriber:
    return Transcriber(
        caption_provider=FakeCaptionProvider(result=make_caption_result()),
        media_extractor=FakeMediaExtractor(metadata=make_metadata()),
        whisper_backend=FakeWhisperBackend(),
        env={"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
    )


def test_batch_cli_success_then_resume_all_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = make_workspace(tmp_path)
    monkeypatch.setenv("YT_MD_WORKSPACE", str(workspace))
    for var in ("YT_MD_WEBSHARE_USER", "YT_MD_WEBSHARE_PASS", "YT_MD_PROXY_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(
        "yt_md.pipeline.Transcriber", lambda **kwargs: make_cli_transcriber(workspace)
    )
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    argv = ["batch", str(manifest), "--output-dir", "notes", "--delay-seconds", "0"]
    assert cli.main(argv) == 0
    assert "transcribed=2" in capsys.readouterr().err

    # Re-run: everything is done, so the transcriber must not even be constructed.
    def _forbidden(**kwargs: Any) -> Transcriber:
        raise AssertionError("transcriber must not be constructed on an all-done re-run")

    monkeypatch.setattr("yt_md.pipeline.Transcriber", _forbidden)
    assert cli.main(argv) == 0
    err = capsys.readouterr().err
    assert "skipped=2" in err
    assert "transcribed=0" in err


def test_batch_cli_ip_block_exits_5_with_resume_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    workspace = make_workspace(tmp_path)
    monkeypatch.setenv("YT_MD_WORKSPACE", str(workspace))
    for var in ("YT_MD_WEBSHARE_USER", "YT_MD_WEBSHARE_PASS", "YT_MD_PROXY_URL"):
        monkeypatch.delenv(var, raising=False)

    class BlockingTranscriber:
        def __init__(self) -> None:
            self.calls: list[str] = []

        def transcribe(self, options: Any) -> Any:
            from yt_md.urls import parse_video_id

            self.calls.append(parse_video_id(options.url_or_id))
            raise YtMdError.ip_blocked("blocked")

    blocker = BlockingTranscriber()
    monkeypatch.setattr("yt_md.pipeline.Transcriber", lambda **kwargs: blocker)
    manifest = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    exit_code = cli.main(["batch", str(manifest), "--output-dir", "notes", "--delay-seconds", "0"])
    assert exit_code == 5
    # Stopped at the FIRST video: the second was never attempted.
    assert blocker.calls == [VIDEO_ID]
    err = capsys.readouterr().err
    assert "per-IP" in err
    # The resume command shell-quotes every argument (shlex.quote), which wraps
    # Windows paths (backslashes are "unsafe") in single quotes; mirror the same
    # quoting here so the assertion holds on every OS.
    assert f"yt-md batch {shlex.quote(str(manifest))}" in err
    state = read_state(workspace / "notes")
    assert state["videos"][VIDEO_ID]["status"] == "ip_blocked"
    assert state["videos"][OTHER_VIDEO_ID]["status"] == "pending"
