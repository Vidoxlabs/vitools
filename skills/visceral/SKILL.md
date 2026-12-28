---
name: visceral
description: Zero-daemon multi-harness subagent swarm orchestrator with sqlite3 coordination. This skill should be used when a contributor or agent asks to run a Visceral swarm, claim work with visceral_claim, or coordinate subagents through the shared .visceral state database in the ViTools repository.
license: MIT
compatibility: Requires Python 3.12+ and the uv workspace in the ViTools repository.
metadata:
  author: Vioxniv
  category: tool-usage
---

# Visceral

> PLACEHOLDER (WO-V0): this skill content is a scaffold placeholder that
> satisfies the repository skill rules so `vitools validate --strict` passes.
> WO-V2 replaces this file with the real tool-usage skill content.

## Purpose

Provide the visceral workflow for the ViTools repository. Zero-daemon
multi-harness subagent swarm orchestrator with sqlite3 coordination.

## When to Use

- Trigger this skill when a request mentions visceral or Visceral.
- Trigger this skill when a task needs the capabilities this unit provides.

## Procedure

1. Read the owning manifest (packages/visceral/vitool.toml) for the declared
   entrypoints, permissions, and adapter targets.
2. Run `uv run vitools validate --strict` before and after any change.
3. Run `uv run vitools sync` after editing the manifest; never hand-edit
   generated files.
4. Keep every version field aligned with `uv run vitools bump visceral <version>`.

## Boundaries

- Never hand-edit files under plugins/, .claude-plugin/, .cursor-plugin/,
  .agents/plugins/, or adapters/configs/; generate them with
  `uv run vitools sync`.
- Direct all server logging to stderr; stdout carries JSON-RPC frames only.
- Keep the manifest version, pyproject version, and git_ref aligned through
  `uv run vitools bump`.
