"""Provider routing policy, rolling 5-hour quota ledger, and stage selector.

Zero-daemon multi-harness routing over stdlib ``tomllib`` + ``sqlite3``
(``provider_state`` in schema v3) + ``pydantic``:

- :class:`ProviderSpec` — immutable configuration for one CLI provider
  (``provider_id``, ``vendor``, ``harness``, ``binary``, ``model``,
  ``fallback_models``, ``stages``, ``priority``, ``stage_priorities``,
  ``window_5h_cap_requests``, ``cooldown_seconds_on_limit``,
  ``timeout_seconds``, ``extra_args``, ``zero_retention``,
  ``preserve_env``, ``description``).
- :class:`RoutingPolicy` — loaded from ``<root>/.visceral/providers.toml``
  or an explicit ``--providers-config`` path (top-level ``version = 1``,
  optional ``[metadata]`` table including ``stage_priority_overrides``, and
  ``[[providers]]`` entries), falling
  back to safe built-in binary discovery on ``PATH`` when no TOML file
  exists. Malformed paths, invalid TOML, or schema violations raise
  :meth:`VisceralError.config_invalid` (``VISCERAL_CONFIG_INVALID``,
  exit 2).
- :func:`select_provider` / :func:`list_eligible_providers` /
  :func:`inspect_providers` — filter by stage support, excluded vendors
  (for cross-lab verification), binary presence via :func:`shutil.which`,
  active rate-limit cooldown, and rolling 5-hour request cap (auto-resetting
  windows ``>= 5 hours`` old), ordering deterministically by
  ``(effective_priority, consecutive_failures, provider_id)``.
- :func:`record_provider_attempt` — atomic ``BEGIN IMMEDIATE`` ledger
  update via :func:`visceral.db.write_transaction`.

Lazy-import contract: ``visceral.cli`` must NEVER import this module at
top level (it imports ``pydantic`` and ``visceral.db``); import it inside
command handlers so ``visceral --help`` and ``--version`` remain
stdlib-only.
"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tomllib
from collections.abc import Callable, Collection, Mapping, Sequence
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    ValidationError,
    field_validator,
    model_validator,
)

from visceral import db
from visceral.errors import VisceralError

#: Supported headless CLI harness types for provider dispatch.
ProviderHarness = Literal[
    "claude-code",
    "codex",
    "mistral-vibe",
    "antigravity",
    "grok-build",
    "opencode",
]

#: Canonical tuple of supported provider harnesses.
PROVIDER_HARNESSES: tuple[ProviderHarness, ...] = (
    "claude-code",
    "codex",
    "mistral-vibe",
    "antigravity",
    "grok-build",
    "opencode",
)

#: Supported waterfall stages for stage-aware provider selection.
ProviderStage = Literal["recon", "spec", "implement", "verify"]

#: Canonical tuple of supported waterfall stages.
PROVIDER_STAGES: tuple[ProviderStage, ...] = ("recon", "spec", "implement", "verify")

#: Supported ``providers.toml`` schema version.
POLICY_SCHEMA_VERSION = 1

#: Default config filename inside ``<root>/.visceral/``.
PROVIDERS_CONFIG_FILENAME = "providers.toml"

#: Rolling quota window duration (5 hours).
WINDOW_5H_SECONDS = 5 * 3600
WINDOW_5H_DURATION = timedelta(seconds=WINDOW_5H_SECONDS)

#: Default rate-limit cooldown duration (30 minutes).
DEFAULT_COOLDOWN_SECONDS = 1800

#: Default per-invocation CLI subprocess timeout (10 minutes).
DEFAULT_TIMEOUT_SECONDS = 600

type BinaryResolver = Callable[[str], str | None]


def _validate_non_empty_str(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value.strip()


def _validate_str_sequence(
    value: object, field_name: str, *, allow_empty_items: bool = False
) -> list[str]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise ValueError(f"{field_name} must be a list or tuple of strings")
    items: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise ValueError(f"{field_name} entries must be strings")
        if not allow_empty_items and not item.strip():
            raise ValueError(f"{field_name} entries must not be empty")
        items.append(item)
    return items


class ProviderSpec(BaseModel):
    """Immutable specification of one CLI provider in a :class:`RoutingPolicy`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    provider_id: str
    vendor: str
    harness: ProviderHarness
    binary: str
    model: str | None = None
    fallback_models: list[str] = Field(default_factory=list)
    stages: list[ProviderStage]
    priority: StrictInt = 100
    stage_priorities: dict[ProviderStage, StrictInt] = Field(default_factory=dict)
    window_5h_cap_requests: StrictInt | None = Field(default=None, ge=0)
    cooldown_seconds_on_limit: StrictInt = Field(default=DEFAULT_COOLDOWN_SECONDS, ge=0)
    timeout_seconds: StrictInt = Field(default=DEFAULT_TIMEOUT_SECONDS, ge=1)
    extra_args: list[str] = Field(default_factory=list)
    zero_retention: StrictBool = False
    preserve_env: tuple[str, ...] = ()
    description: str = ""

    @field_validator("provider_id")
    @classmethod
    def _check_provider_id(cls, value: str) -> str:
        return _validate_non_empty_str(value, "provider_id")

    @field_validator("vendor")
    @classmethod
    def _check_vendor(cls, value: str) -> str:
        return _validate_non_empty_str(value, "vendor")

    @field_validator("binary")
    @classmethod
    def _check_binary(cls, value: str) -> str:
        return _validate_non_empty_str(value, "binary")

    @field_validator("model", mode="before")
    @classmethod
    def _normalize_model(cls, value: object) -> object:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("model must be a string or omitted")
        stripped = value.strip()
        return stripped if stripped else None

    @field_validator("fallback_models", mode="before")
    @classmethod
    def _check_fallback_models(cls, value: object) -> list[str]:
        if value is None:
            return []
        return _validate_str_sequence(value, "fallback_models")

    @field_validator("stages", mode="before")
    @classmethod
    def _check_stages(cls, value: object) -> list[str]:
        items = _validate_str_sequence(value, "stages")
        if not items:
            raise ValueError("stages must contain at least one stage")
        deduped: list[str] = []
        for item in items:
            if item not in deduped:
                deduped.append(item)
        return deduped

    @field_validator("stage_priorities", mode="before")
    @classmethod
    def _check_stage_priorities(cls, value: object) -> dict[object, object]:
        if value is None:
            return {}
        if not isinstance(value, Mapping):
            raise ValueError("stage_priorities must be a mapping of stage to integer priority")
        return dict(value)

    @field_validator("extra_args", mode="before")
    @classmethod
    def _check_extra_args(cls, value: object) -> list[str]:
        if value is None:
            return []
        return _validate_str_sequence(value, "extra_args", allow_empty_items=True)

    @field_validator("preserve_env", mode="before")
    @classmethod
    def _coerce_preserve_env(cls, value: object) -> tuple[str, ...]:
        if value is None:
            return ()
        return tuple(_validate_str_sequence(value, "preserve_env"))


