"""Tests for crucible.sources (M2): shared source registry + domain classification."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from crucible import db, state
from crucible.errors import CrucibleError
from crucible.security import sha256_hex
from crucible.sources import (
    SCHOLARLY_HOSTS,
    SourceInput,
    domain_tier,
    fold_host,
    is_paywall_or_login,
    load_source_keys,
    path_depth,
    register_sources,
    require_session,
    source_id_for,
)


def _conn(tmp_path: Path) -> sqlite3.Connection:
    """Bare database with the session row EXPLICITLY initialized (M5b rule).

    Module-level writes no longer auto-provision the sessions row, so the
    fixture creates it through the explicit init path (state.init_session).
    """
    conn = db.connect_at(tmp_path / "state.db")
    state.init_session(conn, tmp_path, "s1")
    return conn


def test_source_id_for_deterministic_and_session_scoped() -> None:
    a = source_id_for("s1", "https://a.example/x")
    assert a == source_id_for("s1", "https://a.example/x")
    assert a.startswith("src-")
    assert len(a) == len("src-") + 16
    # Same URL in a different session -> different id (sources PK is global).
    assert source_id_for("s2", "https://a.example/x") != a
    assert source_id_for("s1", "https://a.example/y") != a


def test_fold_host_strips_www_case_and_port() -> None:
    assert fold_host("https://WWW.Example.COM:8443/path?q=1") == "example.com"
    assert fold_host("https://example.com") == "example.com"
    assert fold_host("not a url") == ""
    assert fold_host("") == ""


def test_domain_tier_rules() -> None:
    assert domain_tier("arxiv.org") == "A"
    assert domain_tier("www.nature.com") == "A"
    assert domain_tier("agencie.gouv.fr") == "C"  # not .gov TLD
    assert domain_tier("nasa.gov") == "A"
    assert domain_tier("mit.edu") == "A"
    assert domain_tier("reuters.com") == "B"
    assert domain_tier("www.nytimes.com") == "D"
    assert domain_tier("random-blog.example") == "C"
    assert domain_tier("") == "C"
    # Every scholarly host in the builtin set maps to A (drift guard).
    for host in SCHOLARLY_HOSTS:
        assert domain_tier(host) == "A", host


def test_path_depth_counts_non_empty_segments() -> None:
    assert path_depth("https://a.example") == 0
    assert path_depth("https://a.example/") == 0
    assert path_depth("https://a.example/x") == 1
    assert path_depth("https://a.example/x/y/z") == 3
    assert path_depth("https://a.example/x//y") == 2


def test_is_paywall_or_login() -> None:
    assert is_paywall_or_login("https://www.wsj.com/articles/x")
    assert is_paywall_or_login("https://a.example/login")
    assert is_paywall_or_login("https://a.example/signin?next=/x")
    assert is_paywall_or_login("https://a.example/auth/callback")
    assert not is_paywall_or_login("https://a.example/about")
    assert not is_paywall_or_login("https://arxiv.org/abs/1234.5678")


def test_require_session_fails_closed_and_passes_when_initialized(tmp_path: Path) -> None:
    """M5b: require_session replaced auto-provisioning ensure_session.

    Intent preserved from the old idempotency test: the helper is safe to
    call repeatedly, rejects bad ids, and never writes — but it now REQUIRES
    the row (created only via explicit init) instead of inserting it.
    """
    conn = db.connect_at(tmp_path / "state.db")  # bare: NO session row
    try:
        with pytest.raises(CrucibleError) as excinfo:
            require_session(conn, "s1")
        assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
        assert "s1" in excinfo.value.message
        assert int(conn.execute("SELECT COUNT(*) FROM sessions").fetchone()[0]) == 0
        state.init_session(conn, tmp_path, "s1")  # explicit init creates the row
        require_session(conn, "s1")
        require_session(conn, "s1")  # repeated calls are read-only no-ops
        rows = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
        assert int(rows[0]) == 1
        with pytest.raises(CrucibleError) as excinfo:
            require_session(conn, "bad id!")
        assert excinfo.value.code == "CRUCIBLE_SESSION_INVALID"
    finally:
        conn.close()


def test_register_sources_one_transaction_and_dedup(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        ids = register_sources(
            conn,
            tmp_path,
            "s1",
            [
                SourceInput(key="https://a.example/x", url="https://a.example/x"),
                SourceInput(key="https://b.example/y", url="https://b.example/y", modality="pdf"),
            ],
        )
        assert len(ids) == 2
        assert all(i.startswith("src-") for i in ids)
        # Re-registering the same key is a no-op (INSERT OR IGNORE); the
        # session row came from the fixture's explicit init (M5b).
        again = register_sources(
            conn,
            tmp_path,
            "s1",
            [SourceInput(key="https://a.example/x", url="https://a.example/x")],
        )
        assert again == [ids[0]]
        count = conn.execute("SELECT COUNT(*) FROM sources").fetchone()
        assert int(count[0]) == 2
        session = conn.execute("SELECT COUNT(*) FROM sessions").fetchone()
        assert int(session[0]) == 1
        row = conn.execute(
            "SELECT modality, domain_authority_tier, sha256 FROM sources WHERE source_id = ?",
            (ids[1],),
        ).fetchone()
        assert str(row[0]) == "pdf"
        # Placeholder content hash before fetch: sha256 of the canonical key.
        assert str(row[2]) == sha256_hex("https://b.example/y")
    finally:
        conn.close()


def test_register_sources_update_content_upserts(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        (sid,) = register_sources(
            conn,
            tmp_path,
            "s1",
            [SourceInput(key="https://a.example/x", url="https://a.example/x")],
        )
        register_sources(
            conn,
            tmp_path,
            "s1",
            [
                SourceInput(
                    key="https://a.example/x",
                    url="https://a.example/x",
                    local_path="corpus/fetched/x.md",
                    sha256="deadbeef",
                )
            ],
            update_content=True,
        )
        row = conn.execute(
            "SELECT local_path, sha256 FROM sources WHERE source_id = ?", (sid,)
        ).fetchone()
        assert str(row[0]) == "corpus/fetched/x.md"
        assert str(row[1]) == "deadbeef"
        # Without update_content the fetched fields are NOT clobbered.
        register_sources(
            conn,
            tmp_path,
            "s1",
            [SourceInput(key="https://a.example/x", url="https://a.example/x", sha256="other")],
        )
        row = conn.execute("SELECT sha256 FROM sources WHERE source_id = ?", (sid,)).fetchone()
        assert str(row[0]) == "deadbeef"
    finally:
        conn.close()


def test_register_sources_validates_inputs(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        with pytest.raises(CrucibleError) as excinfo:
            register_sources(conn, tmp_path, "s1", [SourceInput(key="k", modality="hologram")])
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            register_sources(
                conn, tmp_path, "s1", [SourceInput(key="k", domain_authority_tier="Z")]
            )
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        with pytest.raises(CrucibleError) as excinfo:
            register_sources(
                conn, tmp_path, "s1", [SourceInput(key="k", local_path="../escape.md")]
            )
        assert excinfo.value.code == "CRUCIBLE_PATH_UNSAFE"
        with pytest.raises(CrucibleError) as excinfo:
            register_sources(conn, tmp_path, "s1", [SourceInput(key="")])
        assert excinfo.value.code == "CRUCIBLE_INPUT_INVALID"
        # Nothing was written by the failed calls.
        assert int(conn.execute("SELECT COUNT(*) FROM sources").fetchone()[0]) == 0
    finally:
        conn.close()


def test_load_source_keys_collects_urls_and_dois(tmp_path: Path) -> None:
    conn = _conn(tmp_path)
    try:
        register_sources(
            conn,
            tmp_path,
            "s1",
            [
                SourceInput(key="https://a.example/x", url="https://a.example/x", doi="10.1/a"),
                SourceInput(key="https://b.example/y", url="https://b.example/y"),
            ],
        )
        keys = load_source_keys(conn, "s1")
        assert "https://a.example/x" in keys
        assert "10.1/a" in keys
        assert "https://b.example/y" in keys
        assert load_source_keys(conn, "other") == set()
    finally:
        conn.close()
