"""Research Reference Table (RRT) generator tests (round-3 M4).

``yt-md index`` builds the RRT OFFLINE from a manifest (the same text/JSON/CSV
formats ``yt-md batch`` accepts — one shared parser) plus the notes on disk.
Everything here is deterministic and fully offline: temp-file manifests, notes
written by the real ``formatter.write_note`` (or hand-written frontmatter for
hostile-input cases), a hand-seeded batch state file, and injected streams.
No network I/O occurs; one test booby-traps the socket layer to prove it.

Windows-CI rule (learned in M2): never assert raw absolute-path substrings in
emitted text — compare ``Path.name`` values and POSIX-normalized relative
links only.
"""

from __future__ import annotations

import csv
import io
import json
import socket
from pathlib import Path
from typing import Any

import pytest
from yt_md import cli
from yt_md.batch import BATCH_STATE_FILENAME
from yt_md.errors import YtMdError
from yt_md.index import IndexOptions, run_index
from ytmd_testkit import VIDEO_ID, make_segments, make_workspace

OTHER_VIDEO_ID = "jNQXAC9IVRw"
THIRD_VIDEO_ID = "aqz-KE-bpKQ"
FOURTH_VIDEO_ID = "M7lc1UVf-VE"

STATUS_READY = "Transcript Ready"
STATUS_PENDING = "Pending"
STATUS_BLOCKED = "IP Blocked"


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A temporary workspace directory (never the home folder or a root)."""
    return make_workspace(tmp_path)


def write_manifest(tmp_path: Path, text: str, name: str = "list.txt") -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def make_note(
    output_dir: Path,
    video_id: str,
    *,
    title: str = "Example Tutorial for Testing",
    upload_date: str = "2026-01-15",
    extracted_at: str = "2026-12-01T10:00:00+00:00",
) -> Path:
    """A real note written by formatter.write_note (the production writer)."""
    from yt_md.formatter import write_note

    result = write_note(
        output_dir,
        video_id=video_id,
        source_url=f"https://www.youtube.com/watch?v={video_id}",
        title=title,
        channel="Example Channel",
        upload_date=upload_date,
        duration_seconds=60,
        tier="captions_manual",
        asr_model=None,
        language="en",
        source_language="en",
        is_translated=False,
        segments=make_segments(2),
        creator_chapters=[],
        extracted_at_utc=extracted_at,
    )
    return result.output_path


def write_state(output_dir: Path, videos: dict[str, dict[str, Any]]) -> Path:
    """Seed the M2 batch state file with per-video records."""
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / BATCH_STATE_FILENAME
    path.write_text(json.dumps({"version": 1, "videos": videos}), encoding="utf-8")
    return path


def run(
    workspace: Path,
    source: Path,
    *,
    output_dir: str = "notes",
    output: str | None = None,
    output_format: str | None = None,
    allow_external: bool = False,
) -> tuple[Any, str, str]:
    """Run run_index with injected streams; return (summary, stdout, stderr)."""
    out = io.StringIO()
    err = io.StringIO()
    summary = run_index(
        str(source),
        IndexOptions(
            output_dir=output_dir,
            output=output,
            output_format=output_format,
            allow_external_output=allow_external,
        ),
        env={"YT_MD_WORKSPACE": str(workspace)},
        cwd=workspace,
        out=out,
        err=err,
    )
    return summary, out.getvalue(), err.getvalue()


# --- Shared manifest parsing (one implementation with yt-md batch) -------------


def test_index_accepts_text_manifest(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(
        tmp_path,
        f"# comment\n\nhttps://www.youtube.com/watch?v={VIDEO_ID}\n{OTHER_VIDEO_ID}\n",
    )
    summary, _, _ = run(workspace, source)
    assert [row.ref_id for row in summary.rows] == ["RRT-001", "RRT-002"]
    assert [row.status for row in summary.rows] == [STATUS_PENDING, STATUS_PENDING]


def test_index_accepts_json_manifest_with_rrt_fields(workspace: Path, tmp_path: Path) -> None:
    payload = [
        {
            "ref_id": "RRT-007",
            "title": "First Video",
            "url": f"https://www.youtube.com/watch?v={VIDEO_ID}",
            "date_added": "2026-11-30",
        },
        {"video_id": OTHER_VIDEO_ID},
    ]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    summary, _, _ = run(workspace, source)
    assert [row.ref_id for row in summary.rows] == ["RRT-007", "RRT-002"]
    assert summary.rows[0].title == "First Video"
    assert summary.rows[0].date_added == "2026-11-30"


def test_index_accepts_csv_manifest(workspace: Path, tmp_path: Path) -> None:
    text = (
        "ref_id,title,url,date_added\n"
        f"RRT-001,First Video,https://youtu.be/{VIDEO_ID},2026-11-30\n"
        f"RRT-002,,{OTHER_VIDEO_ID},\n"
    )
    source = write_manifest(tmp_path, text, name="list.csv")
    summary, _, _ = run(workspace, source)
    assert [row.ref_id for row in summary.rows] == ["RRT-001", "RRT-002"]
    assert summary.rows[0].title == "First Video"
    assert summary.rows[1].title == OTHER_VIDEO_ID  # fallback: the video ID


def test_index_shares_batch_manifest_parser(
    workspace: Path, tmp_path: Path, monkeypatch: Any
) -> None:
    """One shared implementation: index calls batch.load_manifest (spied)."""
    import yt_md.batch as batch_module

    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    calls: list[Path] = []
    original = batch_module.load_manifest

    def spy(path: Path) -> Any:
        calls.append(path)
        return original(path)

    monkeypatch.setattr(batch_module, "load_manifest", spy)
    run(workspace, source)
    assert calls == [source]


def test_index_malformed_manifest_row_raises_usage_error(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\nhttps://example.com/not-youtube\n")
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, source)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2
    assert "line 2" in excinfo.value.message


def test_index_empty_manifest_is_a_usage_error(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, "# only a comment\n\n")
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, source)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2


def test_index_missing_manifest_file_is_a_usage_error(workspace: Path, tmp_path: Path) -> None:
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, tmp_path / "missing.txt")
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2


# --- Rows: order, ref IDs, status precedence, dates, titles, links --------------


def test_rows_follow_manifest_order_including_pending(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    make_note(notes, OTHER_VIDEO_ID)  # only the MIDDLE row has a note
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n{THIRD_VIDEO_ID}\n")
    summary, _, _ = run(workspace, source)
    assert [row.ref_id for row in summary.rows] == ["RRT-001", "RRT-002", "RRT-003"]
    assert [row.status for row in summary.rows] == [
        STATUS_PENDING,
        STATUS_READY,
        STATUS_PENDING,
    ]


def test_ref_id_manifest_value_wins_else_sequential_position(
    workspace: Path, tmp_path: Path
) -> None:
    payload = [
        {"video_id": VIDEO_ID},
        {"ref_id": "RRT-042", "video_id": OTHER_VIDEO_ID},
        {"video_id": THIRD_VIDEO_ID},
    ]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    summary, _, _ = run(workspace, source)
    # Position-based sequential IDs: the row's 1-based manifest position.
    assert [row.ref_id for row in summary.rows] == ["RRT-001", "RRT-042", "RRT-003"]


def test_status_note_on_disk_beats_ip_blocked_state(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    write_state(notes, {VIDEO_ID: {"status": "ip_blocked", "error": "YT_IP_BLOCKED"}})
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source)
    assert summary.rows[0].status == STATUS_READY


def test_status_ip_blocked_from_batch_state(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    write_state(
        notes,
        {
            VIDEO_ID: {"status": "ip_blocked", "error": "YT_IP_BLOCKED"},
            OTHER_VIDEO_ID: {"status": "failed", "error": "YT_VIDEO_UNAVAILABLE"},
        },
    )
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n{THIRD_VIDEO_ID}\n")
    summary, _, _ = run(workspace, source)
    assert [row.status for row in summary.rows] == [
        STATUS_BLOCKED,
        STATUS_PENDING,  # failed is not ip_blocked -> Pending
        STATUS_PENDING,
    ]


def test_status_done_state_without_note_file_is_pending(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    write_state(notes, {VIDEO_ID: {"status": "done", "note": "gone.md"}})
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source)
    assert summary.rows[0].status == STATUS_PENDING


def test_corrupt_state_file_is_a_clean_usage_error(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    notes.mkdir(parents=True)
    (notes / BATCH_STATE_FILENAME).write_text("{not json", encoding="utf-8")
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, source)
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2


def test_date_added_precedence(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID, extracted_at="2026-12-01T10:00:00+00:00")
    make_note(notes, OTHER_VIDEO_ID, extracted_at="not-a-date", upload_date="2026-01-15")
    payload = [
        {"video_id": VIDEO_ID, "date_added": "2026-11-30"},  # manifest wins
        {"video_id": OTHER_VIDEO_ID},  # falls back to note upload_date
        {"video_id": THIRD_VIDEO_ID},  # no note -> empty
        {"video_id": FOURTH_VIDEO_ID, "date_added": "2026-11-29"},
    ]
    # Fourth row: manifest date wins even with no note.
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    summary, _, _ = run(workspace, source)
    assert [row.date_added for row in summary.rows] == [
        "2026-11-30",
        "2026-01-15",
        "",
        "2026-11-29",
    ]


def test_date_added_falls_back_to_note_extracted_date(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID, extracted_at="2026-12-01T10:00:00+00:00")
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source)
    assert summary.rows[0].date_added == "2026-12-01"


def test_title_precedence_manifest_then_note_then_video_id(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID, title="Note Title")
    make_note(notes, OTHER_VIDEO_ID, title="Other Note Title")
    payload = [
        {"video_id": VIDEO_ID, "title": "Manifest Title"},  # manifest wins
        {"video_id": OTHER_VIDEO_ID},  # note frontmatter title
        {"video_id": THIRD_VIDEO_ID},  # no title anywhere -> video ID
    ]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    summary, _, _ = run(workspace, source)
    assert [row.title for row in summary.rows] == [
        "Manifest Title",
        "Other Note Title",
        THIRD_VIDEO_ID,
    ]


def test_join_uses_frontmatter_video_id_not_filename(workspace: Path, tmp_path: Path) -> None:
    """A note whose filename does NOT start with the video ID still joins."""
    notes = workspace / "notes"
    note = make_note(notes, VIDEO_ID)
    renamed = notes / "random-name-without-id.md"
    note.rename(renamed)
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source)
    assert summary.rows[0].status == STATUS_READY
    assert summary.rows[0].transcript_link.endswith(renamed.name)


def test_transcript_link_relative_to_output_file_dir(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    note = make_note(notes, VIDEO_ID)
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")

    # Output at the workspace root: link is notes/<name>.
    summary, _, _ = run(workspace, source, output="rrt.html")
    assert summary.rows[0].transcript_link == f"notes/{note.name}"
    assert "\\" not in summary.rows[0].transcript_link  # POSIX separators always

    # Output one level down: link gains a ../ prefix.
    summary2, _, _ = run(workspace, source, output="reports/rrt.html")
    assert summary2.rows[0].transcript_link == f"../notes/{note.name}"


def test_pending_row_has_empty_transcript_link(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source, output="rrt.html")
    assert summary.rows[0].status == STATUS_PENDING
    assert summary.rows[0].transcript_link == ""


def test_duplicate_manifest_rows_are_kept(workspace: Path, tmp_path: Path) -> None:
    """The manifest is the source of truth: every row appears, duplicates included."""
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source)
    assert [row.ref_id for row in summary.rows] == ["RRT-001", "RRT-002"]


# --- Orphan and unjoinable notes -------------------------------------------------


def test_orphan_notes_warned_and_excluded(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    orphan = make_note(notes, FOURTH_VIDEO_ID)  # not in the manifest
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, err = run(workspace, source)
    assert [row.ref_id for row in summary.rows] == ["RRT-001"]
    assert summary.orphans == [orphan.name]
    assert orphan.name in err
    assert "orphan" in err.lower()


def test_note_with_unreadable_frontmatter_warns_and_is_skipped(
    workspace: Path, tmp_path: Path
) -> None:
    notes = workspace / "notes"
    notes.mkdir(parents=True)
    broken = notes / "broken-note.md"
    broken.write_text("no frontmatter here\n", encoding="utf-8")
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, err = run(workspace, source)
    assert summary.rows[0].status == STATUS_PENDING  # not joinable -> not ready
    assert broken.name in err


def test_duplicate_notes_for_one_video_warn_and_keep_first(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    first = make_note(notes, VIDEO_ID, title="First")
    second = make_note(notes, VIDEO_ID, title="Second")
    # Deterministic order: sorted filenames; keep the first, warn about the rest.
    keep, drop = sorted([first, second], key=lambda p: p.name)
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, err = run(workspace, source)
    assert summary.rows[0].status == STATUS_READY
    assert summary.rows[0].transcript_link.endswith(keep.name)
    assert drop.name in err


# --- HTML output -------------------------------------------------------------------


def test_html_structure_and_links(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    note = make_note(notes, VIDEO_ID, title="Example Tutorial for Testing")
    payload = [
        {"ref_id": "RRT-001", "title": "Manifest Title", "video_id": VIDEO_ID},
        {"ref_id": "RRT-002", "video_id": OTHER_VIDEO_ID},
    ]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    _, html, _ = run(workspace, source, output_format="html")
    assert "<!DOCTYPE html>" in html
    assert "<h1>Research Reference Table (RRT)</h1>" in html
    assert "Generated offline by yt-md index" in html  # subtitle line
    assert "2 references" in html
    for header in (
        "Ref ID",
        "YouTube Video Link",
        "Transcript File Link",
        "Status",
        "Date Added",
    ):
        assert f"<th>{header}</th>" in html
    # Title hyperlinked to the CANONICAL watch URL.
    assert f'<a href="https://www.youtube.com/watch?v={VIDEO_ID}">Manifest Title</a>' in html
    # Transcript link is a local relative link.
    assert f'<a href="notes/{note.name}">notes/{note.name}</a>' in html
    assert f"<td>{STATUS_READY}</td>" in html
    assert f"<td>{STATUS_PENDING}</td>" in html


def test_html_escapes_hostile_manifest_title(workspace: Path, tmp_path: Path) -> None:
    hostile = '<script>alert("x")</script> & "quotes" <img src=x onerror=alert(1)>'
    payload = [{"video_id": VIDEO_ID, "title": hostile}]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    _, html, _ = run(workspace, source, output_format="html")
    lowered = html.lower()
    assert "<script" not in lowered
    assert "<img" not in lowered
    assert "&lt;script&gt;" in html
    assert "&quot;" in html  # quotes escaped
    assert "javascript:" not in lowered


def test_html_never_emits_non_http_hrefs_from_note_frontmatter(
    workspace: Path, tmp_path: Path
) -> None:
    """A hostile note source_url (javascript:) must never reach an href."""
    notes = workspace / "notes"
    notes.mkdir(parents=True)
    (notes / "hostile.md").write_text(
        "---\n"
        f"video_id: {VIDEO_ID}\n"
        "source_url: javascript:alert(1)\n"
        "title: Hostile Note\n"
        "---\nbody\n",
        encoding="utf-8",
    )
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    _, html, _ = run(workspace, source, output_format="html")
    assert "javascript:" not in html.lower()
    assert f'href="https://www.youtube.com/watch?v={VIDEO_ID}"' in html


def test_html_is_fully_static(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    _, html, _ = run(workspace, source, output_format="html")
    lowered = html.lower()
    assert "<script" not in lowered
    assert " src=" not in lowered  # no external assets
    assert "<link" not in lowered
    assert "@import" not in lowered
    assert "onerror" not in lowered
    assert "javascript:" not in lowered


def test_html_escapes_hostile_ref_id_and_date(workspace: Path, tmp_path: Path) -> None:
    payload = [
        {
            "ref_id": '<b class="x">RRT-001</b>',
            "video_id": VIDEO_ID,
            "date_added": "2026-11-30<script>",
        }
    ]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    _, html, _ = run(workspace, source, output_format="html")
    assert "<b class=" not in html
    assert "&lt;b class=" in html
    assert "<script>" not in html


# --- Markdown output ----------------------------------------------------------------


def test_markdown_structure_and_links(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    note = make_note(notes, VIDEO_ID)
    payload = [
        {"ref_id": "RRT-001", "title": "Manifest Title", "video_id": VIDEO_ID},
        {"ref_id": "RRT-002", "video_id": OTHER_VIDEO_ID},
    ]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    _, md, _ = run(workspace, source, output_format="markdown")
    assert "# Research Reference Table (RRT)" in md
    assert "| Ref ID | YouTube Video Link | Transcript File Link | Status | Date Added |" in md
    assert f"[Manifest Title](https://www.youtube.com/watch?v={VIDEO_ID})" in md
    assert f"[notes/{note.name}](notes/{note.name})" in md
    assert STATUS_READY in md
    assert STATUS_PENDING in md


def test_markdown_escapes_pipes_in_titles(workspace: Path, tmp_path: Path) -> None:
    payload = [{"video_id": VIDEO_ID, "title": "A | B"}]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    _, md, _ = run(workspace, source, output_format="markdown")
    assert "A \\| B" in md


# --- CSV output ---------------------------------------------------------------------


def test_csv_round_trips_quoting(workspace: Path, tmp_path: Path) -> None:
    title = 'Comma, and "quote"'
    payload = [
        {"ref_id": "RRT-001", "title": title, "video_id": VIDEO_ID, "date_added": "2026-11-30"},
        {"ref_id": "RRT-002", "video_id": OTHER_VIDEO_ID},
    ]
    source = write_manifest(tmp_path, json.dumps(payload), name="list.json")
    _, text, _ = run(workspace, source, output_format="csv")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0] == [
        "Ref ID",
        "Title",
        "Video URL",
        "Transcript File Link",
        "Status",
        "Date Added",
    ]
    assert rows[1][0] == "RRT-001"
    assert rows[1][1] == title  # proper quoting round-trips commas and quotes
    assert rows[1][2] == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert rows[1][4] == STATUS_PENDING
    assert rows[1][5] == "2026-11-30"
    assert rows[2][1] == OTHER_VIDEO_ID
    assert rows[2][3] == ""  # pending row: empty transcript link
    assert rows[2][5] == ""


# --- Format selection and output writing ---------------------------------------------


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("rrt.html", "html"),
        ("rrt.htm", "html"),
        ("rrt.md", "markdown"),
        ("rrt.markdown", "markdown"),
        ("rrt.csv", "csv"),
    ],
)
def test_format_inferred_from_output_extension(
    workspace: Path, tmp_path: Path, filename: str, expected: str
) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source, output=filename)
    assert summary.output_format == expected
    assert summary.output_path is not None
    assert summary.output_path.name == filename
    written = summary.output_path.read_text(encoding="utf-8")
    if expected == "html":
        assert "<!DOCTYPE html>" in written
    elif expected == "markdown":
        assert "| Ref ID |" in written
    else:
        assert written.splitlines()[0].startswith("Ref ID")


def test_format_flag_overrides_extension(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source, output="rrt.csv", output_format="html")
    assert summary.output_format == "html"
    assert summary.output_path is not None
    assert "<!DOCTYPE html>" in summary.output_path.read_text(encoding="utf-8")


def test_stdout_defaults_to_html(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, out, _ = run(workspace, source)
    assert summary.output_format == "html"
    assert summary.output_path is None
    assert "<h1>Research Reference Table (RRT)</h1>" in out


def test_stdout_markdown_uses_cwd_as_link_base(workspace: Path, tmp_path: Path) -> None:
    notes = workspace / "notes"
    note = make_note(notes, VIDEO_ID)
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    # cwd = workspace -> link relative to the workspace root.
    _, md, _ = run(workspace, source, output_format="markdown")
    assert f"[notes/{note.name}](notes/{note.name})" in md


def test_unknown_extension_without_format_is_a_clean_error(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, source, output="rrt.txt")
    assert excinfo.value.exit_code == 2


def test_invalid_format_value_is_a_clean_error(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, source, output_format="pdf")
    assert excinfo.value.exit_code == 2


def test_output_file_written_and_stdout_stays_clean(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, out, err = run(workspace, source, output="reports/rrt.html")
    assert summary.output_path is not None
    assert summary.output_path.parent.name == "reports"
    assert summary.output_path.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert out == ""  # table goes to the file, not stdout
    assert "index summary" in err


def test_unwritable_output_path_is_a_clean_error(workspace: Path, tmp_path: Path) -> None:
    """Output path is an existing DIRECTORY -> OSError -> clean exit-2 error."""
    (workspace / "rrt.html").mkdir()
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, source, output="rrt.html")
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    assert excinfo.value.exit_code == 2


def test_output_outside_workspace_rejected_without_flag(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.html"  # tmp_path is the workspace's parent
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, source, output=str(outside))
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    assert excinfo.value.exit_code == 2


def test_output_outside_workspace_allowed_with_flag(workspace: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside.html"
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    summary, _, _ = run(workspace, source, output=str(outside), allow_external=True)
    # Name-based comparison (resolved paths may differ through OS symlinks).
    assert summary.output_path is not None
    assert summary.output_path.name == "outside.html"
    assert outside.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")


def test_output_path_traversal_rejected(workspace: Path, tmp_path: Path) -> None:
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    with pytest.raises(YtMdError) as excinfo:
        run(workspace, source, output="../escape.html")
    assert excinfo.value.code == "YT_OUTPUT_PATH_UNSAFE"
    assert excinfo.value.exit_code == 2


# --- Offline guarantee ----------------------------------------------------------------


def test_index_makes_no_network_calls(workspace: Path, tmp_path: Path, monkeypatch: Any) -> None:
    """Booby-trap the socket layer: any network attempt fails the test."""

    def _boom(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("network access attempted during yt-md index")

    monkeypatch.setattr(socket, "socket", _boom)
    monkeypatch.setattr(socket, "create_connection", _boom)
    import urllib.request

    monkeypatch.setattr(urllib.request, "urlopen", _boom)

    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    summary, _, _ = run(workspace, source, output_format="html")
    assert [row.status for row in summary.rows] == [STATUS_READY, STATUS_PENDING]


# --- CLI wiring ------------------------------------------------------------------------


def test_cli_index_writes_html_file(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("YT_MD_WORKSPACE", str(workspace))
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n{OTHER_VIDEO_ID}\n")
    exit_code = cli.main(["index", str(source), "--output-dir", "notes", "--output", "rrt.html"])
    assert exit_code == 0
    written = (workspace / "rrt.html").read_text(encoding="utf-8")
    assert "<h1>Research Reference Table (RRT)</h1>" in written
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "index summary" in captured.err


def test_cli_index_stdout(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("YT_MD_WORKSPACE", str(workspace))
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    assert cli.main(["index", str(source), "--output-dir", "notes"]) == 0
    captured = capsys.readouterr()
    assert "<h1>Research Reference Table (RRT)</h1>" in captured.out


def test_cli_index_malformed_manifest_exits_2_without_traceback(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("YT_MD_WORKSPACE", str(workspace))
    source = write_manifest(tmp_path, f"{VIDEO_ID}\nhttps://example.com/nope\n")
    assert cli.main(["index", str(source), "--output-dir", "notes"]) == 2
    err = capsys.readouterr().err
    assert "YT_BATCH_MANIFEST_INVALID" in err
    assert "line 2" in err
    assert "Traceback" not in err


def test_cli_index_unwritable_output_exits_2_without_traceback(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("YT_MD_WORKSPACE", str(workspace))
    (workspace / "rrt.html").mkdir()  # output path is a directory
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    assert cli.main(["index", str(source), "--output-dir", "notes", "--output", "rrt.html"]) == 2
    err = capsys.readouterr().err
    assert "YT_OUTPUT_PATH_UNSAFE" in err
    assert "Traceback" not in err


def test_cli_index_unknown_extension_exits_2_without_traceback(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("YT_MD_WORKSPACE", str(workspace))
    source = write_manifest(tmp_path, f"{VIDEO_ID}\n")
    assert cli.main(["index", str(source), "--output-dir", "notes", "--output", "rrt.txt"]) == 2
    err = capsys.readouterr().err
    assert "Traceback" not in err
