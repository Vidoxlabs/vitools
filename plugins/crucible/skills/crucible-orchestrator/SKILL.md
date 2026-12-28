---
name: crucible-orchestrator
description: 'PLACEHOLDER (M5 authors real content). Domain workflow for the Crucible orchestrator role: planning deep-research sessions as a DAG of nodes with negative boundaries and sufficiency criteria, delegating nodes to worker agents on the shared blackboard, and tracking gaps in FIFO order.'
license: MIT
compatibility: Requires Python 3.12+ and the uv workspace in the ViTools repository.
metadata:
  author: Vioxniv
  category: domain-workflow
---

# crucible-orchestrator

> PLACEHOLDER — Milestone M5 authors the real domain-workflow content. This
> file exists so the manifest's `[[skills]]` claim validates in M1.

## Purpose

Describe the orchestrator role in a Crucible deep-research session: decompose
a research objective into a DAG of nodes (each with an objective, negative
boundaries, sufficiency criteria, and an effort tier of solo, comparison, or
broad), delegate nodes to worker agents, and monitor the shared blackboard
for conflicts and gaps.

## When to Use

- Trigger this skill when a request asks to plan or coordinate a Crucible
  research session across multiple worker agents.

## Procedure (M1 state)

1. Read the owning manifest (packages/crucible/vitool.toml).
2. In M1 the DAG node storage exists as the `dag_nodes` table (see
   `crucible.db`); node planning logic lands in M2.
3. Expect `CRUCIBLE_NOT_IMPLEMENTED` (exit 3) from the `crucible_session`
   MCP tool and the `crucible session` CLI subcommand until M2.

## Boundaries

- Never hand-edit generated files; run `uv run vitools sync` after manifest
  edits.
- Never force synthetic consensus on contested aspects; unresolved ties stay
  `Contested` (see the Psi scorer in `crucible.claims`).
