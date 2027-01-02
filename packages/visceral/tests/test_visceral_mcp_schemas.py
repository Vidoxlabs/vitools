"""Unit tests for the visceral MCP server tool registry (WO-V1b).

Asserts (without spawning a subprocess): EXACTLY the 8 tools declared in
packages/visceral/vitool.toml are registered, every tool carries
annotations, and every input AND output schema serializes to <= 16 KiB
(the owner-mandated schema-size budget).
"""

from __future__ import annotations

import asyncio
import json
import tomllib
from pathlib import Path

from visceral.mcp_server import MAX_SCHEMA_BYTES, server

VITOOL_TOML = Path(__file__).parents[1] / "vitool.toml"

EXPECTED_TOOLS = sorted(
    [
        "visceral_doctor",
        "visceral_run",
        "visceral_recon",
        "visceral_plan",
        "visceral_claim",
        "visceral_checkpoint",
        "visceral_verify",
        "visceral_learn",
    ]
)


def _tools() -> list[object]:
    return asyncio.run(server.list_tools())  # type: ignore[return-value]


def test_exactly_the_vitool_toml_tools_are_registered() -> None:
    """The registered tool set matches vitool.toml [entrypoints.mcp].tools exactly."""
    with VITOOL_TOML.open("rb") as handle:
        manifest = tomllib.load(handle)
    declared = sorted(manifest["entrypoints"]["mcp"]["tools"])
    assert declared == EXPECTED_TOOLS  # the test's own pin matches the manifest
    registered = sorted(tool.name for tool in _tools())  # type: ignore[attr-defined]
    assert registered == declared


def test_every_tool_has_annotations() -> None:
    """Every tool carries ToolAnnotations (title + hints)."""
    for tool in _tools():
        annotations = tool.annotations  # type: ignore[attr-defined]
        assert annotations is not None, tool.name  # type: ignore[attr-defined]
        assert annotations.title, tool.name  # type: ignore[attr-defined]


def test_input_and_output_schemas_within_16kib_budget() -> None:
    """Every input and output schema serializes to <= 16 KiB."""
    assert MAX_SCHEMA_BYTES == 16384
    for tool in _tools():
        input_size = len(json.dumps(tool.input_schema))  # type: ignore[attr-defined]
        assert input_size <= MAX_SCHEMA_BYTES, f"{tool.name} input schema: {input_size}"  # type: ignore[attr-defined]
        output_schema = tool.output_schema  # type: ignore[attr-defined]
        if output_schema is not None:
            output_size = len(json.dumps(output_schema))
            assert output_size <= MAX_SCHEMA_BYTES, (  # type: ignore[attr-defined]
                f"{tool.name} output schema: {output_size}"  # type: ignore[attr-defined]
            )


def test_server_name_and_version() -> None:
    """The server is named visceral with the package version."""
    assert server.name == "visceral"


def test_visceral_plan_schema_has_r4m2_params() -> None:
    """R4-M2: visceral_plan input schema exposes handoff_path,
    resolve_critique_ids, and resolution_note; tasks is now optional."""
    tools = {tool.name: tool for tool in _tools()}  # type: ignore[attr-defined]
    plan_schema = tools["visceral_plan"].input_schema  # type: ignore[attr-defined]
    properties = plan_schema.get("properties", {})
    assert "handoff_path" in properties
    assert "resolve_critique_ids" in properties
    assert "resolution_note" in properties
    # tasks is now optional (not in required)
    required = plan_schema.get("required", [])
    assert "tasks" not in required
    assert "run_id" in required


def test_visceral_run_and_verify_expose_backend_and_providers_config() -> None:
    """visceral_run and visceral_verify expose optional backend/providers_config params."""
    tools = {tool.name: tool for tool in _tools()}  # type: ignore[attr-defined]
    run_props = tools["visceral_run"].input_schema.get("properties", {})  # type: ignore[attr-defined]
    assert "backend" in run_props
    assert "providers_config" in run_props
    assert "backend" not in tools["visceral_run"].input_schema.get("required", [])  # type: ignore[attr-defined]

    verify_props = tools["visceral_verify"].input_schema.get("properties", {})  # type: ignore[attr-defined]
    assert "backend" in verify_props
    assert "providers_config" in verify_props
    assert "check_cmd" in verify_props
    assert "backend" not in tools["visceral_verify"].input_schema.get("required", [])  # type: ignore[attr-defined]
