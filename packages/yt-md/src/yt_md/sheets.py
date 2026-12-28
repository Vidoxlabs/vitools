"""Google Sheets/Drive RRT sync: ``yt-md sheets sync`` (round-3 M5).

Syncs the Research Reference Table — the SAME join ``yt-md index`` computes
(via :func:`yt_md.index.collect_rrt_rows`, one implementation) — to Google
Sheets and uploads the ``Transcript Ready`` note ``.md`` files to Google
Drive, so the sheet's ``Transcript File Link`` column carries Drive links
like the owner's existing RRT sheet:

- **Extra-gated**: requires the optional ``[sheets]`` extra (``google-auth``
  for credentials + ``requests`` for the REST transport; no
  google-api-python-client/gspread). When either library is absent (probed
  with ``importlib.util.find_spec``, nothing heavy imported), the command
  fails fast with ``YT_SHEETS_NOT_INSTALLED`` (exit 6) BEFORE any network
  activity — the same pattern as round-2 M2's ``YT_ASR_NOT_INSTALLED``.
- **Auth**: service-account JSON (path via ``--credentials`` or
  ``YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON``) is the primary mode; the OAuth
  desktop flow is deferred (recorded in docs/decisions.md). Credentials are
  loaded lazily inside :func:`default_transport_factory`; tests never read
  real credential files (the transport is injected).
- **Transport seam**: every HTTP call goes through the injectable
  :class:`HttpTransport` Protocol. The real implementation wraps
  google-auth's ``AuthorizedSession`` (which uses ``requests``); tests inject
  a stateful fake. Sheets v4 REST: ``values.get`` / ``values.batchUpdate`` /
  ``values.append`` with ``valueInputOption=USER_ENTERED``. Drive v3:
  ``files.list`` (reuse-by-name) + multipart ``uploadType=multipart`` upload.
- **Hyperlinks preserved**: the YouTube Video Link and Transcript File Link
  cells are written as ``=HYPERLINK("<url>","<label>")`` formulas (quotes
  doubled, whitespace collapsed) under ``USER_ENTERED`` input, so the sheet
  keeps clickable links exactly like the owner's RRT.
- **Idempotent on re-run**: rows are keyed on Ref ID — existing sheet rows
  are UPDATED in place (one ``values.batchUpdate``), new rows APPENDED (one
  ``values.append``); Drive files are REUSED by name within the folder
  (``files.list`` query) instead of re-uploaded. Duplicate Ref IDs in the
  manifest: first row wins, later ones are warned to stderr and skipped.
  An empty sheet receives the RRT header row plus all rows in one append; a
  non-empty sheet is assumed to carry the header in row 1 (Ref IDs match in
  rows 2+). The sync never deletes sheet rows.
- **Pending rows** sync with an empty transcript link and their Status
  (``Pending`` / ``IP Blocked``); only ``Transcript Ready`` rows trigger
  Drive calls.
- **Configuration**: ``--spreadsheet-id`` / ``--drive-folder-id`` /
  ``--credentials`` each fall back to ``YT_MD_SHEETS_SPREADSHEET_ID`` /
  ``YT_MD_DRIVE_FOLDER_ID`` / ``YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON`` (CLI arg
  wins); a missing value is ``YT_SHEETS_CONFIG_INVALID`` (exit 2) before any
  network. Google HTTP errors (403/429/5xx), network failures, and malformed
  API responses map to ``YT_SHEETS_SYNC_FAILED`` (exit 7) — never a
  traceback; error messages name exception TYPES only, never raw texts
  (which could contain paths or tokens).
- **CLI-only** in M5: no MCP tool exposes the sync (recorded in
  docs/decisions.md). Module level is stdlib-only plus the light yt_md
  modules (correction 16); ``google.auth``/``requests`` are imported lazily
  inside :func:`default_transport_factory` only.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol
from urllib.parse import quote

from yt_md import index
from yt_md.errors import YtMdError
from yt_md.models import DEFAULT_OUTPUT_DIR

if TYPE_CHECKING:  # pragma: no cover - typing only
    from collections.abc import Callable, Mapping
    from typing import Any, TextIO

#: Env vars supplying the sync configuration when the CLI flags are absent.
ENV_SPREADSHEET_ID = "YT_MD_SHEETS_SPREADSHEET_ID"
ENV_DRIVE_FOLDER_ID = "YT_MD_DRIVE_FOLDER_ID"
ENV_CREDENTIALS = "YT_MD_GOOGLE_SERVICE_ACCOUNT_JSON"

SHEETS_API_BASE = "https://sheets.googleapis.com/v4/spreadsheets"
DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD_BASE = "https://www.googleapis.com/upload/drive/v3"

#: OAuth scopes: write the spreadsheet + see/create files in the configured
#: Drive folder. ``drive.file`` (per-file, app-created) is least privilege;
#: switch to ``auth/drive`` if reuse-by-name must see pre-existing files.
SHEETS_SCOPES: tuple[str, ...] = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.file",
)

#: The RRT occupies columns A-E of the first sheet (the owner's RRT layout).
SHEET_RANGE = "A:E"

DEFAULT_TIMEOUT_SECONDS = 30.0

#: Deterministic multipart boundary so tests can assert the exact body shape.
_MULTIPART_BOUNDARY = "yt_md_sheets_boundary"


# --- The transport seam -------------------------------------------------------------------


@dataclass(frozen=True)
class TransportResponse:
    """The subset of an HTTP response the sync reads (trivially fakeable)."""

    status_code: int
    text: str

    def json(self) -> Any:
        """Parse the body as JSON (raises ValueError on malformed input)."""
        return json.loads(self.text)


class HttpTransport(Protocol):
    """The injectable HTTP seam; the real implementation wraps AuthorizedSession."""

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Any = None,
        data: bytes | None = None,
        content_type: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> TransportResponse:
        """Perform one HTTP request; transport-level failures raise."""
        ...


class _AuthorizedSessionTransport:
    """HttpTransport over google-auth's AuthorizedSession (which uses requests)."""

    def __init__(self, session: Any) -> None:
        self._session = session

    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        json_body: Any = None,
        data: bytes | None = None,
        content_type: str | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
    ) -> TransportResponse:
        kwargs: dict[str, Any] = {"params": params, "timeout": timeout}
        if json_body is not None:
            kwargs["json"] = json_body
        if data is not None:
            kwargs["data"] = data
        if content_type is not None:
            kwargs["headers"] = {"Content-Type": content_type}
        response = self._session.request(method, url, **kwargs)
        return TransportResponse(status_code=int(response.status_code), text=str(response.text))


