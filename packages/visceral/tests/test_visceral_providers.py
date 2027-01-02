"""Offline unit tests for visceral.providers, schema v3 migrations, and errors."""

from __future__ import annotations

import re
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from visceral import db
from visceral.errors import DEFAULT_REMEDIATIONS, ERROR_EXIT_CODES, VisceralError
from visceral.providers import (
    BUILTIN_PROVIDERS,
    PROVIDER_HARNESSES,
    PROVIDER_STAGES,
    ProviderSpec,
    RoutingPolicy,
    discover_installed_providers,
    format_quota_report,
    inspect_providers,
    list_eligible_providers,
    load_provider_states,
    load_routing_policy,
    record_provider_attempt,
    resolve_effective_priority,
    select_provider,
)

TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{6}\+00:00$")
T0 = datetime(2027, 1, 2, 0, 0, 0, tzinfo=UTC)


def _column_names(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _make_v1_db(db_path: Path) -> None:
    """Create a schema v1 SQLite database with pre-existing rows."""
    ts = "2026-06-01T00:00:00.000000+00:00"
    raw = sqlite3.connect(db_path)
    try:
        raw.execute(
            """CREATE TABLE tasks (
                run_id TEXT NOT NULL,
                task_id TEXT NOT NULL,
                title TEXT NOT NULL,
                wave INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL,
                assignee TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, task_id)
            )"""
        )
        raw.execute(
            """CREATE TABLE plan_critiques (
                critique_id TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                task_id TEXT,
                critic TEXT NOT NULL,
                verdict TEXT NOT NULL,
                detail_json TEXT NOT NULL DEFAULT '{}',
                created_at TEXT NOT NULL
            )"""
        )
        raw.execute(
            "INSERT INTO tasks (run_id, task_id, title, wave, status, created_at, updated_at)"
            " VALUES ('run-v1', 'task-1', 'Migrate v1', 0, 'pending', ?, ?)",
            (ts, ts),
        )
        raw.execute(
            "INSERT INTO plan_critiques"
            " (critique_id, run_id, task_id, critic, verdict, created_at)"
            " VALUES ('crit-1', 'run-v1', 'task-1', 'critic-a', 'warning', ?)",
            (ts,),
        )
        raw.execute("PRAGMA user_version = 1")
        raw.commit()
    finally:
        raw.close()


def _make_v2_db(db_path: Path) -> None:
    """Create a schema v2 SQLite database (all tables except provider_state)."""
    ts = "2026-09-01T00:00:00.000000+00:00"
    raw = sqlite3.connect(db_path)
    try:
        for stmt in db.SCHEMA_STATEMENTS:
            if "provider_state" in stmt:
                continue
            raw.execute(stmt)
        raw.execute(
            "INSERT INTO runs (run_id, repo_root, mode, status, created_at, updated_at)"
            " VALUES ('run-v2', '/repo', 'lite_swarm', 'ready', ?, ?)",
            (ts, ts),
        )
        raw.execute(
            "INSERT INTO tasks"
            " (run_id, task_id, title, wave, status, created_at, updated_at, meta_json)"
            " VALUES ('run-v2', 'task-2', 'Migrate v2', 1, 'completed', ?, ?, '{}')",
            (ts, ts),
        )
        raw.execute("PRAGMA user_version = 2")
        raw.commit()
    finally:
        raw.close()


# --- Schema v3 & migrations ---------------------------------------------------


def test_fresh_db_has_v3_provider_state_table(tmp_path: Path) -> None:
    """A fresh database initializes at user_version=3 with provider_state."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        assert db.SCHEMA_VERSION == 3
        version_row = conn.execute("PRAGMA user_version").fetchone()
        assert version_row is not None and version_row[0] == 3
        assert _column_names(conn, "provider_state") == {
            "provider_id",
            "vendor",
            "window_started_at",
            "window_requests",
            "cooldown_until",
            "consecutive_failures",
            "last_exit_code",
            "last_error",
            "meta_json",
            "updated_at",
        }
    finally:
        conn.close()


def test_v1_to_v2_to_v3_migration_preserves_rows_and_adds_provider_state(
    tmp_path: Path,
) -> None:
    """Opening a v1 database migrates v1 -> v2 -> v3 atomically, preserving rows."""
    db_path = tmp_path / "v1.db"
    _make_v1_db(db_path)
    conn = db.connect_at(db_path)
    try:
        version_row = conn.execute("PRAGMA user_version").fetchone()
        assert version_row is not None and version_row[0] == 3
        assert "meta_json" in _column_names(conn, "tasks")
        assert "resolved_at" in _column_names(conn, "plan_critiques")
        assert "provider_id" in _column_names(conn, "provider_state")

        task = conn.execute(
            "SELECT title, meta_json FROM tasks WHERE run_id = 'run-v1' AND task_id = 'task-1'"
        ).fetchone()
        assert task is not None
        assert task["title"] == "Migrate v1"
        assert task["meta_json"] == "{}"

        rec = record_provider_attempt(
            conn,
            provider_id="codex-default",
            vendor="openai",
            succeeded=True,
            rate_limited=False,
            exit_code=0,
            now=T0,
        )
        assert rec.window_requests == 1
        assert TS_RE.fullmatch(rec.updated_at) is not None
    finally:
        conn.close()


def test_v2_to_v3_migration_preserves_rows_and_adds_provider_state(
    tmp_path: Path,
) -> None:
    """Opening a v2 database migrates v2 -> v3 in place, preserving runs and tasks."""
    db_path = tmp_path / "v2.db"
    _make_v2_db(db_path)
    conn = db.connect_at(db_path)
    try:
        version_row = conn.execute("PRAGMA user_version").fetchone()
        assert version_row is not None and version_row[0] == 3
        assert "provider_id" in _column_names(conn, "provider_state")

        run_row = conn.execute("SELECT status FROM runs WHERE run_id = 'run-v2'").fetchone()
        assert run_row is not None and run_row["status"] == "ready"
        task_row = conn.execute(
            "SELECT status FROM tasks WHERE run_id = 'run-v2' AND task_id = 'task-2'"
        ).fetchone()
        assert task_row is not None and task_row["status"] == "completed"

        rec = record_provider_attempt(
            conn,
            provider_id="claude-architect",
            vendor="anthropic",
            succeeded=False,
            rate_limited=True,
            exit_code=1,
            error_summary="429 Too Many Requests",
            cooldown_seconds=900,
            now=T0,
        )
        assert rec.window_requests == 1
        assert rec.consecutive_failures == 1
        assert rec.cooldown_until == "2027-01-02T00:15:00.000000+00:00"
    finally:
        conn.close()


# --- Error taxonomy -----------------------------------------------------------


def test_provider_error_codes_and_constructors() -> None:
    """VISCERAL_CONFIG_INVALID (exit 2) and VISCERAL_PROVIDER_UNAVAILABLE (exit 3)."""
    assert ERROR_EXIT_CODES["VISCERAL_CONFIG_INVALID"] == 2
    assert ERROR_EXIT_CODES["VISCERAL_PROVIDER_UNAVAILABLE"] == 3

    cfg_err = VisceralError.config_invalid("bad toml")
    assert cfg_err.code == "VISCERAL_CONFIG_INVALID"
    assert cfg_err.exit_code == 2
    assert cfg_err.remediation == DEFAULT_REMEDIATIONS["VISCERAL_CONFIG_INVALID"]

    unavail_err = VisceralError.provider_unavailable("all providers cooling down")
    assert unavail_err.code == "VISCERAL_PROVIDER_UNAVAILABLE"
    assert unavail_err.exit_code == 3
    assert unavail_err.remediation == DEFAULT_REMEDIATIONS["VISCERAL_PROVIDER_UNAVAILABLE"]


# --- TOML parsing, schema validation, and built-in fallback -------------------


SAMPLE_MULTI_HARNESS_TOML = """
version = 1

[metadata]
policy_name = "generic-multi-stage"
notes = { async_cloud_limit = 60 }

[[providers]]
provider_id = "opencode-router"
vendor = "open-weight"
harness = "opencode"
binary = "opencode"
model = "opencode-go/kimi-k3.1-pro"
fallback_models = ["opencode-go/deepseek-v4.1-flash", "opencode-go/glm-5.4"]
stages = ["recon", "implement"]
priority = 10
window_5h_cap_requests = 40
cooldown_seconds_on_limit = 1200
timeout_seconds = 300
extra_args = ["--format", "json"]
zero_retention = true
preserve_env = ["XDG_CONFIG_HOME", "OPENCODE_CONFIG_DIR"]
description = "Open-weight zero-retention router."

[[providers]]
provider_id = "vercel-gateway"
vendor = "open-weight"
harness = "opencode"
binary = "opencode"
model = "vercel/moonshotai/kimi-k3.1-pro"
fallback_models = ["vercel/zai/glm-5.3"]
stages = ["recon", "implement"]
priority = 20
zero_retention = true
description = "Gateway overflow router."

[[providers]]
provider_id = "agy-recon"
vendor = "google"
harness = "antigravity"
binary = "agy"
stages = ["recon", "spec"]
priority = 15
description = "Large-context repository sweep provider."

[[providers]]
provider_id = "vibe-workhorse"
vendor = "mistral"
harness = "mistral-vibe"
binary = "vibe"
model = "mistral-large-4"
stages = ["recon", "implement"]
priority = 25

[[providers]]
provider_id = "claude-architect"
vendor = "anthropic"
harness = "claude-code"
binary = "claude"
stages = ["spec", "implement", "verify"]
priority = 5
window_5h_cap_requests = 25
cooldown_seconds_on_limit = 1800

[[providers]]
provider_id = "codex-default"
vendor = "openai"
harness = "codex"
binary = "codex"
stages = ["spec", "implement", "verify"]
priority = 8

[[providers]]
provider_id = "grok-audit"
vendor = "xai"
harness = "grok-build"
binary = "grok"
stages = ["implement", "verify"]
priority = 30
"""


def test_toml_parsing_coerces_preserve_env_and_preserves_metadata(tmp_path: Path) -> None:
    """Valid multi-provider TOML parses all fields and coerces preserve_env to tuple."""
    config_file = tmp_path / "providers.toml"
    config_file.write_text(SAMPLE_MULTI_HARNESS_TOML, encoding="utf-8")

    policy = load_routing_policy(tmp_path, config_path=config_file)
    assert policy.version == 1
    assert policy.source == "toml"
    assert policy.source_path == str(config_file.resolve())
    assert policy.metadata["policy_name"] == "generic-multi-stage"
    assert len(policy.providers) == 7

    first = policy.get_provider("opencode-router")
    assert first is not None
    assert first.preserve_env == ("XDG_CONFIG_HOME", "OPENCODE_CONFIG_DIR")
    assert isinstance(first.preserve_env, tuple)
    assert first.zero_retention is True
    assert first.window_5h_cap_requests == 40
    assert first.cooldown_seconds_on_limit == 1200
    assert first.timeout_seconds == 300
    assert first.extra_args == ["--format", "json"]
    assert policy.get_provider("no-such-provider") is None

    covered_harnesses = {p.harness for p in policy.providers}
    assert covered_harnesses == set(PROVIDER_HARNESSES)
    covered_stages = {s for p in policy.providers for s in p.stages}
    assert covered_stages == set(PROVIDER_STAGES)


def test_load_routing_policy_reads_default_visceral_providers_toml(tmp_path: Path) -> None:
    """When config_path is omitted, <root>/.visceral/providers.toml is loaded."""
    visceral_dir = tmp_path / ".visceral"
    visceral_dir.mkdir()
    toml_path = visceral_dir / "providers.toml"
    toml_path.write_text(
        """
version = 1

[[providers]]
provider_id = "codex-default"
vendor = "openai"
harness = "codex"
binary = "codex"
stages = ["implement", "verify"]
""",
        encoding="utf-8",
    )
    policy = RoutingPolicy.load(tmp_path)
    assert policy.source == "toml"
    assert policy.source_path == str(toml_path.resolve())
    assert [p.provider_id for p in policy.providers] == ["codex-default"]


def test_load_routing_policy_falls_back_to_builtin_discovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When no TOML exists, built-in fallback discovers installed binaries on PATH."""
    monkeypatch.setattr(
        shutil,
        "which",
        lambda binary: f"/opt/bin/{binary}" if binary in {"opencode", "codex"} else None,
    )
    policy = load_routing_policy(tmp_path)
    assert policy.source == "builtin"
    assert policy.source_path is None
    assert policy.providers == BUILTIN_PROVIDERS
    assert policy.metadata["discovered_installed"] == ["codex-default", "opencode-router"]

    installed = discover_installed_providers()
    assert [p.provider_id for p in installed] == ["codex-default", "opencode-router"]


@pytest.mark.parametrize(
    "bad_toml",
    [
        "version = [unclosed",
        "",
        (
            "version = 2\n[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['recon']\n"
        ),
        (
            "version = true\n[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['recon']\n"
        ),
        (
            "unknown_top = 1\n[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['recon']\n"
        ),
        (
            "[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='unknown-cli'\nbinary='x'\nstages=['recon']\n"
        ),
        (
            "[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['deploy']\n"
        ),
        (
            "[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=[]\n"
        ),
        (
            "[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['recon']\n"
            "preserve_env='NOT_A_LIST'\n"
        ),
        (
            "[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['recon']\nextra_key=123\n"
        ),
        (
            "[[providers]]\nprovider_id='dup'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['recon']\n"
            "[[providers]]\nprovider_id='dup'\nvendor='anthropic'\n"
            "harness='claude-code'\nbinary='claude'\nstages=['recon']\n"
        ),
    ],
)
def test_invalid_toml_or_schema_raises_config_invalid(bad_toml: str) -> None:
    """Malformed TOML or schema violations raise VISCERAL_CONFIG_INVALID (exit 2)."""
    with pytest.raises(VisceralError) as excinfo:
        RoutingPolicy.from_toml_text(bad_toml)
    assert excinfo.value.code == "VISCERAL_CONFIG_INVALID"
    assert excinfo.value.exit_code == 2


def test_bad_config_paths_raise_config_invalid(tmp_path: Path) -> None:
    """Missing file, empty path, or directory path raises VISCERAL_CONFIG_INVALID."""
    with pytest.raises(VisceralError) as missing_exc:
        load_routing_policy(tmp_path, config_path=tmp_path / "missing.toml")
    assert missing_exc.value.code == "VISCERAL_CONFIG_INVALID"

    with pytest.raises(VisceralError) as dir_exc:
        load_routing_policy(tmp_path, config_path=tmp_path)
    assert dir_exc.value.code == "VISCERAL_CONFIG_INVALID"

    with pytest.raises(VisceralError) as blank_exc:
        load_routing_policy(tmp_path, config_path="   ")
    assert blank_exc.value.code == "VISCERAL_CONFIG_INVALID"


# --- 5-hour rolling window expiry & reset -------------------------------------


def test_five_hour_rolling_window_cap_and_expiry_reset(tmp_path: Path) -> None:
    """5h window caps at window_5h_cap_requests and auto-resets once >= 5h old."""
    conn = db.connect_at(tmp_path / "state.db")
    policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="claude-architect",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["implement"],
                priority=10,
                window_5h_cap_requests=2,
            ),
            ProviderSpec(
                provider_id="codex-default",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["implement"],
                priority=20,
            ),
        )
    )
    try:
        # Request 1 at T0: claude-architect selected (0 < 2).
        chosen = select_provider(conn, policy, stage="implement", require_installed=False, now=T0)
        assert chosen.provider_id == "claude-architect"
        r1 = record_provider_attempt(
            conn,
            provider_id="claude-architect",
            vendor="anthropic",
            succeeded=True,
            rate_limited=False,
            exit_code=0,
            now=T0,
        )
        assert r1.window_requests == 1
        assert r1.window_started_at == "2027-01-02T00:00:00.000000+00:00"

        # Request 2 at T0 + 2h: still inside 5h window (1 < 2), window_started_at stays T0.
        t_2h = T0 + timedelta(hours=2)
        chosen = select_provider(conn, policy, stage="implement", require_installed=False, now=t_2h)
        assert chosen.provider_id == "claude-architect"
        r2 = record_provider_attempt(
            conn,
            provider_id="claude-architect",
            vendor="anthropic",
            succeeded=True,
            rate_limited=False,
            exit_code=0,
            now=t_2h,
        )
        assert r2.window_requests == 2
        assert r2.window_started_at == r1.window_started_at

        # At T0 + 4h59m59.999999s (< 5h): cap reached (2 >= 2) -> falls back to codex-default.
        t_before_5h = T0 + timedelta(hours=5) - timedelta(microseconds=1)
        fallback = select_provider(
            conn, policy, stage="implement", require_installed=False, now=t_before_5h
        )
        assert fallback.provider_id == "codex-default"

        # Read-only inspect at T0 + 5h reports effective window_requests=0 without mutating DB.
        t_at_5h = T0 + timedelta(hours=5)
        report = inspect_providers(
            conn, policy, stage="implement", require_installed=False, now=t_at_5h
        )
        claude_status = next(p for p in report.providers if p.provider_id == "claude-architect")
        assert claude_status.window_expired is True
        assert claude_status.window_requests == 0
        assert claude_status.window_remaining_requests == 2
        assert claude_status.eligible is True
        assert load_provider_states(conn)["claude-architect"].window_requests == 2

        # select_provider at T0 + 5h (>= 5h) auto-resets the counter and selects claude-architect.
        reselected = select_provider(
            conn, policy, stage="implement", require_installed=False, now=t_at_5h
        )
        assert reselected.provider_id == "claude-architect"
        reset_state = load_provider_states(conn)["claude-architect"]
        assert reset_state.window_requests == 0
        assert reset_state.window_started_at is None

        # Next attempt starts a brand-new 5h window anchored at t_at_5h.
        r3 = record_provider_attempt(
            conn,
            provider_id="claude-architect",
            vendor="anthropic",
            succeeded=True,
            rate_limited=False,
            exit_code=0,
            now=t_at_5h,
        )
        assert r3.window_requests == 1
        assert r3.window_started_at == "2027-01-02T05:00:00.000000+00:00"
    finally:
        conn.close()


