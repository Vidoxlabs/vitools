# Manual client checks

Automated, credential-free checks for the four pinnable clients live in
`uv run vitools clients` (see `docs/install.md`). Three harnesses have **no
automated credential-free client check**, so they are verified manually with
the short procedures below. Run them after `uv run vitools sync` and before
tagging a release. Replace `<repo-path>` with the absolute path of a local
clone; never paste real home-folder paths into shared documents.

---

## Mistral Vibe (plugin loading — five lines)

`vitools clients` proves the pinned Vibe runs credential-free and that the
generated `adapters/configs/mistral-vibe.config.toml` validates against Vibe's
own `vibe config schema`. It CANNOT prove plugin loading (no supported
no-account plugin inspection exists in Vibe 3.2.9). Manual check:

1. `uvx --from mistral-vibe==3.2.9 vibe` in a directory containing a clone of
   this repository (sign-in required for a session).
2. Point Vibe at the plugin: add `plugins/yt-md/` as a plugin path (or run
   `/vibe:import` against the clone).
3. Ask Vibe to list its active plugins/skills — `yt-md` and `vitools-meta`
   must appear with their skills (`yt-md`, `roblox-video-miner`,
   `create-vitool`, `sync-adapters`, `validate-vitool`).
4. Ask for the `yt_md` tool namespace (slug with underscores, correction 1) —
   `yt_transcribe`, `yt_metadata`, `yt_doctor` must be listed.
5. Call `yt_doctor` once — it must answer (exit-0 report), proving the bundled
   MCP server launched through the plugin.

## Cursor (no automated client available)

1. Copy `plugins/yt-md/` into `<cursor-config>/plugins/local/yt-md/`
   (Free/Pro local path) or open the one-click deeplink from
   `adapters/configs/cursor-deeplinks.md`.
2. Open Cursor's MCP settings — the `yt-md` server must appear (approval
   prompts are prefixed `plugin-<plugin>-<server>`).
3. Open the skill picker — `yt-md` and `roblox-video-miner` must be listed
   under the plugin.
4. Invoke one MCP tool (e.g. `yt_doctor`) — it must return a structured
   report, proving the server launched from the plugin's `.mcp.json`.
5. Remove: delete `<cursor-config>/plugins/local/yt-md/`.

## Google Antigravity (no automated client available)

1. Place `plugins/yt-md/` in `.agents/plugins/yt-md/` (workspace) or
   `<antigravity-config>/plugins/yt-md/` (global).
2. Run `agy plugin validate plugins/yt-md` — fail only on ERRORS and on
   warnings outside the commented allow-list (correction 8: `--strict` is not
   a hard gate; multi-harness folders legitimately warn, e.g. an ignored
   `.mcp.json`).
3. Confirm Antigravity reads `.antigravity-plugin/plugin.json` first and lists
   the plugin's skills.
4. Invoke one bundled tool — names are prefixed `<plugin>_<tool>`; the call
   must return, proving `mcp_config.json` launched the server within
   `timeoutSeconds = max(startup, timeout)` (correction 8).
5. Remove: delete the plugin folder.

---

Record the date, client version, and outcome of each manual run in the release
notes; a manual check that was not run is reported as "not verified", never as
passed.