#: Generic built-in provider catalog used when no ``providers.toml`` exists.
BUILTIN_PROVIDERS: tuple[ProviderSpec, ...] = (
    ProviderSpec(
        provider_id="codex-default",
        vendor="openai",
        harness="codex",
        binary="codex",
        stages=["recon", "spec", "implement", "verify"],
        priority=100,
        description="Default OpenAI Codex CLI provider.",
    ),
    ProviderSpec(
        provider_id="claude-architect",
        vendor="anthropic",
        harness="claude-code",
        binary="claude",
        stages=["recon", "spec", "implement", "verify"],
        priority=110,
        description="Default Anthropic Claude Code CLI provider.",
    ),
    ProviderSpec(
        provider_id="vibe-workhorse",
        vendor="mistral",
        harness="mistral-vibe",
        binary="vibe",
        stages=["recon", "spec", "implement", "verify"],
        priority=120,
        description="Default Mistral Vibe CLI provider.",
    ),
    ProviderSpec(
        provider_id="agy-recon",
        vendor="google",
        harness="antigravity",
        binary="agy",
        stages=["recon", "spec", "implement", "verify"],
        priority=130,
        description="Default Google Antigravity CLI provider.",
    ),
    ProviderSpec(
        provider_id="opencode-router",
        vendor="open-weight",
        harness="opencode",
        binary="opencode",
        stages=["recon", "spec", "implement", "verify"],
        priority=140,
        description="Default OpenCode CLI provider.",
    ),
    ProviderSpec(
        provider_id="grok-audit",
        vendor="xai",
        harness="grok-build",
        binary="grok",
        stages=["recon", "spec", "implement", "verify"],
        priority=150,
        description="Default xAI Grok CLI provider.",
    ),
)