def test_record_provider_attempt_directly_resets_expired_window(tmp_path: Path) -> None:
    """record_provider_attempt resets >=5h-old windows even without prior select_provider."""
    conn = db.connect_at(tmp_path / "state.db")
    try:
        record_provider_attempt(
            conn,
            provider_id="opencode-router",
            vendor="open-weight",
            succeeded=True,
            rate_limited=False,
            exit_code=0,
            now=T0,
        )
        record_provider_attempt(
            conn,
            provider_id="opencode-router",
            vendor="open-weight",
            succeeded=True,
            rate_limited=False,
            exit_code=0,
            now=T0 + timedelta(hours=1),
        )
        assert load_provider_states(conn)["opencode-router"].window_requests == 2

        later = T0 + timedelta(hours=5, minutes=1)
        after_expiry = record_provider_attempt(
            conn,
            provider_id="opencode-router",
            vendor="open-weight",
            succeeded=True,
            rate_limited=False,
            exit_code=0,
            now=later,
        )
        assert after_expiry.window_requests == 1
        assert after_expiry.window_started_at == "2027-01-02T05:01:00.000000+00:00"
    finally:
        conn.close()


# --- Rate-limit cooldown, failure ordering, cross-lab & missing binary --------


def test_rate_limit_cooldown_triggers_fallback_until_elapsed(tmp_path: Path) -> None:
    """A 429 rate-limited primary enters cooldown and sheds traffic until cooldown_until."""
    conn = db.connect_at(tmp_path / "state.db")
    policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="codex-default",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["implement"],
                priority=10,
                cooldown_seconds_on_limit=1800,
            ),
            ProviderSpec(
                provider_id="vibe-workhorse",
                vendor="mistral",
                harness="mistral-vibe",
                binary="vibe",
                stages=["implement"],
                priority=20,
            ),
        )
    )
    try:
        rec = record_provider_attempt(
            conn,
            provider_id="codex-default",
            vendor="openai",
            succeeded=False,
            rate_limited=True,
            exit_code=1,
            error_summary="HTTP 429 rate_limit_exceeded",
            cooldown_seconds=1800,
            now=T0,
        )
        assert rec.cooldown_until == "2027-01-02T00:30:00.000000+00:00"
        assert TS_RE.fullmatch(rec.cooldown_until) is not None
        assert rec.consecutive_failures == 1
        assert rec.last_exit_code == 1
        assert "429" in rec.last_error

        # 1 microsecond before cooldown expiry -> still in cooldown, fallback selected.
        just_before = T0 + timedelta(seconds=1800) - timedelta(microseconds=1)
        picked = select_provider(
            conn, policy, stage="implement", require_installed=False, now=just_before
        )
        assert picked.provider_id == "vibe-workhorse"

        report = inspect_providers(
            conn, policy, stage="implement", require_installed=False, now=just_before
        )
        assert report.active_cooldowns == {"codex-default": "2027-01-02T00:30:00.000000+00:00"}

        # Exact cooldown boundary (cooldown_until <= now_iso) -> primary eligible again.
        at_expiry = T0 + timedelta(seconds=1800)
        recovered = select_provider(
            conn, policy, stage="implement", require_installed=False, now=at_expiry
        )
        assert recovered.provider_id == "codex-default"

        # A clean success resets consecutive_failures to 0 and clears cooldown_until.
        ok = record_provider_attempt(
            conn,
            provider_id="codex-default",
            vendor="openai",
            succeeded=True,
            rate_limited=False,
            exit_code=0,
            now=at_expiry,
        )
        assert ok.consecutive_failures == 0
        assert ok.cooldown_until is None
        assert ok.last_error == ""
    finally:
        conn.close()