def default_transport_factory(credentials_path: str) -> HttpTransport:
    """Build the real transport from a service-account JSON file.

    Lazy imports (correction 16): ``google.auth`` and ``requests`` load only
    here, after the missing-extra probe passed. Tests never call this (they
    inject a fake transport); no real credential file is ever read in tests.
    """
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account

    credentials = service_account.Credentials.from_service_account_file(
        credentials_path, scopes=list(SHEETS_SCOPES)
    )
    return _AuthorizedSessionTransport(AuthorizedSession(credentials))


def probe_sheets_status() -> Literal["installed", "not_installed"]:
    """Probe the [sheets] extra without importing it (round-3 M5).

    Both ``google.auth`` (credentials) and ``requests`` (transport) must be
    importable; either absent means the extra is not installed. Uses
    ``importlib.util.find_spec`` so nothing heavy is imported — the same
    pattern as round-2 M2's speech probe.
    """
    for module in ("google.auth", "requests"):
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            return "not_installed"
    return "installed"


# --- Options and summary --------------------------------------------------------------------


@dataclass(frozen=True)
class SheetsSyncOptions:
    """Options for one ``yt-md sheets sync`` run."""

    output_dir: str = DEFAULT_OUTPUT_DIR
    spreadsheet_id: str | None = None
    drive_folder_id: str | None = None
    credentials_path: str | None = None
    allow_external_output: bool = False


@dataclass(frozen=True)
class SheetsSyncSummary:
    """Final counts plus the process exit code."""

    rows_total: int
    rows_updated: int
    rows_appended: int
    files_uploaded: int
    files_reused: int
    exit_code: int = 0


# --- Formula and multipart helpers ------------------------------------------------------------


def _formula_string(text: str) -> str:
    """A Google Sheets formula string literal: quotes doubled, whitespace collapsed."""
    collapsed = " ".join(text.split())
    return '"' + collapsed.replace('"', '""') + '"'


def hyperlink_formula(url: str, label: str) -> str:
    """A ``=HYPERLINK("url","label")`` formula (USER_ENTERED keeps it clickable)."""
    return f"=HYPERLINK({_formula_string(url)},{_formula_string(label)})"


def _multipart_body(metadata: Mapping[str, Any], media: bytes, media_content_type: str) -> bytes:
    """A Drive v3 ``multipart/related`` upload body (deterministic boundary)."""
    return b"".join(
        [
            f"--{_MULTIPART_BOUNDARY}\r\n".encode(),
            b"Content-Type: application/json; charset=UTF-8\r\n\r\n",
            json.dumps(metadata).encode("utf-8"),
            b"\r\n",
            f"--{_MULTIPART_BOUNDARY}\r\n".encode(),
            f"Content-Type: {media_content_type}\r\n\r\n".encode(),
            media,
            b"\r\n",
            f"--{_MULTIPART_BOUNDARY}--\r\n".encode(),
        ]
    )