class _TomlPolicyDocument(BaseModel):
    """Strict validation model for ``providers.toml`` payloads."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: StrictInt = POLICY_SCHEMA_VERSION
    metadata: dict[str, Any] = Field(default_factory=dict)
    providers: list[ProviderSpec] = Field(min_length=1)

    @field_validator("version")
    @classmethod
    def _check_version(cls, value: int) -> int:
        if value != POLICY_SCHEMA_VERSION:
            raise ValueError(
                f"unsupported providers.toml version {value!r}; expected {POLICY_SCHEMA_VERSION}"
            )
        return value


def _format_validation_error(exc: ValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(piece) for piece in err["loc"])
        prefix = f"{loc}: " if loc else ""
        parts.append(f"{prefix}{err['msg']}")
    return "; ".join(parts)


class RoutingPolicy(BaseModel):
    """Validated stage-routing policy loaded from TOML or built-in discovery."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: StrictInt = POLICY_SCHEMA_VERSION
    providers: tuple[ProviderSpec, ...] = ()
    metadata: dict[str, Any] = Field(default_factory=dict)
    source: Literal["toml", "builtin"] = "builtin"
    source_path: str | None = None

    @field_validator("version")
    @classmethod
    def _check_policy_version(cls, value: int) -> int:
        if value != POLICY_SCHEMA_VERSION:
            raise ValueError(
                f"unsupported routing policy version {value!r}; expected {POLICY_SCHEMA_VERSION}"
            )
        return value

    @model_validator(mode="after")
    def _check_unique_provider_ids(self) -> RoutingPolicy:
        seen: set[str] = set()
        duplicates: list[str] = []
        for spec in self.providers:
            if spec.provider_id in seen and spec.provider_id not in duplicates:
                duplicates.append(spec.provider_id)
            seen.add(spec.provider_id)
        if duplicates:
            joined = ", ".join(duplicates)
            raise ValueError(f"duplicate provider_id(s) in routing policy: {joined}")
        return self

    def get_provider(self, provider_id: str) -> ProviderSpec | None:
        """Look up one :class:`ProviderSpec` by ``provider_id``, or ``None``."""
        for spec in self.providers:
            if spec.provider_id == provider_id:
                return spec
        return None

    @classmethod
    def from_toml_text(
        cls,
        text: str,
        *,
        source_path: str | None = None,
    ) -> RoutingPolicy:
        """Parse and validate a ``providers.toml`` string.

        Raises :meth:`VisceralError.config_invalid` on TOML syntax or schema
        errors.
        """
        label = source_path or "<providers.toml>"
        try:
            raw = tomllib.loads(text)
        except tomllib.TOMLDecodeError as exc:
            raise VisceralError.config_invalid(f"invalid TOML in {label}: {exc}") from exc
        try:
            doc = _TomlPolicyDocument.model_validate(raw)
            return cls(
                version=doc.version,
                providers=tuple(doc.providers),
                metadata=dict(doc.metadata),
                source="toml",
                source_path=source_path,
            )
        except ValidationError as exc:
            raise VisceralError.config_invalid(
                f"invalid provider schema in {label}: {_format_validation_error(exc)}"
            ) from exc

    @classmethod
    def from_toml_file(cls, path: Path) -> RoutingPolicy:
        """Read, parse, and validate ``path`` as a ``providers.toml`` file."""
        resolved = path.expanduser().resolve()
        if not resolved.exists():
            raise VisceralError.config_invalid(f"providers config file does not exist: {resolved}")
        if not resolved.is_file():
            raise VisceralError.config_invalid(
                f"providers config path is not a regular file: {resolved}"
            )
        try:
            text = resolved.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise VisceralError.config_invalid(
                f"cannot read providers config {resolved}: {exc}"
            ) from exc
        return cls.from_toml_text(text, source_path=str(resolved))

    @classmethod
    def builtin_default(
        cls,
        *,
        which: BinaryResolver | None = None,
    ) -> RoutingPolicy:
        """Safe built-in fallback policy discovering installed CLIs on ``PATH``."""
        resolver = which if which is not None else shutil.which
        discovered = [
            spec.provider_id for spec in BUILTIN_PROVIDERS if resolver(spec.binary) is not None
        ]
        return cls(
            version=POLICY_SCHEMA_VERSION,
            providers=BUILTIN_PROVIDERS,
            metadata={"discovered_installed": discovered},
            source="builtin",
            source_path=None,
        )

    @classmethod
    def load(
        cls,
        root: Path | None = None,
        *,
        config_path: Path | str | None = None,
        which: BinaryResolver | None = None,
    ) -> RoutingPolicy:
        """Load policy from ``config_path``, ``<root>/.visceral/providers.toml``, or built-in."""
        return load_routing_policy(root, config_path=config_path, which=which)