def test_deterministic_ordering_by_priority_failures_and_provider_id(
    tmp_path: Path,
) -> None:
    """Candidates sort by (priority, consecutive_failures, provider_id)."""
    conn = db.connect_at(tmp_path / "state.db")
    policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="vibe-workhorse",
                vendor="mistral",
                harness="mistral-vibe",
                binary="vibe",
                stages=["implement"],
                priority=50,
            ),
            ProviderSpec(
                provider_id="codex-default",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["implement"],
                priority=50,
            ),
            ProviderSpec(
                provider_id="grok-audit",
                vendor="xai",
                harness="grok-build",
                binary="grok",
                stages=["implement"],
                priority=100,
            ),
        )
    )
    try:
        # Equal failures (0): alphabetical tie-break on priority=50 -> codex-default first.
        ordered = list_eligible_providers(
            conn, policy, stage="implement", require_installed=False, now=T0
        )
        assert [p.provider_id for p in ordered] == [
            "codex-default",
            "vibe-workhorse",
            "grok-audit",
        ]

        # Record one non-rate-limited failure on codex-default -> vibe-workhorse moves ahead.
        record_provider_attempt(
            conn,
            provider_id="codex-default",
            vendor="openai",
            succeeded=False,
            rate_limited=False,
            exit_code=2,
            error_summary="non-zero exit",
            now=T0,
        )
        ordered_after = list_eligible_providers(
            conn, policy, stage="implement", require_installed=False, now=T0
        )
        assert [p.provider_id for p in ordered_after] == [
            "vibe-workhorse",
            "codex-default",
            "grok-audit",
        ]
    finally:
        conn.close()


