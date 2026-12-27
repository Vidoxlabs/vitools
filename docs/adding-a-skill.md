# Adding a skill

Skills are portable Agent Skills directories under `skills/<slug>/` with a
`SKILL.md` entrypoint. Every skill must be claimed by exactly one tool or
bundle.

## Steps

1. **Scaffold the skill and link it to its owner.**

   ```sh
   uv run vitools new-skill <slug> --into <tool-or-bundle> --description "..."
   ```

   - `<slug>`: kebab-case, matches `^[a-z0-9]+(-[a-z0-9]+)*$`.
   - `--into`: the slug of the owning tool (e.g. `yt-md`) or bundle (e.g.
     `vitools-meta`). The scaffolder appends a `[[skills]]` entry to the
     owner's manifest (`vitool.toml` or `bundle.toml`) with role
     `tool-usage` for tools and `meta-authoring` for bundles, and reports the
     new `SKILL.md` as `created` and the owner manifest as `updated` (it is
     appended to, never recreated).
   - `--description`: third person, no second-person pronouns; the combined
     skill description must stay ≤ 1024 chars.
   - The scaffolder validates in memory before writing and re-runs
     `vitools sync` automatically. The scaffolded `SKILL.md` body references
     the **owner's** manifest path and the **owner's** slug in its `smoke` /
     `bump` commands (round-2 M5 fix: with the skill's own slug those
     commands fail with "unknown slug" whenever the skill slug differs from
     the owner slug).

2. **Edit `skills/<slug>/SKILL.md`** to fill in the body. The scaffolded body
   is a generic starting point — replace the Purpose/Procedure sections with
   your skill's real workflow (keep the frontmatter contract below). The
   contract (enforced by `uv run vitools validate [--strict]`):

   | Rule | Detail |
   | :-- | :-- |
   | Frontmatter opens on line 1 | The file starts with `---` on line 1 and has a closing `---`. |
   | `name` equals the folder name | Frontmatter `name` == `skills/<slug>` directory name, matching `^[a-z0-9]+(-[a-z0-9]+)*$`. |
   | No top-level `version` key | A `version` field in frontmatter is an error (`skill-version` rule). |
   | Description length | 1–1024 chars. |
   | Third person | No `you`/`your`/`yours`/`yourself`/`yourselves` (case-insensitive) in the description or body — flagged as an error in `--strict` mode. |
   | Body size | ≤ 500 lines. |
   | File size | ≤ 24,000 bytes. |

3. **Regenerate and validate.**

   ```sh
   uv run vitools sync
   uv run vitools validate --strict --check-drift
   ```

## Ownership rules

- **Exactly one owner.** Every directory under `skills/` must be claimed by
  exactly one tool or bundle via a `[[skills]]` entry in its manifest.
- **Orphan skills fail validation** — a `skills/<dir>/` with no claiming
  `[[skills]]` entry is an error.
- **Doubly-claimed skills fail validation** — two units claiming the same
  skill name is an error.
- **Slugs are unique across tools and bundles** — a skill slug cannot collide
  with a tool or bundle slug.
- Support files (references, assets, agents metadata) live inside the skill
  directory alongside `SKILL.md`; the generator vendors the whole directory
  into every targeted harness's plugin bundle.
