"""Google Sheets/Drive RRT sync tests (round-3 M5).

``yt-md sheets sync`` computes the SAME RRT rows as ``yt-md index`` (via
``index.collect_rrt_rows``), uploads each ``Transcript Ready`` note to the
configured Drive folder (multipart upload), and writes the rows to the
configured spreadsheet with HYPERLINK formulas, keyed on Ref ID so re-runs
update instead of duplicating.

Everything here is deterministic and FULLY OFFLINE: all HTTP goes through an
injected fake transport (a stateful in-memory Google backend); no real
``requests``/``google-auth`` call, no real credential file, no network. The
missing-extra path is proven with a transport factory that fails the test if
called (zero network attempts).

Windows-CI rule (learned in M2): never assert raw absolute-path substrings —
compare ``Path.name`` values and POSIX-normalized strings only.
"""

from __future__ import annotations

import importlib.util
import io
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from yt_md import cli
from yt_md.batch import BATCH_STATE_FILENAME
from yt_md.errors import YtMdError
from yt_md.index import RRT_HEADERS
from yt_md.models import DEFAULT_OUTPUT_DIR
from yt_md.sheets import (
    ENV_CREDENTIALS,
    ENV_DRIVE_FOLDER_ID,
    ENV_SPREADSHEET_ID,
    SheetsSyncOptions,
    TransportResponse,
    hyperlink_formula,
    probe_sheets_status,
    run_sheets_sync,
)
from ytmd_testkit import VIDEO_ID, make_segments, make_workspace

OTHER_VIDEO_ID = "jNQXAC9IVRw"

SPREADSHEET_ID = "sheet-abc-123"
FOLDER_ID = "folder-xyz-789"
CREDENTIALS_PATH = "service-account.json"  # relative; never a real file

STATUS_READY = "Transcript Ready"
STATUS_PENDING = "Pending"
STATUS_BLOCKED = "IP Blocked"


# --- Fakes -----------------------------------------------------------------------------


@dataclass
class RecordedRequest:
    """One HTTP request the sync made through the transport seam."""

    method: str
    url: str
    params: dict[str, str] | None
    json_body: Any
    data: bytes | None
    content_type: str | None


class FakeGoogleBackend:
    """A stateful in-memory fake of the Sheets v4 + Drive v3 REST APIs.

    Records every request, persists sheet values and Drive files across calls
    (so a second sync run sees the first run's writes — the idempotency
    proof), and returns canned API-shaped responses. Fully offline.
    """

    def __init__(self) -> None:
        self.requests: list[RecordedRequest] = []
        self.sheet_values: list[list[str]] = []
        self.drive_files: dict[str, tuple[str, str]] = {}  # name -> (id, webViewLink)
        self._next_file_number = 1
        #: When set, every response is this status with this body (error mapping).
        self.forced_status: int | None = None
        #: When set, request() raises this instead of responding (network errors).
        self.forced_exception: Exception | None = None

    def __call__(self, request: RecordedRequest) -> TransportResponse:
        self.requests.append(request)
        if self.forced_exception is not None:
            raise self.forced_exception
        if self.forced_status is not None:
            return TransportResponse(self.forced_status, '{"error": "forced"}')
        if request.method == "GET" and "/values/" in request.url:
            if not self.sheet_values:
                return TransportResponse(200, "{}")  # empty sheet: no "values" key
            return TransportResponse(200, json.dumps({"values": self.sheet_values}))
        if request.method == "POST" and request.url.endswith(":batchUpdate"):
            body = request.json_body or {}
            for entry in body.get("data", []):
                row_number = int(entry["range"].split(":")[0][1:])
                values = entry["values"][0]
                while len(self.sheet_values) < row_number:
                    self.sheet_values.append([""] * 5)
                self.sheet_values[row_number - 1] = [str(cell) for cell in values]
            return TransportResponse(200, '{"totalUpdatedRows": 1}')
        if request.method == "POST" and ":append" in request.url:
            body = request.json_body or {}
            for row in body.get("values", []):
                self.sheet_values.append([str(cell) for cell in row])
            return TransportResponse(200, "{}")
        if request.method == "GET" and request.url.endswith("/drive/v3/files"):
            query = (request.params or {}).get("q", "")
            files = [
                {"id": file_id, "name": name, "webViewLink": link}
                for name, (file_id, link) in sorted(self.drive_files.items())
                if f"name = '{name}'" in query
            ]
            return TransportResponse(200, json.dumps({"files": files}))
        if request.method == "POST" and "/upload/drive/v3/files" in request.url:
            metadata = _multipart_metadata(request.data or b"")
            name = str(metadata["name"])
            file_id = f"file-{self._next_file_number}"
            self._next_file_number += 1
            link = f"https://drive.google.com/file/d/{file_id}/view"
            self.drive_files[name] = (file_id, link)
            return TransportResponse(
                200, json.dumps({"id": file_id, "name": name, "webViewLink": link})
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    def request(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, str] | None = None,
        json_body: Any = None,
        data: bytes | None = None,
        content_type: str | None = None,
        timeout: float = 30.0,
    ) -> TransportResponse:
        """The HttpTransport seam: record the call, then route it."""
        del timeout
        return self(
            RecordedRequest(
                method=method,
                url=url,
                params=dict(params) if params else None,
                json_body=json_body,
                data=data,
                content_type=content_type,
            )
        )

    def find(self, method: str, url_part: str) -> list[RecordedRequest]:
        """The recorded requests matching a method and URL substring."""
        return [r for r in self.requests if r.method == method and url_part in r.url]