def test_exclude_vendors_enforces_cross_lab_verification(tmp_path: Path) -> None:
    """exclude_vendors filters out the authoring vendor during verify stage selection."""
    conn = db.connect_at(tmp_path / "state.db")
    policy = RoutingPolicy(
        providers=(
            ProviderSpec(
                provider_id="claude-architect",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["implement", "verify"],
                priority=1,
            ),
            ProviderSpec(
                provider_id="codex-default",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["implement", "verify"],
                priority=10,
            ),
        )
    )
    try:
        verifier = select_provider(
            conn,
            policy,
            stage="verify",
            exclude_vendors=frozenset({"anthropic"}),
            require_installed=False,
            now=T0,
        )
        assert verifier.provider_id == "codex-default"
        assert verifier.vendor == "openai"

        with pytest.raises(VisceralError) as excinfo:
            select_provider(
                conn,
                policy,
                stage="verify",
                exclude_vendors=frozenset({"anthropic", "openai"}),
                require_installed=False,
                now=T0,
            )
        assert excinfo.value.code == "VISCERAL_PROVIDER_UNAVAILABLE"
        assert excinfo.value.exit_code == 3
        assert "vendor_excluded" in excinfo.value.message
    finally:
        conn.close()


def test_missing_binary_is_skipped_cleanly_on_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Uninstalled binaries are skipped when require_installed=True."""
    conn = db.connect_at(tmp_path / "state.db")
    policy = RoutingPolicy.from_toml_text(SAMPLE_MULTI_HARNESS_TOML)
    try:
        # Only opencode is installed on PATH -> claude/codex/agy/vibe/grok skipped cleanly.
        monkeypatch.setattr(
            shutil,
            "which",
            lambda binary: "/usr/local/bin/opencode" if binary == "opencode" else None,
        )
        chosen = select_provider(conn, policy, stage="implement", now=T0)
        assert chosen.provider_id == "opencode-router"
        assert chosen.binary == "opencode"

        # verify stage in SAMPLE_MULTI_HARNESS_TOML uses claude/codex/grok (none installed).
        with pytest.raises(VisceralError) as excinfo:
            select_provider(conn, policy, stage="verify", now=T0)
        assert excinfo.value.code == "VISCERAL_PROVIDER_UNAVAILABLE"
        assert excinfo.value.exit_code == 3
        assert "binary_not_installed" in excinfo.value.message

        # Snapshot with conn=None works cleanly without creating .visceral/state.db.
        report = inspect_providers(None, policy, now=T0)
        assert report.eligible_provider_ids == ["opencode-router", "vercel-gateway"]
        summary = format_quota_report(report)
        assert "opencode-router" in summary
        assert "skip(binary_not_installed)" in summary
    finally:
        conn.close()


# --- Per-stage priority overrides & precedence -------------------------------


STAGE_OVERRIDE_TOML = """
version = 1