class ProviderStateRecord(BaseModel):
    """One persisted ``provider_state`` ledger row."""

    model_config = ConfigDict(frozen=True)

    provider_id: str
    vendor: str
    window_started_at: str | None = None
    window_requests: int = 0
    cooldown_until: str | None = None
    consecutive_failures: int = 0
    last_exit_code: int | None = None
    last_error: str = ""
    meta: dict[str, Any] = Field(default_factory=dict)
    updated_at: str


class ProviderStatus(BaseModel):
    """Live eligibility, quota window, binary, and cooldown snapshot of one provider."""

    model_config = ConfigDict(frozen=True)

    provider_id: str
    vendor: str
    harness: ProviderHarness
    binary: str
    binary_path: str | None = None
    installed: bool
    model: str | None = None
    fallback_models: list[str] = Field(default_factory=list)
    stages: list[ProviderStage]
    priority: int
    effective_priority: int
    zero_retention: bool = False
    window_5h_cap_requests: int | None = None
    window_started_at: str | None = None
    window_requests: int = 0
    window_remaining_requests: int | None = None
    window_expired: bool = False
    cooldown_active: bool = False
    cooldown_until: str | None = None
    consecutive_failures: int = 0
    last_exit_code: int | None = None
    last_error: str = ""
    eligible: bool
    ineligible_reasons: list[str] = Field(default_factory=list)


class QuotaReport(BaseModel):
    """Structured output payload for ``visceral quota`` and dispatch preflight."""

    model_config = ConfigDict(frozen=True)

    checked_at: str
    policy_source: Literal["toml", "builtin"]
    policy_path: str | None = None
    stage: ProviderStage | None = None
    providers: list[ProviderStatus]
    eligible_provider_ids: list[str]
    active_cooldowns: dict[str, str]


def default_providers_config_path(root: Path) -> Path:
    """Return ``<root>/.visceral/providers.toml`` without creating directories."""
    return db.state_dir(root.expanduser().resolve()) / PROVIDERS_CONFIG_FILENAME


def discover_installed_providers(
    *,
    which: BinaryResolver | None = None,
) -> tuple[ProviderSpec, ...]:
    """Return the subset of :data:`BUILTIN_PROVIDERS` whose binary is on ``PATH``."""
    resolver = which if which is not None else shutil.which
    return tuple(spec for spec in BUILTIN_PROVIDERS if resolver(spec.binary) is not None)


def load_routing_policy(
    root: Path | None = None,
    *,
    config_path: Path | str | None = None,
    which: BinaryResolver | None = None,
) -> RoutingPolicy:
    """Load :class:`RoutingPolicy` from explicit path, ``<root>/.visceral/providers.toml``, or PATH.

    Resolution order:
    1. Explicit ``config_path`` (``--providers-config``): must exist and parse
       cleanly, else raises ``VISCERAL_CONFIG_INVALID``.
    2. ``<root>/.visceral/providers.toml`` when ``root`` is given and that path
       exists on disk (if malformed or a directory, raises
       ``VISCERAL_CONFIG_INVALID``).
    3. Safe built-in fallback (:meth:`RoutingPolicy.builtin_default`) when no
       TOML file exists.
    """
    if config_path is not None:
        if isinstance(config_path, str) and not config_path.strip():
            raise VisceralError.config_invalid("providers config path must not be empty")
        candidate = Path(config_path).expanduser()
        if not candidate.is_absolute() and not candidate.exists() and root is not None:
            rooted = root.expanduser().resolve() / candidate
            if rooted.exists():
                candidate = rooted
        return RoutingPolicy.from_toml_file(candidate)

    if root is not None:
        default_path = default_providers_config_path(root)
        if default_path.exists():
            return RoutingPolicy.from_toml_file(default_path)

    return RoutingPolicy.builtin_default(which=which)


def _resolve_now(now: datetime | None) -> tuple[datetime, str]:
    """Return ``(now_utc_dt, fixed_width_utc_iso)`` using :func:`db.utcnow_iso`."""
    if now is None:
        now_iso = db.utcnow_iso()
        return datetime.fromisoformat(now_iso), now_iso
    if now.tzinfo is None:
        raise ValueError("now must be tz-aware (pass a UTC datetime)")
    dt = now.astimezone(UTC)
    return dt, dt.isoformat(timespec="microseconds")


def _format_utc(dt: datetime) -> str:
    """Format a tz-aware datetime as fixed-width UTC ISO-8601 (microseconds)."""
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def _parse_utc_iso(ts: str) -> datetime | None:
    """Parse an ISO-8601 timestamp to UTC; return ``None`` if unparseable."""
    try:
        parsed = datetime.fromisoformat(ts)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _is_window_expired(window_started_at: str | None, now_dt: datetime) -> bool:
    """True when ``now_dt - window_started_at >= 5 hours``."""
    if window_started_at is None:
        return False
    started_dt = _parse_utc_iso(window_started_at)
    if started_dt is None:
        return True
    return (now_dt - started_dt) >= WINDOW_5H_DURATION