def _drive_query_string(text: str) -> str:
    """Escape a value for a Drive v3 ``q`` query string literal."""
    return text.replace("\\", "\\\\").replace("'", "\\'")


def _drive_fallback_link(file_id: str) -> str:
    """The deterministic view URL when the API response carries no webViewLink."""
    return f"https://drive.google.com/file/d/{file_id}/view"


# --- Request plumbing with clean error mapping -------------------------------------------------


def _request(
    transport: HttpTransport,
    method: str,
    url: str,
    *,
    context: str,
    params: Mapping[str, str] | None = None,
    json_body: Any = None,
    data: bytes | None = None,
    content_type: str | None = None,
) -> TransportResponse:
    """One HTTP call; any failure becomes a clean domain error (never a traceback)."""
    try:
        response = transport.request(
            method, url, params=params, json_body=json_body, data=data, content_type=content_type
        )
    except YtMdError:
        raise
    except Exception as exc:
        # Name the exception TYPE only: raw texts can contain paths or tokens.
        raise YtMdError.sheets_sync_failed(
            f"{context}: network error ({type(exc).__name__})"
        ) from exc
    if 200 <= response.status_code < 300:
        return response
    if response.status_code == 403:
        raise YtMdError.sheets_sync_failed(
            f"{context}: HTTP 403 forbidden — share the spreadsheet and the Drive folder "
            "with the service-account email, then re-run"
        )
    if response.status_code == 429:
        raise YtMdError.sheets_sync_failed(
            f"{context}: HTTP 429 rate limited — wait a bit, then re-run the same command"
        )
    raise YtMdError.sheets_sync_failed(f"{context}: HTTP {response.status_code}")


def _response_json(response: TransportResponse, context: str) -> Any:
    """Parse a response body; malformed JSON is a clean domain error."""
    try:
        return response.json()
    except (ValueError, TypeError) as exc:
        raise YtMdError.sheets_sync_failed(
            f"{context}: malformed API response ({type(exc).__name__})"
        ) from exc


# --- Sheets v4 REST ----------------------------------------------------------------------------


def _sheets_get_values(transport: HttpTransport, spreadsheet_id: str) -> list[list[str]]:
    """Read columns A-E of the first sheet; an empty sheet returns []."""
    context = "read the spreadsheet values"
    url = f"{SHEETS_API_BASE}/{spreadsheet_id}/values/{quote(SHEET_RANGE, safe='')}"
    payload = _response_json(_request(transport, "GET", url, context=context), context)
    raw_values = payload.get("values") if isinstance(payload, dict) else None
    if not isinstance(raw_values, list):
        return []
    rows: list[list[str]] = []
    for raw_row in raw_values:
        if isinstance(raw_row, list):
            rows.append([str(cell) for cell in raw_row])
        else:
            rows.append([])
    return rows


def _sheets_batch_update(
    transport: HttpTransport, spreadsheet_id: str, updates: list[tuple[str, list[str]]]
) -> None:
    """Update existing rows in place (ONE values.batchUpdate call)."""
    if not updates:
        return
    url = f"{SHEETS_API_BASE}/{spreadsheet_id}/values:batchUpdate"
    payload = {
        "valueInputOption": "USER_ENTERED",
        "data": [{"range": cell_range, "values": [values]} for cell_range, values in updates],
    }
    _request(transport, "POST", url, context="update the spreadsheet rows", json_body=payload)


def _sheets_append(transport: HttpTransport, spreadsheet_id: str, rows: list[list[str]]) -> None:
    """Append new rows after the last data row (ONE values.append call)."""
    if not rows:
        return
    url = f"{SHEETS_API_BASE}/{spreadsheet_id}/values/{quote(SHEET_RANGE, safe='')}:append"
    _request(
        transport,
        "POST",
        url,
        context="append the spreadsheet rows",
        params={"valueInputOption": "USER_ENTERED", "insertDataOption": "INSERT_ROWS"},
        json_body={"values": rows},
    )


# --- Drive v3 REST ------------------------------------------------------------------------------