[metadata]
policy_name = "generic-stage-overrides"

[metadata.stage_priority_overrides.recon]
agy-recon = 10
vibe-workhorse = 20
opencode-router = 30

[metadata.stage_priority_overrides.spec]
claude-architect = 10
codex-default = 15
agy-recon = 22
vibe-workhorse = 25
opencode-router = 30

[metadata.stage_priority_overrides.implement]
codex-default = 15
vibe-workhorse = 25
opencode-router = 30
grok-audit = 40
claude-architect = 50

[metadata.stage_priority_overrides.verify]
codex-default = 15
claude-architect = 18
vibe-workhorse = 25
opencode-router = 30
grok-audit = 40

[[providers]]
provider_id = "codex-default"
vendor = "openai"
harness = "codex"
binary = "codex"
stages = ["spec", "implement", "verify"]
priority = 15

[[providers]]
provider_id = "claude-architect"
vendor = "anthropic"
harness = "claude-code"
binary = "claude"
stages = ["spec", "implement", "verify"]
priority = 20

[[providers]]
provider_id = "agy-recon"
vendor = "google"
harness = "antigravity"
binary = "agy"
stages = ["recon", "spec"]
priority = 22

[[providers]]
provider_id = "vibe-workhorse"
vendor = "mistral"
harness = "mistral-vibe"
binary = "vibe"
stages = ["recon", "spec", "implement", "verify"]
priority = 25