def _is_cooldown_active(
    cooldown_until: str | None,
    now_dt: datetime,
    now_iso: str,
) -> bool:
    """True when ``cooldown_until`` is non-NULL and strictly greater than ``now``."""
    if cooldown_until is None:
        return False
    until_dt = _parse_utc_iso(cooldown_until)
    if until_dt is not None:
        return until_dt > now_dt
    return cooldown_until > now_iso


def _validate_stage(stage: str) -> ProviderStage:
    if stage not in PROVIDER_STAGES:
        valid = ", ".join(PROVIDER_STAGES)
        raise VisceralError.config_invalid(f"unknown stage {stage!r}; valid stages: {valid}")
    return stage


def resolve_effective_priority(
    spec: ProviderSpec,
    policy: RoutingPolicy,
    stage: ProviderStage | None = None,
) -> int:
    """Resolve the effective priority of ``spec`` for ``stage`` under ``policy``.

    Precedence when ``stage`` is provided:
    1. ``spec.stage_priorities[stage]`` if present,
    2. ``policy.metadata["stage_priority_overrides"][stage][spec.provider_id]``
       if it is an ``int`` (and not ``bool``),
    3. ``spec.priority``.

    When ``stage`` is ``None``, ``effective_priority == spec.priority``.
    """
    if stage is None:
        return spec.priority
    if stage in spec.stage_priorities:
        return spec.stage_priorities[stage]
    raw_overrides = policy.metadata.get("stage_priority_overrides")
    if isinstance(raw_overrides, Mapping):
        stage_overrides = raw_overrides.get(stage)
        if isinstance(stage_overrides, Mapping):
            candidate = stage_overrides.get(spec.provider_id)
            if isinstance(candidate, int) and not isinstance(candidate, bool):
                return candidate
    return spec.priority


def _row_to_state_record(row: sqlite3.Row) -> ProviderStateRecord:
    raw_meta = cast(str, row["meta_json"]) if row["meta_json"] is not None else "{}"
    try:
        parsed_meta = json.loads(raw_meta)
        meta = parsed_meta if isinstance(parsed_meta, dict) else {}
    except json.JSONDecodeError:
        meta = {}
    return ProviderStateRecord(
        provider_id=cast(str, row["provider_id"]),
        vendor=cast(str, row["vendor"]),
        window_started_at=cast(str | None, row["window_started_at"]),
        window_requests=int(row["window_requests"]),
        cooldown_until=cast(str | None, row["cooldown_until"]),
        consecutive_failures=int(row["consecutive_failures"]),
        last_exit_code=(int(row["last_exit_code"]) if row["last_exit_code"] is not None else None),
        last_error=cast(str, row["last_error"]),
        meta=meta,
        updated_at=cast(str, row["updated_at"]),
    )


def load_provider_states(conn: sqlite3.Connection) -> dict[str, ProviderStateRecord]:
    """Load all rows from ``provider_state`` keyed by ``provider_id``.

    Gracefully returns ``{}`` if ``provider_state`` does not exist yet (e.g.,
    when inspecting an unmigrated read-only database).
    """
    try:
        rows = conn.execute(
            "SELECT provider_id, vendor, window_started_at, window_requests, "
            "cooldown_until, consecutive_failures, last_exit_code, last_error, "
            "meta_json, updated_at FROM provider_state ORDER BY provider_id"
        ).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc).lower():
            return {}
        raise
    return {cast(str, row["provider_id"]): _row_to_state_record(row) for row in rows}


def _persist_expired_window_resets(
    conn: sqlite3.Connection,
    provider_ids: Sequence[str],
    now_iso: str,
) -> None:
    """Reset expired 5-hour rolling counters in ``provider_state`` when writable."""
    if not provider_ids:
        return
    sql = (
        "UPDATE provider_state SET window_started_at = NULL, window_requests = 0, "
        "updated_at = ? WHERE provider_id = ?"
    )
    with suppress(sqlite3.OperationalError):
        if conn.in_transaction:
            for provider_id in provider_ids:
                conn.execute(sql, (now_iso, provider_id))
        else:
            with db.write_transaction(conn):
                for provider_id in provider_ids:
                    conn.execute(sql, (now_iso, provider_id))


