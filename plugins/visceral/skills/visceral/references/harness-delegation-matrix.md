# Visceral harness delegation matrix

`visceral init-agents [--target T] [--root PATH]` materializes the four
Visceral roles in each harness's native schema under the coordination root.
Every path, marker, and tool list below matches
`packages/visceral/src/visceral/bootstrap.py` exactly.

## The four roles and their least-privilege tool posture

| Role | Canonical tools | Posture |
| :-- | :-- | :-- |
| `visceral-scout` | Read, Glob, Grep, LS | Read-only reconnaissance; records findings with `visceral_recon` |
| `visceral-critic` | Read, Glob, Grep | Read-only plan critique; verdicts `blocker`/`warning`/`info` |
| `visceral-worker` | Read, Glob, Grep, Write, Edit | Writes restricted to its leased file patterns; never Bash (checks belong to the verifier) |
| `visceral-verifier` | Read, Glob, Grep, Bash | Read-only plus run checks; never Write/Edit; records evidence with `visceral_verify` |

Read-only roles (never modify files): `visceral-scout`, `visceral-critic`,
`visceral-verifier`. Only the worker writes; only the verifier runs shell
checks.

## Target x role file matrix (exact repo-relative paths)

`visceral init-agents --target <h>` writes, for each role, the file at the
path below (the `{role}` placeholder is the role name):

| Target | Path template | Schema markers |
| :-- | :-- | :-- |
| `claude-code` | `.claude/agents/{role}.md` | Markdown `--` frontmatter: `name`, `description`, `tools` comma list + role body |
| `codex` | `.codex/agents/{role}.toml` | TOML: `name`, `description`, `tools` array, `sandbox` = `read-only` (scout/critic/verifier) or `workspace-write` (worker) |
| `cursor` | `.cursor/agents/{role}.md` | Markdown frontmatter: `name`, `description`, `readonly: true` (scout/critic/verifier) or `readonly: false` (worker), `tools` comma list + role body |
| `mistral-vibe` | `.vibe/agents/{role}.toml` | TOML: `agent_type = "subagent"`, `name`, `description`, `tools` array, `read_only` = true (scout/critic/verifier) or false (worker) |
| `antigravity` | `.agents/agents/{role}.md` | Markdown frontmatter: `name`, `description`, explicit YAML `tools:` list + role body |
| `opencode` | `.opencode/agents/{role}.md` | Markdown frontmatter: `name`, `description`, `mode: subagent`, `tools` comma list, `permission:` block + role body |

So one `--target` materializes 4 files (one per role); `--target auto`
materializes 4 files per detected harness.

### opencode permission rules (derived from the role's tool list)

| Role | `permission.edit` | `permission.write` | `permission.bash` |
| :-- | :-- | :-- | :-- |
| `visceral-scout` | deny | deny | deny |
| `visceral-critic` | deny | deny | deny |
| `visceral-worker` | allow | allow | deny |
| `visceral-verifier` | deny | deny | allow |

(`allow` exactly when the capability's tool — Edit/Write/Bash — is in the
role's canonical tool list.)

## Auto-detection rules (target `auto`, exact)

A harness is DETECTED when either marker holds:

1. **Env marker** (non-empty value in the process environment):

   | Harness | Env marker | Config dir (disk marker) |
   | :-- | :-- | :-- |
   | `claude-code` | `CLAUDECODE` | `.claude` |
   | `codex` | `CODEX_HOME` | `.codex` |
   | `cursor` | `CURSOR_AGENT` | `.cursor` |
   | `mistral-vibe` | `VIBE_HOME` | `.vibe` |
   | `antigravity` | `ANTIGRAVITY_AGENT` | `.agents` |
   | `opencode` | `OPENCODE` | `.opencode` |

2. **Disk marker**: the harness's config directory exists under the root.

`detect_harnesses` returns the union of both marker kinds, de-duplicated, in
the fixed order `claude-code`, `codex`, `cursor`, `mistral-vibe`,
`antigravity`, `opencode`. `init-agents --target auto` materializes for ALL
detected harnesses and fails closed with `VISCERAL_BOOTSTRAP_INVALID`
(exit 2) when none is detected — pass `--target` explicitly in that case. An
explicit target ignores detection entirely.

## Safety contract (exact)

- The CLI default root is the coordination root resolved from the cwd
  (`VISCERAL_ROOT` override, then `.git` discovery) — never the user home;
  `init_agents` additionally REFUSES a root that resolves to the home
  directory (`VISCERAL_BOOTSTRAP_INVALID`).
- Every write is containment-checked: the fully resolved target must stay
  inside the resolved root, so a symlinked harness directory pointing
  outside the root is refused before anything is created.
- Writes go through atomic temp-file + rename; re-runs are idempotent —
  byte-identical files are reported `unchanged` and not rewritten (the
  result lists each file as `written` or `unchanged`).
- Blocked folders (`.git`, `.claude`, `.codex`, `.cursor`, `.agents`,
  `.vibe`, `.opencode`, `.ssh`, `.visceral`, matched after NFKC+casefold
  folding) are never valid lease-pattern targets, so role files and the
  coordination state directory are never overwritten by swarm work.