[[providers]]
provider_id = "opencode-router"
vendor = "open-weight"
harness = "opencode"
binary = "opencode"
stages = ["recon", "spec", "implement", "verify"]
priority = 30

[[providers]]
provider_id = "grok-audit"
vendor = "xai"
harness = "grok-build"
binary = "grok"
stages = ["implement", "verify"]
priority = 40
"""


def test_metadata_stage_priority_overrides_flip_selection_across_all_stages(
    tmp_path: Path,
) -> None:
    """metadata.stage_priority_overrides flips ranking across recon, spec, implement, verify."""
    conn = db.connect_at(tmp_path / "state.db")
    policy = RoutingPolicy.from_toml_text(STAGE_OVERRIDE_TOML)
    all_installed = lambda binary: f"/opt/bin/{binary}"  # noqa: E731
    try:
        # When stage is None, effective_priority == base priority for every provider.
        unfiltered = inspect_providers(conn, policy, stage=None, which=all_installed, now=T0)
        for status in unfiltered.providers:
            assert status.effective_priority == status.priority
        assert [p.provider_id for p in unfiltered.providers] == [
            "codex-default",
            "claude-architect",
            "agy-recon",
            "vibe-workhorse",
            "opencode-router",
            "grok-audit",
        ]

        # Stage 1 recon: agy-recon promoted from base 22 -> 10.
        recon_report = inspect_providers(conn, policy, stage="recon", which=all_installed, now=T0)
        assert recon_report.eligible_provider_ids == [
            "agy-recon",
            "vibe-workhorse",
            "opencode-router",
        ]
        agy_recon_status = next(p for p in recon_report.providers if p.provider_id == "agy-recon")
        assert agy_recon_status.priority == 22
        assert agy_recon_status.effective_priority == 10
        assert (
            select_provider(conn, policy, stage="recon", which=all_installed, now=T0).provider_id
            == "agy-recon"
        )

        # Stage 2 spec: claude-architect promoted from base 20 -> 10 ahead of codex-default (15).
        spec_eligible = list_eligible_providers(
            conn, policy, stage="spec", which=all_installed, now=T0
        )
        assert [p.provider_id for p in spec_eligible] == [
            "claude-architect",
            "codex-default",
            "agy-recon",
            "vibe-workhorse",
            "opencode-router",
        ]
        assert (
            select_provider(conn, policy, stage="spec", which=all_installed, now=T0).provider_id
            == "claude-architect"
        )

        # Stage 3 implement: claude-architect demoted from base 20 -> 50 behind all implementers.
        impl_report = inspect_providers(
            conn, policy, stage="implement", which=all_installed, now=T0
        )
        assert impl_report.eligible_provider_ids == [
            "codex-default",
            "vibe-workhorse",
            "opencode-router",
            "grok-audit",
            "claude-architect",
        ]
        claude_impl_status = next(
            p for p in impl_report.providers if p.provider_id == "claude-architect"
        )
        assert claude_impl_status.priority == 20
        assert claude_impl_status.effective_priority == 50
        formatted = format_quota_report(impl_report)
        assert "prio=50(base=20)" in formatted

        # Stage 4 verify: codex-default (15) -> claude-architect (18) -> vibe-workhorse (25).
        verify_eligible = list_eligible_providers(
            conn, policy, stage="verify", which=all_installed, now=T0
        )
        assert [p.provider_id for p in verify_eligible] == [
            "codex-default",
            "claude-architect",
            "vibe-workhorse",
            "opencode-router",
            "grok-audit",
        ]
    finally:
        conn.close()


def test_stage_priorities_precedence_over_metadata_and_base_priority(
    tmp_path: Path,
) -> None:
    """Precedence: spec.stage_priorities > metadata.stage_priority_overrides > spec.priority."""
    conn = db.connect_at(tmp_path / "state.db")
    policy = RoutingPolicy(
        metadata={
            "stage_priority_overrides": {
                "spec": {
                    "provider-a": 12,
                    "provider-b": 8,
                    "provider-bool": True,
                    "provider-str": "5",
                },
                "implement": {
                    "provider-a": 5,
                },
            }
        },
        providers=(
            ProviderSpec(
                provider_id="provider-a",
                vendor="anthropic",
                harness="claude-code",
                binary="claude",
                stages=["spec", "implement", "verify"],
                priority=30,
                stage_priorities={"spec": 3},
            ),
            ProviderSpec(
                provider_id="provider-b",
                vendor="openai",
                harness="codex",
                binary="codex",
                stages=["spec", "implement", "verify"],
                priority=20,
            ),
            ProviderSpec(
                provider_id="provider-bool",
                vendor="mistral",
                harness="mistral-vibe",
                binary="vibe",
                stages=["spec", "implement", "verify"],
                priority=25,
            ),
            ProviderSpec(
                provider_id="provider-str",
                vendor="open-weight",
                harness="opencode",
                binary="opencode",
                stages=["spec", "implement", "verify"],
                priority=40,
            ),
        ),
    )
    try:
        spec_a = policy.get_provider("provider-a")
        spec_b = policy.get_provider("provider-b")
        spec_bool = policy.get_provider("provider-bool")
        spec_str = policy.get_provider("provider-str")
        assert spec_a and spec_b and spec_bool and spec_str

        # (a) spec.stage_priorities["spec"] == 3 beats metadata override 12 and base 30.
        assert resolve_effective_priority(spec_a, policy, "spec") == 3
        # (b) metadata override 5 beats base 30 when spec.stage_priorities lacks "implement".
        assert resolve_effective_priority(spec_a, policy, "implement") == 5
        # (c) falls back to base 30 on "verify" and when stage is None.
        assert resolve_effective_priority(spec_a, policy, "verify") == 30
        assert resolve_effective_priority(spec_a, policy, None) == 30

        # Non-int / bool entries in metadata.stage_priority_overrides are ignored safely.
        assert resolve_effective_priority(spec_b, policy, "spec") == 8
        assert resolve_effective_priority(spec_bool, policy, "spec") == 25
        assert resolve_effective_priority(spec_str, policy, "spec") == 40

        ordered_spec = list_eligible_providers(
            conn, policy, stage="spec", require_installed=False, now=T0
        )
        assert [p.provider_id for p in ordered_spec] == [
            "provider-a",
            "provider-b",
            "provider-bool",
            "provider-str",
        ]
    finally:
        conn.close()


@pytest.mark.parametrize(
    "bad_stage_priorities_toml",
    [
        (
            "version = 1\n[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['spec']\n"
            "stage_priorities = { deploy = 10 }\n"
        ),
        (
            "version = 1\n[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['spec']\n"
            "stage_priorities = { spec = true }\n"
        ),
        (
            "version = 1\n[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['spec']\n"
            "stage_priorities = { spec = '10' }\n"
        ),
        (
            "version = 1\n[[providers]]\nprovider_id='a'\nvendor='openai'\n"
            "harness='codex'\nbinary='codex'\nstages=['spec']\n"
            "stage_priorities = [10]\n"
        ),
    ],
)
def test_invalid_stage_priorities_schema_raises_config_invalid(
    bad_stage_priorities_toml: str,
) -> None:
    """Invalid stage_priorities keys or non-StrictInt values raise VISCERAL_CONFIG_INVALID."""
    with pytest.raises(VisceralError) as excinfo:
        RoutingPolicy.from_toml_text(bad_stage_priorities_toml)
    assert excinfo.value.code == "VISCERAL_CONFIG_INVALID"
    assert excinfo.value.exit_code == 2