def _evaluate_policy(
    conn: sqlite3.Connection | None,
    policy: RoutingPolicy,
    *,
    stage: ProviderStage | None,
    exclude_vendors: Collection[str],
    require_installed: bool,
    now_dt: datetime,
    now_iso: str,
    resolver: BinaryResolver,
    persist_window_resets: bool,
) -> tuple[list[tuple[ProviderSpec, ProviderStatus]], dict[str, str]]:
    """Evaluate all providers in ``policy`` and sort deterministically."""
    states = load_provider_states(conn) if conn is not None else {}
    excluded = frozenset(exclude_vendors)
    expired_to_reset: list[str] = []
    active_cooldowns: dict[str, str] = {}
    evaluated: list[tuple[tuple[int, int, str], ProviderSpec, ProviderStatus]] = []

    for spec in policy.providers:
        state = states.get(spec.provider_id)
        binary_path = resolver(spec.binary)
        installed = binary_path is not None

        stored_started = state.window_started_at if state is not None else None
        stored_requests = state.window_requests if state is not None else 0
        window_expired = _is_window_expired(stored_started, now_dt)
        if window_expired:
            effective_started: str | None = None
            effective_requests = 0
            if state is not None and (stored_requests > 0 or stored_started is not None):
                expired_to_reset.append(spec.provider_id)
        else:
            effective_started = stored_started
            effective_requests = stored_requests

        stored_cooldown = state.cooldown_until if state is not None else None
        cooldown_active = _is_cooldown_active(stored_cooldown, now_dt, now_iso)
        active_cooldown_until = stored_cooldown if cooldown_active else None
        if cooldown_active and stored_cooldown is not None:
            active_cooldowns[spec.provider_id] = stored_cooldown

        consecutive_failures = state.consecutive_failures if state is not None else 0
        last_exit_code = state.last_exit_code if state is not None else None
        last_error = state.last_error if state is not None else ""

        reasons: list[str] = []
        if stage is not None and stage not in spec.stages:
            reasons.append("stage_unsupported")
        if spec.vendor in excluded:
            reasons.append("vendor_excluded")
        if require_installed and not installed:
            reasons.append("binary_not_installed")
        if cooldown_active:
            reasons.append("cooldown_active")
        if (
            spec.window_5h_cap_requests is not None
            and effective_requests >= spec.window_5h_cap_requests
        ):
            reasons.append("window_5h_cap_reached")

        remaining: int | None = None
        if spec.window_5h_cap_requests is not None:
            remaining = max(0, spec.window_5h_cap_requests - effective_requests)

        effective_priority = resolve_effective_priority(spec, policy, stage)

        status = ProviderStatus(
            provider_id=spec.provider_id,
            vendor=spec.vendor,
            harness=spec.harness,
            binary=spec.binary,
            binary_path=binary_path,
            installed=installed,
            model=spec.model,
            fallback_models=list(spec.fallback_models),
            stages=list(spec.stages),
            priority=spec.priority,
            effective_priority=effective_priority,
            zero_retention=spec.zero_retention,
            window_5h_cap_requests=spec.window_5h_cap_requests,
            window_started_at=effective_started,
            window_requests=effective_requests,
            window_remaining_requests=remaining,
            window_expired=window_expired,
            cooldown_active=cooldown_active,
            cooldown_until=active_cooldown_until,
            consecutive_failures=consecutive_failures,
            last_exit_code=last_exit_code,
            last_error=last_error,
            eligible=not reasons,
            ineligible_reasons=reasons,
        )
        sort_key = (effective_priority, consecutive_failures, spec.provider_id)
        evaluated.append((sort_key, spec, status))

    if persist_window_resets and conn is not None and expired_to_reset:
        _persist_expired_window_resets(conn, expired_to_reset, now_iso)

    evaluated.sort(key=lambda item: item[0])
    ordered_pairs = [(spec, status) for _, spec, status in evaluated]
    return ordered_pairs, dict(sorted(active_cooldowns.items()))


def inspect_providers(
    conn: sqlite3.Connection | None,
    policy: RoutingPolicy,
    *,
    stage: str | None = None,
    exclude_vendors: Collection[str] = frozenset(),
    require_installed: bool = True,
    now: datetime | None = None,
    which: BinaryResolver | None = None,
) -> QuotaReport:
    """Build a read-only :class:`QuotaReport` snapshot across all policy providers."""
    validated_stage = _validate_stage(stage) if stage is not None else None
    now_dt, now_iso = _resolve_now(now)
    resolver = which if which is not None else shutil.which
    pairs, active_cooldowns = _evaluate_policy(
        conn,
        policy,
        stage=validated_stage,
        exclude_vendors=exclude_vendors,
        require_installed=require_installed,
        now_dt=now_dt,
        now_iso=now_iso,
        resolver=resolver,
        persist_window_resets=False,
    )
    statuses = [status for _, status in pairs]
    eligible_ids = [status.provider_id for status in statuses if status.eligible]
    return QuotaReport(
        checked_at=now_iso,
        policy_source=policy.source,
        policy_path=policy.source_path,
        stage=validated_stage,
        providers=statuses,
        eligible_provider_ids=eligible_ids,
        active_cooldowns=active_cooldowns,
    )