def _drive_find_file(transport: HttpTransport, folder_id: str, name: str) -> tuple[str, str] | None:
    """Find an existing non-trashed file by name in the folder (idempotent re-runs).

    Returns ``(file_id, web_view_link)`` or None when no match exists.
    """
    context = f"list the Drive folder for {name}"
    query = (
        f"name = '{_drive_query_string(name)}' and "
        f"'{_drive_query_string(folder_id)}' in parents and trashed = false"
    )
    response = _request(
        transport,
        "GET",
        f"{DRIVE_API_BASE}/files",
        context=context,
        params={"q": query, "fields": "files(id,name,webViewLink)", "pageSize": "10"},
    )
    payload = _response_json(response, context)
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, list):
        return None
    for entry in files:
        if not isinstance(entry, dict):
            continue
        file_id = entry.get("id")
        if not isinstance(file_id, str) or not file_id:
            continue
        link = entry.get("webViewLink")
        web_view_link = link if isinstance(link, str) and link else _drive_fallback_link(file_id)
        return file_id, web_view_link
    return None


def _drive_upload(transport: HttpTransport, folder_id: str, note_path: Path) -> tuple[str, str]:
    """Multipart-upload one note ``.md`` to the folder; returns ``(file_id, link)``."""
    context = f"upload {note_path.name} to Drive"
    try:
        media = note_path.read_bytes()
    except OSError as exc:
        raise YtMdError.sheets_sync_failed(
            f"{context}: cannot read the note file ({type(exc).__name__})"
        ) from exc
    metadata = {"name": note_path.name, "parents": [folder_id]}
    body = _multipart_body(metadata, media, "text/markdown")
    response = _request(
        transport,
        "POST",
        f"{DRIVE_UPLOAD_BASE}/files",
        context=context,
        params={"uploadType": "multipart", "fields": "id,name,webViewLink"},
        data=body,
        content_type=f"multipart/related; boundary={_MULTIPART_BOUNDARY}",
    )
    payload = _response_json(response, context)
    file_id = payload.get("id") if isinstance(payload, dict) else None
    if not isinstance(file_id, str) or not file_id:
        raise YtMdError.sheets_sync_failed(f"{context}: the API response named no file id")
    link = payload.get("webViewLink")
    web_view_link = link if isinstance(link, str) and link else _drive_fallback_link(file_id)
    return file_id, web_view_link


# --- The sync runner -----------------------------------------------------------------------------


def _resolve_config(
    arg_value: str | None,
    env: Mapping[str, str],
    env_name: str,
    flag_name: str,
    description: str,
) -> str:
    """CLI arg beats the env var; neither set is a clean exit-2 config error."""
    value = (arg_value or "").strip() or env.get(env_name, "").strip()
    if not value:
        raise YtMdError.sheets_config_invalid(
            f"missing {description}: pass {flag_name} or set {env_name}"
        )
    return value


def _row_values(row: index.IndexRow, transcript_link: str, transcript_label: str) -> list[str]:
    """The five RRT cells for one row (HYPERLINK formulas preserve the links)."""
    video_cell = hyperlink_formula(row.url, row.title)
    transcript_cell = (
        hyperlink_formula(transcript_link, transcript_label) if transcript_link else ""
    )
    return [row.ref_id, video_cell, transcript_cell, row.status, row.date_added]