def _multipart_metadata(data: bytes) -> dict[str, Any]:
    """Extract the JSON metadata part from a multipart/related upload body."""
    text = data.decode("utf-8")
    start = text.index("{")
    end = text.index("}", start) + 1
    payload: Any = json.loads(text[start:end])
    assert isinstance(payload, dict)
    return payload


# --- Helpers ---------------------------------------------------------------------------


@pytest.fixture()
def workspace(tmp_path: Path) -> Path:
    """A temporary workspace directory (never the home folder or a root)."""
    return make_workspace(tmp_path)


def make_note(output_dir: Path, video_id: str, *, title: str = "Example Tutorial") -> Path:
    """A real note written by formatter.write_note (the production writer)."""
    from yt_md.formatter import write_note

    result = write_note(
        output_dir,
        video_id=video_id,
        source_url=f"https://www.youtube.com/watch?v={video_id}",
        title=title,
        channel="Example Channel",
        upload_date="2026-01-15",
        duration_seconds=60,
        tier="captions_manual",
        asr_model=None,
        language="en",
        source_language="en",
        is_translated=False,
        segments=make_segments(2),
        creator_chapters=[],
        extracted_at_utc="2026-12-01T10:00:00+00:00",
    )
    return result.output_path


def write_manifest(tmp_path: Path, rows: list[dict[str, str]], name: str = "list.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(rows), encoding="utf-8")
    return path


def write_state(output_dir: Path, videos: dict[str, dict[str, Any]]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / BATCH_STATE_FILENAME).write_text(
        json.dumps({"version": 1, "videos": videos}), encoding="utf-8"
    )


@dataclass
class SyncRun:
    """The captured result of one run_sheets_sync call."""

    summary: Any
    err: str
    backend: FakeGoogleBackend
    factory_paths: list[str]


def run_sync(
    workspace: Path,
    source: Path,
    backend: FakeGoogleBackend,
    monkeypatch: pytest.MonkeyPatch,
    *,
    options: SheetsSyncOptions | None = None,
    env_extra: dict[str, str] | None = None,
) -> SyncRun:
    """Run run_sheets_sync with the probe forced to installed + fake transport."""
    import yt_md.sheets as sheets_module

    monkeypatch.setattr(sheets_module, "probe_sheets_status", lambda: "installed")
    factory_paths: list[str] = []

    def factory(path: str) -> FakeGoogleBackend:
        factory_paths.append(path)
        return backend

    err = io.StringIO()
    env = {"YT_MD_WORKSPACE": str(workspace)}
    if env_extra:
        env.update(env_extra)
    resolved_options = options or SheetsSyncOptions(
        output_dir="notes",
        spreadsheet_id=SPREADSHEET_ID,
        drive_folder_id=FOLDER_ID,
        credentials_path=CREDENTIALS_PATH,
    )
    if options is not None and options.output_dir == DEFAULT_OUTPUT_DIR:
        # Tests write notes under workspace/"notes"; keep the default only
        # when the caller explicitly chose another directory.
        resolved_options = SheetsSyncOptions(
            output_dir="notes",
            spreadsheet_id=options.spreadsheet_id,
            drive_folder_id=options.drive_folder_id,
            credentials_path=options.credentials_path,
            allow_external_output=options.allow_external_output,
        )
    summary = run_sheets_sync(
        str(source),
        resolved_options,
        env=env,
        cwd=workspace,
        transport_factory=factory,
        err=err,
    )
    return SyncRun(
        summary=summary, err=err.getvalue(), backend=backend, factory_paths=factory_paths
    )


# --- Missing extra: fail fast, zero network ----------------------------------------------


def test_probe_not_installed_when_google_auth_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    real_find_spec = importlib.util.find_spec

    def fake_find_spec(name: str, package: Any = None) -> Any:
        if name == "google.auth":
            return None
        return real_find_spec(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", fake_find_spec)
    assert probe_sheets_status() == "not_installed"


def test_probe_not_installed_when_find_spec_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(name: str, package: Any = None) -> Any:
        raise ImportError("no parent package")

    monkeypatch.setattr(importlib.util, "find_spec", boom)
    assert probe_sheets_status() == "not_installed"


def test_probe_installed_when_both_present(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda name, package=None: object())
    assert probe_sheets_status() == "installed"


def test_missing_extra_fails_fast_before_any_network(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """YT_SHEETS_NOT_INSTALLED (exit 6) fires before the transport is built."""
    import yt_md.sheets as sheets_module

    monkeypatch.setattr(sheets_module, "probe_sheets_status", lambda: "not_installed")

    def factory(path: str) -> FakeGoogleBackend:
        raise AssertionError("transport factory called despite missing extra")

    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    source = write_manifest(tmp_path, [{"video_id": VIDEO_ID}])
    with pytest.raises(YtMdError) as excinfo:
        run_sheets_sync(
            str(source),
            SheetsSyncOptions(
                spreadsheet_id=SPREADSHEET_ID,
                drive_folder_id=FOLDER_ID,
                credentials_path=CREDENTIALS_PATH,
            ),
            env={"YT_MD_WORKSPACE": str(workspace)},
            cwd=workspace,
            transport_factory=factory,
            err=io.StringIO(),
        )
    assert excinfo.value.code == "YT_SHEETS_NOT_INSTALLED"
    assert excinfo.value.exit_code == 6


# --- Configuration: env/arg precedence, missing values -----------------------------------


@pytest.mark.parametrize(
    "options,env_extra,missing",
    [
        (
            SheetsSyncOptions(drive_folder_id=FOLDER_ID, credentials_path=CREDENTIALS_PATH),
            {},
            "spreadsheet",
        ),
        (
            SheetsSyncOptions(spreadsheet_id=SPREADSHEET_ID, credentials_path=CREDENTIALS_PATH),
            {},
            "Drive folder",
        ),
        (
            SheetsSyncOptions(spreadsheet_id=SPREADSHEET_ID, drive_folder_id=FOLDER_ID),
            {},
            "credentials",
        ),
    ],
)
def test_missing_config_is_a_clean_exit_2_before_network(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    options: SheetsSyncOptions,
    env_extra: dict[str, str],
    missing: str,
) -> None:
    import yt_md.sheets as sheets_module

    monkeypatch.setattr(sheets_module, "probe_sheets_status", lambda: "installed")

    def factory(path: str) -> FakeGoogleBackend:
        raise AssertionError("transport factory called despite invalid config")

    source = write_manifest(tmp_path, [{"video_id": VIDEO_ID}])
    with pytest.raises(YtMdError) as excinfo:
        run_sheets_sync(
            str(source),
            options,
            env={"YT_MD_WORKSPACE": str(workspace), **env_extra},
            cwd=workspace,
            transport_factory=factory,
            err=io.StringIO(),
        )
    assert excinfo.value.code == "YT_SHEETS_CONFIG_INVALID"
    assert excinfo.value.exit_code == 2
    assert missing in excinfo.value.message


def test_env_vars_supply_ids_when_args_absent(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = FakeGoogleBackend()
    source = write_manifest(tmp_path, [{"video_id": OTHER_VIDEO_ID}])  # pending row only
    run = run_sync(
        workspace,
        source,
        backend,
        monkeypatch,
        options=SheetsSyncOptions(),
        env_extra={
            ENV_SPREADSHEET_ID: SPREADSHEET_ID,
            ENV_DRIVE_FOLDER_ID: FOLDER_ID,
            ENV_CREDENTIALS: CREDENTIALS_PATH,
        },
    )
    assert run.summary.exit_code == 0
    assert run.factory_paths == [CREDENTIALS_PATH]
    get_requests = backend.find("GET", "/values/")
    assert get_requests[0].url == (
        f"https://sheets.googleapis.com/v4/spreadsheets/{SPREADSHEET_ID}/values/A%3AE"
    )


def test_args_override_env_vars(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = FakeGoogleBackend()
    source = write_manifest(tmp_path, [{"video_id": OTHER_VIDEO_ID}])
    run = run_sync(
        workspace,
        source,
        backend,
        monkeypatch,
        options=SheetsSyncOptions(
            spreadsheet_id="arg-sheet",
            drive_folder_id="arg-folder",
            credentials_path="arg-creds.json",
        ),
        env_extra={
            ENV_SPREADSHEET_ID: "env-sheet",
            ENV_DRIVE_FOLDER_ID: "env-folder",
            ENV_CREDENTIALS: "env-creds.json",
        },
    )
    assert run.summary.exit_code == 0
    assert run.factory_paths == ["arg-creds.json"]
    get_requests = backend.find("GET", "/values/")
    assert "arg-sheet" in get_requests[0].url
    assert "env-sheet" not in get_requests[0].url


def test_credentials_load_failure_is_a_clean_config_error_without_leaks(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A broken credentials file maps to exit 2; the raw error text never leaks."""
    import yt_md.sheets as sheets_module

    monkeypatch.setattr(sheets_module, "probe_sheets_status", lambda: "installed")

    def factory(path: str) -> FakeGoogleBackend:
        raise OSError(f"top-secret machine path {path}")

    source = write_manifest(tmp_path, [{"video_id": VIDEO_ID}])
    with pytest.raises(YtMdError) as excinfo:
        run_sheets_sync(
            str(source),
            SheetsSyncOptions(
                spreadsheet_id=SPREADSHEET_ID,
                drive_folder_id=FOLDER_ID,
                credentials_path=CREDENTIALS_PATH,
            ),
            env={"YT_MD_WORKSPACE": str(workspace)},
            cwd=workspace,
            transport_factory=factory,
            err=io.StringIO(),
        )
    assert excinfo.value.code == "YT_SHEETS_CONFIG_INVALID"
    assert excinfo.value.exit_code == 2
    assert "top-secret" not in excinfo.value.message
    assert "OSError" in excinfo.value.message


def test_malformed_manifest_errors_before_any_network(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yt_md.sheets as sheets_module

    monkeypatch.setattr(sheets_module, "probe_sheets_status", lambda: "installed")

    def factory(path: str) -> FakeGoogleBackend:
        raise AssertionError("transport factory called despite malformed manifest")

    source = write_manifest(tmp_path, [{"video_id": "https://example.com/not-youtube"}])
    with pytest.raises(YtMdError) as excinfo:
        run_sheets_sync(
            str(source),
            SheetsSyncOptions(
                spreadsheet_id=SPREADSHEET_ID,
                drive_folder_id=FOLDER_ID,
                credentials_path=CREDENTIALS_PATH,
            ),
            env={"YT_MD_WORKSPACE": str(workspace)},
            cwd=workspace,
            transport_factory=factory,
            err=io.StringIO(),
        )
    assert excinfo.value.code == "YT_BATCH_MANIFEST_INVALID"
    assert excinfo.value.exit_code == 2


# --- Hyperlink formula --------------------------------------------------------------------


def test_hyperlink_formula_shape() -> None:
    assert hyperlink_formula("https://example.com/x", "Title") == (
        '=HYPERLINK("https://example.com/x","Title")'
    )


def test_hyperlink_formula_escapes_quotes_and_newlines() -> None:
    formula = hyperlink_formula("https://example.com/x", 'a "quoted"\ntitle')
    assert formula == '=HYPERLINK("https://example.com/x","a ""quoted"" title")'
    assert "\n" not in formula


# --- Happy path: payload shapes ------------------------------------------------------------


def test_sync_uploads_ready_note_and_appends_rows_with_hyperlinks(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = workspace / "notes"
    note_path = make_note(notes, VIDEO_ID, title="Example Tutorial")
    source = write_manifest(
        tmp_path,
        [
            {"video_id": VIDEO_ID, "ref_id": "RRT-001", "title": "Example Tutorial"},
            {"video_id": OTHER_VIDEO_ID, "ref_id": "RRT-002"},
        ],
    )
    backend = FakeGoogleBackend()
    run = run_sync(workspace, source, backend, monkeypatch)

    assert run.summary.exit_code == 0
    assert run.summary.rows_total == 2
    assert run.summary.rows_appended == 2
    assert run.summary.rows_updated == 0
    assert run.summary.files_uploaded == 1
    assert run.summary.files_reused == 0

    # (b) Drive: list-then-upload for the ready note only.
    list_requests = backend.find("GET", "/drive/v3/files")
    assert len(list_requests) == 1
    query = (list_requests[0].params or {}).get("q", "")
    assert f"name = '{note_path.name}'" in query
    assert f"'{FOLDER_ID}' in parents" in query
    upload_requests = backend.find("POST", "/upload/drive/v3/files")
    assert len(upload_requests) == 1
    upload = upload_requests[0]
    assert upload.url == "https://www.googleapis.com/upload/drive/v3/files"
    assert (upload.params or {}).get("uploadType") == "multipart"
    assert upload.content_type is not None
    assert upload.content_type.startswith("multipart/related; boundary=")
    assert upload.data is not None
    metadata = _multipart_metadata(upload.data)
    assert metadata == {"name": note_path.name, "parents": [FOLDER_ID]}
    assert note_path.read_bytes() in upload.data  # the media part carries the note

    # (c) Sheets: empty sheet -> ONE append carrying the header + both rows.
    appends = backend.find("POST", ":append")
    assert len(appends) == 1
    append = appends[0]
    assert append.url == (
        f"https://sheets.googleapis.com/v4/spreadsheets/{SPREADSHEET_ID}/values/A%3AE:append"
    )
    assert (append.params or {}).get("valueInputOption") == "USER_ENTERED"
    assert (append.params or {}).get("insertDataOption") == "INSERT_ROWS"
    values = (append.json_body or {})["values"]
    assert values[0] == list(RRT_HEADERS)
    ready_row, pending_row = values[1], values[2]
    # Ready row: Ref ID, HYPERLINK video link, HYPERLINK Drive link, status, date.
    assert ready_row[0] == "RRT-001"
    assert ready_row[1] == (
        f'=HYPERLINK("https://www.youtube.com/watch?v={VIDEO_ID}","Example Tutorial")'
    )
    assert ready_row[2].startswith('=HYPERLINK("https://drive.google.com/file/d/file-1/view"')
    assert note_path.name in ready_row[2]
    assert ready_row[3] == STATUS_READY
    assert ready_row[4] == "2026-12-01"
    # (e) Pending row: empty transcript link, its Status synced.
    assert pending_row[0] == "RRT-002"
    assert pending_row[2] == ""
    assert pending_row[3] == STATUS_PENDING
    assert "sheets sync summary" in run.err


def test_ip_blocked_row_syncs_its_status(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = workspace / "notes"
    write_state(notes, {OTHER_VIDEO_ID: {"status": "ip_blocked"}})
    source = write_manifest(tmp_path, [{"video_id": OTHER_VIDEO_ID, "ref_id": "RRT-009"}])
    backend = FakeGoogleBackend()
    run = run_sync(workspace, source, backend, monkeypatch)
    assert run.summary.exit_code == 0
    appends = backend.find("POST", ":append")
    values = (appends[0].json_body or {})["values"]
    assert values[1][3] == STATUS_BLOCKED
    assert values[1][2] == ""
    assert backend.find("POST", "/upload/drive/v3/files") == []


# --- Idempotency ----------------------------------------------------------------------------


def test_rerun_updates_existing_rows_and_reuses_drive_files(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stateful fake persists the first run's writes; the second run must
    UPDATE by Ref ID and REUSE the Drive file — zero duplicates, zero uploads."""
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    source = write_manifest(
        tmp_path,
        [
            {"video_id": VIDEO_ID, "ref_id": "RRT-001"},
            {"video_id": OTHER_VIDEO_ID, "ref_id": "RRT-002"},
        ],
    )
    backend = FakeGoogleBackend()
    first = run_sync(workspace, source, backend, monkeypatch)
    assert first.summary.rows_appended == 2
    assert first.summary.files_uploaded == 1
    requests_after_first = len(backend.requests)

    second = run_sync(workspace, source, backend, monkeypatch)
    assert second.summary.exit_code == 0
    assert second.summary.rows_updated == 2
    assert second.summary.rows_appended == 0
    assert second.summary.files_uploaded == 0
    assert second.summary.files_reused == 1

    new_requests = backend.requests[requests_after_first:]
    # No append on re-run; one batchUpdate carrying both row updates.
    assert [r for r in new_requests if ":append" in r.url] == []
    batch_updates = [r for r in new_requests if r.url.endswith(":batchUpdate")]
    assert len(batch_updates) == 1
    body = batch_updates[0].json_body or {}
    assert body["valueInputOption"] == "USER_ENTERED"
    ranges = [entry["range"] for entry in body["data"]]
    assert ranges == ["A2:E2", "A3:E3"]  # header row 1, data rows 2-3
    # No Drive upload on re-run (the existing file is reused by name).
    assert [r for r in new_requests if "/upload/drive/v3/files" in r.url] == []
    # The sheet still holds exactly header + 2 rows (no duplication).
    assert len(backend.sheet_values) == 3


def test_existing_sheet_rows_are_updated_in_place(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A pre-existing sheet (owner's RRT) gets in-place updates, not appends."""
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    source = write_manifest(tmp_path, [{"video_id": VIDEO_ID, "ref_id": "RRT-001"}])
    backend = FakeGoogleBackend()
    backend.sheet_values = [
        list(RRT_HEADERS),
        ["RRT-001", "old video cell", "old transcript cell", "Pending", "2026-01-01"],
        ["RRT-100", "unrelated row", "", "Pending", ""],
    ]
    run = run_sync(workspace, source, backend, monkeypatch)
    assert run.summary.rows_updated == 1
    assert run.summary.rows_appended == 0
    batch_updates = backend.find("POST", ":batchUpdate")
    assert len(batch_updates) == 1
    body = batch_updates[0].json_body or {}
    assert [entry["range"] for entry in body["data"]] == ["A2:E2"]
    updated = body["data"][0]["values"][0]
    assert updated[0] == "RRT-001"
    assert updated[3] == STATUS_READY
    assert backend.sheet_values[2][0] == "RRT-100"  # unrelated row untouched
    assert len(backend.sheet_values) == 3


def test_new_rows_append_alongside_updates(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Mixed run: existing Ref IDs update, new Ref IDs append."""
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    source = write_manifest(
        tmp_path,
        [
            {"video_id": VIDEO_ID, "ref_id": "RRT-001"},
            {"video_id": OTHER_VIDEO_ID, "ref_id": "RRT-002"},
        ],
    )
    backend = FakeGoogleBackend()
    backend.sheet_values = [list(RRT_HEADERS), ["RRT-001", "old", "", "Pending", ""]]
    run = run_sync(workspace, source, backend, monkeypatch)
    assert run.summary.rows_updated == 1
    assert run.summary.rows_appended == 1
    batch_updates = backend.find("POST", ":batchUpdate")
    assert [entry["range"] for entry in (batch_updates[0].json_body or {})["data"]] == ["A2:E2"]
    appends = backend.find("POST", ":append")
    assert len(appends) == 1
    values = (appends[0].json_body or {})["values"]
    assert len(values) == 1
    assert values[0][0] == "RRT-002"


def test_duplicate_ref_ids_first_row_wins_with_warning(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sheet is keyed on Ref ID; duplicate manifest Ref IDs are skipped."""
    source = write_manifest(
        tmp_path,
        [
            {"video_id": VIDEO_ID, "ref_id": "RRT-001"},
            {"video_id": OTHER_VIDEO_ID, "ref_id": "RRT-001"},
        ],
    )
    backend = FakeGoogleBackend()
    run = run_sync(workspace, source, backend, monkeypatch)
    assert run.summary.exit_code == 0
    appends = backend.find("POST", ":append")
    values = (appends[0].json_body or {})["values"]
    assert len(values) == 2  # header + ONE data row
    assert values[1][0] == "RRT-001"
    assert "duplicate" in run.err.lower()


# --- Drive specifics ------------------------------------------------------------------------


def test_existing_drive_file_is_reused_by_name(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = workspace / "notes"
    note_path = make_note(notes, VIDEO_ID)
    source = write_manifest(tmp_path, [{"video_id": VIDEO_ID, "ref_id": "RRT-001"}])
    backend = FakeGoogleBackend()
    backend.drive_files[note_path.name] = (
        "existing-file-id",
        "https://drive.google.com/file/d/existing-file-id/view",
    )
    run = run_sync(workspace, source, backend, monkeypatch)
    assert run.summary.files_uploaded == 0
    assert run.summary.files_reused == 1
    assert backend.find("POST", "/upload/drive/v3/files") == []
    appends = backend.find("POST", ":append")
    values = (appends[0].json_body or {})["values"]
    assert "https://drive.google.com/file/d/existing-file-id/view" in values[1][2]


def test_drive_fallback_link_when_webviewlink_absent(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No webViewLink in the upload response -> the /file/d/<id>/view fallback."""
    notes = workspace / "notes"
    make_note(notes, VIDEO_ID)
    source = write_manifest(tmp_path, [{"video_id": VIDEO_ID, "ref_id": "RRT-001"}])

    class NoLinkBackend(FakeGoogleBackend):
        def __call__(self, request: RecordedRequest) -> TransportResponse:
            response = super().__call__(request)
            if request.method == "POST" and "/upload/drive/v3/files" in request.url:
                payload = json.loads(response.text)
                del payload["webViewLink"]
                return TransportResponse(200, json.dumps(payload))
            return response

    backend = NoLinkBackend()
    run = run_sync(workspace, source, backend, monkeypatch)
    assert run.summary.exit_code == 0
    appends = backend.find("POST", ":append")
    values = (appends[0].json_body or {})["values"]
    assert "https://drive.google.com/file/d/file-1/view" in values[1][2]


# --- Error mapping ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "status,expected_fragment",
    [
        (403, "403"),
        (429, "429"),
        (500, "500"),
    ],
)
def test_google_http_errors_map_to_clean_domain_error(
    workspace: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status: int,
    expected_fragment: str,
) -> None:
    source = write_manifest(tmp_path, [{"video_id": OTHER_VIDEO_ID}])
    backend = FakeGoogleBackend()
    backend.forced_status = status
    with pytest.raises(YtMdError) as excinfo:
        run_sync(workspace, source, backend, monkeypatch)
    assert excinfo.value.code == "YT_SHEETS_SYNC_FAILED"
    assert excinfo.value.exit_code == 7
    assert expected_fragment in excinfo.value.message


def test_network_exception_maps_to_clean_domain_error(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = write_manifest(tmp_path, [{"video_id": OTHER_VIDEO_ID}])
    backend = FakeGoogleBackend()
    backend.forced_exception = ConnectionError("no route to host")
    with pytest.raises(YtMdError) as excinfo:
        run_sync(workspace, source, backend, monkeypatch)
    assert excinfo.value.code == "YT_SHEETS_SYNC_FAILED"
    assert excinfo.value.exit_code == 7
    assert "ConnectionError" in excinfo.value.message
    assert "no route to host" not in excinfo.value.message  # no raw leak


def test_malformed_api_response_maps_to_clean_domain_error(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = write_manifest(tmp_path, [{"video_id": OTHER_VIDEO_ID}])

    class GarbageBackend(FakeGoogleBackend):
        def __call__(self, request: RecordedRequest) -> TransportResponse:
            self.requests.append(request)
            return TransportResponse(200, "this is not json")

    with pytest.raises(YtMdError) as excinfo:
        run_sync(workspace, source, GarbageBackend(), monkeypatch)
    assert excinfo.value.code == "YT_SHEETS_SYNC_FAILED"
    assert excinfo.value.exit_code == 7


# --- CLI wiring --------------------------------------------------------------------------------


def test_cli_sheets_sync_missing_extra_exits_6_without_traceback(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    import yt_md.sheets as sheets_module

    monkeypatch.setattr(sheets_module, "probe_sheets_status", lambda: "not_installed")
    source = write_manifest(tmp_path, [{"video_id": VIDEO_ID}])
    code = cli.main(
        [
            "sheets",
            "sync",
            "--manifest",
            str(source),
            "--spreadsheet-id",
            SPREADSHEET_ID,
            "--drive-folder-id",
            FOLDER_ID,
            "--credentials",
            CREDENTIALS_PATH,
        ]
    )
    assert code == 6
    captured = capsys.readouterr()
    assert "YT_SHEETS_NOT_INSTALLED" in captured.err
    assert "Traceback" not in captured.err


def test_cli_sheets_sync_happy_path_through_main(
    workspace: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    """Full stack: argv + env precedence + fake transport, via cli.main()."""
    import yt_md.sheets as sheets_module

    monkeypatch.setattr(sheets_module, "probe_sheets_status", lambda: "installed")
    backend = FakeGoogleBackend()
    monkeypatch.setattr(sheets_module, "default_transport_factory", lambda path: backend)
    monkeypatch.setenv("YT_MD_WORKSPACE", str(workspace))
    monkeypatch.setenv(ENV_SPREADSHEET_ID, "env-sheet")
    monkeypatch.setenv(ENV_DRIVE_FOLDER_ID, FOLDER_ID)
    monkeypatch.setenv(ENV_CREDENTIALS, CREDENTIALS_PATH)
    source = write_manifest(tmp_path, [{"video_id": OTHER_VIDEO_ID, "ref_id": "RRT-002"}])
    code = cli.main(
        [
            "sheets",
            "sync",
            "--manifest",
            str(source),
            "--spreadsheet-id",
            "arg-sheet",  # arg beats the env var
        ]
    )
    assert code == 0
    captured = capsys.readouterr()
    assert "sheets sync summary" in captured.err
    get_requests = backend.find("GET", "/values/")
    assert "arg-sheet" in get_requests[0].url
    assert "env-sheet" not in get_requests[0].url


def test_cli_sheets_without_subcommand_exits_2(capsys: Any) -> None:
    assert cli.main(["sheets"]) == 2