def list_eligible_providers(
    conn: sqlite3.Connection,
    policy: RoutingPolicy,
    *,
    stage: str,
    exclude_vendors: Collection[str] = frozenset(),
    require_installed: bool = True,
    now: datetime | None = None,
    which: BinaryResolver | None = None,
) -> list[ProviderSpec]:
    """Return all eligible :class:`ProviderSpec` candidates in deterministic priority order.

    Orders by ``(effective_priority, consecutive_failures, provider_id)`` and
    auto-resets any expired 5-hour rolling windows
    (``now - window_started_at >= 5 hours``). Returns ``[]`` when no candidate
    qualifies.
    """
    validated_stage = _validate_stage(stage)
    now_dt, now_iso = _resolve_now(now)
    resolver = which if which is not None else shutil.which
    pairs, _ = _evaluate_policy(
        conn,
        policy,
        stage=validated_stage,
        exclude_vendors=exclude_vendors,
        require_installed=require_installed,
        now_dt=now_dt,
        now_iso=now_iso,
        resolver=resolver,
        persist_window_resets=True,
    )
    return [spec for spec, status in pairs if status.eligible]


def select_provider(
    conn: sqlite3.Connection,
    policy: RoutingPolicy,
    *,
    stage: str,
    exclude_vendors: Collection[str] = frozenset(),
    require_installed: bool = True,
    now: datetime | None = None,
    which: BinaryResolver | None = None,
) -> ProviderSpec:
    """Select the highest-ranked eligible :class:`ProviderSpec` for ``stage``.

    Filters to providers supporting ``stage``, ``vendor not in exclude_vendors``,
    binary resolving on ``PATH`` (when ``require_installed=True``),
    ``cooldown_until`` NULL or ``<= now_iso``, and active 5-hour rolling
    ``window_requests`` below ``window_5h_cap_requests`` (auto-resetting the 5h
    counter when ``now - window_started_at >= 5 hours``). Orders
    deterministically by ``(effective_priority, consecutive_failures, provider_id)``.

    Raises :meth:`VisceralError.provider_unavailable`
    (``VISCERAL_PROVIDER_UNAVAILABLE``, exit 3) when no provider is eligible.
    """
    validated_stage = _validate_stage(stage)
    now_dt, now_iso = _resolve_now(now)
    resolver = which if which is not None else shutil.which
    pairs, _ = _evaluate_policy(
        conn,
        policy,
        stage=validated_stage,
        exclude_vendors=exclude_vendors,
        require_installed=require_installed,
        now_dt=now_dt,
        now_iso=now_iso,
        resolver=resolver,
        persist_window_resets=True,
    )
    for spec, status in pairs:
        if status.eligible:
            return spec

    if not pairs:
        detail = "policy defines zero providers"
    else:
        summaries = [
            f"{status.provider_id} ({', '.join(status.ineligible_reasons)})" for _, status in pairs
        ]
        detail = "; ".join(summaries)
    excluded_note = f" (exclude_vendors={sorted(exclude_vendors)})" if exclude_vendors else ""
    raise VisceralError.provider_unavailable(
        f"no eligible provider for stage {validated_stage!r}{excluded_note}: {detail}"
    )