def run_sheets_sync(
    manifest: str,
    options: SheetsSyncOptions,
    *,
    env: Mapping[str, str] | None = None,
    cwd: Path | None = None,
    transport_factory: Callable[[str], HttpTransport] | None = None,
    err: TextIO | None = None,
) -> SheetsSyncSummary:
    """Sync the RRT to Google Sheets + Drive (round-3 M5).

    Order: (1) the missing-extra probe fails fast with
    ``YT_SHEETS_NOT_INSTALLED`` (exit 6) BEFORE any network activity;
    (2) config resolution (arg beats env) — ``YT_SHEETS_CONFIG_INVALID``
    (exit 2); (3) the shared M4 RRT join (offline; manifest/state errors exit
    2); (4) the transport build (credential failures exit 2); (5) Drive
    uploads for ``Transcript Ready`` notes only (reused by name on re-run);
    (6) the sheet write (update by Ref ID, append new rows). Google HTTP,
    network, and response-parsing failures map to ``YT_SHEETS_SYNC_FAILED``
    (exit 7) — never a traceback.
    """
    err_stream = err if err is not None else sys.stderr
    resolved_env = dict(env) if env is not None else dict(os.environ)
    resolved_cwd = cwd if cwd is not None else Path.cwd()

    # (1) Fail fast when the [sheets] extra is absent — before ANY network.
    if probe_sheets_status() != "installed":
        raise YtMdError.sheets_not_installed(
            "the [sheets] extra is not installed (google-auth/requests not importable)"
        )

    # (2) Configuration: CLI arg wins over the env var; neither set is exit 2.
    spreadsheet_id = _resolve_config(
        options.spreadsheet_id,
        resolved_env,
        ENV_SPREADSHEET_ID,
        "--spreadsheet-id",
        "spreadsheet ID",
    )
    drive_folder_id = _resolve_config(
        options.drive_folder_id,
        resolved_env,
        ENV_DRIVE_FOLDER_ID,
        "--drive-folder-id",
        "Drive folder ID",
    )
    credentials_path = _resolve_config(
        options.credentials_path,
        resolved_env,
        ENV_CREDENTIALS,
        "--credentials",
        "credentials path",
    )

    # (3) The shared M4 RRT join (fully offline; same rows as yt-md index).
    join = index.collect_rrt_rows(
        manifest,
        options.output_dir,
        allow_external_output=options.allow_external_output,
        env=resolved_env,
        cwd=resolved_cwd,
        err=err_stream,
    )

    # (4) The transport (service-account credentials; failures are config errors).
    factory = transport_factory if transport_factory is not None else default_transport_factory
    try:
        transport = factory(credentials_path)
    except YtMdError:
        raise
    except Exception as exc:
        # Name the exception TYPE only: raw texts can contain paths or tokens.
        raise YtMdError.sheets_config_invalid(
            f"cannot load the service-account credentials ({type(exc).__name__}); "
            f"check {ENV_CREDENTIALS} or --credentials"
        ) from exc

    # (5) Drive: upload each Transcript Ready note (reused by name on re-run).
    note_links: dict[str, tuple[str, str]] = {}  # note file name -> (file_id, link)
    row_links: list[tuple[str, str]] = []  # per row: (transcript link, label)
    files_uploaded = 0
    files_reused = 0
    for entry, row in zip(join.entries, join.rows, strict=True):
        link = ""
        label = ""
        if row.status == index.STATUS_READY:
            note_path = join.note_paths.get(entry.video_id)
            if note_path is None:  # pragma: no cover - ready implies a joinable note
                raise YtMdError.sheets_sync_failed(
                    f"row {row.ref_id} is Transcript Ready but its note file is missing"
                )
            cached = note_links.get(note_path.name)
            if cached is None:
                found = _drive_find_file(transport, drive_folder_id, note_path.name)
                if found is not None:
                    cached = found
                    files_reused += 1
                else:
                    cached = _drive_upload(transport, drive_folder_id, note_path)
                    files_uploaded += 1
                note_links[note_path.name] = cached
            link, label = cached[1], note_path.name
        row_links.append((link, label))

    # (6) Sheets: update existing rows by Ref ID, append new rows (idempotent).
    existing = _sheets_get_values(transport, spreadsheet_id)
    ref_row_numbers: dict[str, int] = {}
    if existing:
        # A non-empty sheet is assumed to carry the RRT header in row 1.
        for row_number, existing_row in enumerate(existing[1:], start=2):
            if existing_row:
                ref_id = existing_row[0].strip()
                if ref_id:
                    ref_row_numbers[ref_id] = row_number
    updates: list[tuple[str, list[str]]] = []
    appends: list[list[str]] = []
    if not existing:
        appends.append(list(index.RRT_HEADERS))
    seen_ref_ids: set[str] = set()
    rows_updated = 0
    rows_appended = 0
    for row, (link, label) in zip(join.rows, row_links, strict=True):
        if row.ref_id in seen_ref_ids:
            print(
                f"sheets sync: warning: duplicate Ref ID {row.ref_id} in the manifest; "
                "keeping the first row only",
                file=err_stream,
            )
            continue
        seen_ref_ids.add(row.ref_id)
        values = _row_values(row, link, label)
        if row.ref_id in ref_row_numbers:
            row_number = ref_row_numbers[row.ref_id]
            updates.append((f"A{row_number}:E{row_number}", values))
            rows_updated += 1
        else:
            appends.append(values)
            rows_appended += 1
    _sheets_batch_update(transport, spreadsheet_id, updates)
    _sheets_append(transport, spreadsheet_id, appends)

    rows_total = len(join.rows)
    print(
        f"sheets sync summary: rows={rows_total} updated={rows_updated} "
        f"appended={rows_appended} uploaded={files_uploaded} reused={files_reused}",
        file=err_stream,
    )
    return SheetsSyncSummary(
        rows_total=rows_total,
        rows_updated=rows_updated,
        rows_appended=rows_appended,
        files_uploaded=files_uploaded,
        files_reused=files_reused,
        exit_code=0,
    )