def record_provider_attempt(
    conn: sqlite3.Connection,
    *,
    provider_id: str,
    vendor: str,
    succeeded: bool,
    rate_limited: bool = False,
    exit_code: int | None = None,
    error_summary: str = "",
    cooldown_seconds: int = DEFAULT_COOLDOWN_SECONDS,
    now: datetime | None = None,
) -> ProviderStateRecord:
    """Record one provider execution attempt atomically inside ``write_transaction``.

    - Auto-resets the 5-hour rolling counter when ``window_started_at`` is NULL
      or ``now - window_started_at >= 5 hours``, then increments
      ``window_requests``.
    - Resets ``consecutive_failures`` to ``0`` on ``succeeded=True``; increments
      by ``1`` on ``succeeded=False``.
    - Sets ``cooldown_until`` to fixed-width UTC ISO-8601
      (``now + cooldown_seconds``) when ``rate_limited=True``; clears expired
      or succeeded cooldowns.
    """
    clean_provider_id = _validate_non_empty_str(provider_id, "provider_id")
    clean_vendor = _validate_non_empty_str(vendor, "vendor")
    if cooldown_seconds < 0:
        raise ValueError("cooldown_seconds must be non-negative")
    now_dt, now_iso = _resolve_now(now)

    with db.write_transaction(conn):
        existing = conn.execute(
            "SELECT window_started_at, window_requests, cooldown_until, "
            "consecutive_failures, meta_json FROM provider_state "
            "WHERE provider_id = ?",
            (clean_provider_id,),
        ).fetchone()

        if existing is None:
            new_window_started = now_iso
            new_window_requests = 1
            prev_failures = 0
            prev_cooldown: str | None = None
            meta_json = "{}"
        else:
            stored_started = cast(str | None, existing["window_started_at"])
            stored_requests = int(existing["window_requests"])
            if stored_started is None or _is_window_expired(stored_started, now_dt):
                new_window_started = now_iso
                new_window_requests = 1
            else:
                new_window_started = stored_started
                new_window_requests = stored_requests + 1
            prev_failures = int(existing["consecutive_failures"])
            prev_cooldown = cast(str | None, existing["cooldown_until"])
            meta_json = (
                cast(str, existing["meta_json"]) if existing["meta_json"] is not None else "{}"
            )

        new_failures = 0 if succeeded else prev_failures + 1
        if rate_limited:
            new_cooldown: str | None = _format_utc(now_dt + timedelta(seconds=cooldown_seconds))
        elif succeeded:
            new_cooldown = None
        else:
            new_cooldown = (
                prev_cooldown if _is_cooldown_active(prev_cooldown, now_dt, now_iso) else None
            )

        last_error = "" if succeeded else error_summary

        conn.execute(
            """INSERT INTO provider_state (
                provider_id,
                vendor,
                window_started_at,
                window_requests,
                cooldown_until,
                consecutive_failures,
                last_exit_code,
                last_error,
                meta_json,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(provider_id) DO UPDATE SET
                vendor = excluded.vendor,
                window_started_at = excluded.window_started_at,
                window_requests = excluded.window_requests,
                cooldown_until = excluded.cooldown_until,
                consecutive_failures = excluded.consecutive_failures,
                last_exit_code = excluded.last_exit_code,
                last_error = excluded.last_error,
                meta_json = excluded.meta_json,
                updated_at = excluded.updated_at
            """,
            (
                clean_provider_id,
                clean_vendor,
                new_window_started,
                new_window_requests,
                new_cooldown,
                new_failures,
                exit_code,
                last_error,
                meta_json,
                now_iso,
            ),
        )
        row = conn.execute(
            "SELECT provider_id, vendor, window_started_at, window_requests, "
            "cooldown_until, consecutive_failures, last_exit_code, last_error, "
            "meta_json, updated_at FROM provider_state WHERE provider_id = ?",
            (clean_provider_id,),
        ).fetchone()
        assert row is not None
        return _row_to_state_record(row)


def format_quota_report(report: QuotaReport) -> str:
    """Render a compact human-readable summary of a :class:`QuotaReport`."""
    source_desc = (
        f"{report.policy_source} ({report.policy_path})"
        if report.policy_path
        else report.policy_source
    )
    stage_line = f"stage: {report.stage}" if report.stage else "stage: all"
    lines = [
        f"policy: {source_desc}",
        stage_line,
        f"eligible: {', '.join(report.eligible_provider_ids) or '(none)'}",
    ]
    for item in report.providers:
        cap = (
            f"{item.window_requests}/{item.window_5h_cap_requests}"
            if item.window_5h_cap_requests is not None
            else f"{item.window_requests}/unlimited"
        )
        state = "eligible" if item.eligible else f"skip({','.join(item.ineligible_reasons)})"
        install_tag = "installed" if item.installed else "missing"
        cooldown_tag = f" cooldown_until={item.cooldown_until}" if item.cooldown_active else ""
        prio_tag = (
            f"{item.effective_priority}(base={item.priority})"
            if item.effective_priority != item.priority
            else f"{item.priority}"
        )
        lines.append(
            f"  {item.provider_id} [{item.vendor}/{item.harness}] "
            f"prio={prio_tag} bin={item.binary}({install_tag}) "
            f"5h={cap} fails={item.consecutive_failures}{cooldown_tag} -> {state}"
        )
    return "\n".join(lines)
