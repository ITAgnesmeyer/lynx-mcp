# lynx-mcp

MCP server (Model Context Protocol, **stdio**) that exposes the local
`lynx-control/1` API of a running [LYNX-SHARE](https://github.com/Ka1-S/LYNX-SHARE)
instance as tools for language models/agents — secure, context-frugal, and
undo-friendly.

> Deutsch: [README_de.md](README_de.md)

The server **does not bind its own network listener**: it opens no port and
connects only as a TCP client to `127.0.0.1` on the loopback port opened by
LYNX. The access token stays inside the server process and never appears in
any tool output, log, or schema. The discovery file is accepted only as a
private, non-symlink regular file (owner-only DACL, like the reference
client). Details in [PLAN.md](PLAN.md).

## Prerequisites

- Python ≥ 3.10 or [`uv`](https://docs.astral.sh/uv/)
- A running LYNX instance with Remote Control enabled
  (*Settings → General → Remote control*, default: **off**; alternatively
  `LYNX_CONTROL_ENABLED=1` for a single run)
- Discovery file at `%APPDATA%\LYNX\control\connection.json`
  (overridable via `--discovery` / env `LYNX_CONTROL_DISCOVERY`)

## Running via uv/uvx (intended path)

The package name (`lynx-mcp`) matches the console script, so the usual uv
launch paths work:

```console
uv run --directory D:\github\LYNX-MCP lynx-mcp   # from the checkout: latest source
uv run lynx-mcp --help                           # inside the repo
uv tool install D:\github\LYNX-MCP && lynx-mcp   # permanently installed
uvx --from D:\github\LYNX-MCP lynx-mcp           # cached wheel: only as fresh as
                                                 # its version -- see note below
```

Once published to PyPI, `uvx lynx-mcp` is enough. **Note on `uvx --from <dir>`:**
uv caches the built wheel keyed by name + version, so from a checkout whose
`pyproject.toml` version was not bumped it can keep serving a stale build --
bump the version with every release or start the checkout with `uv run
--directory` (the configuration example below does the latter).

### MCP client configuration (example)

```json
{
  "mcpServers": {
    "lynx": {
      "command": "uv",
      "args": ["run", "--directory", "<PATH TO THIS REPO>", "lynx-mcp"],
      "env": {
        "LYNX_CONTROL_DISCOVERY": "%APPDATA%\\LYNX\\control\\connection.json",
        "LYNX_MCP_OUT_DIR": "%LOCALAPPDATA%\\lynx-mcp\\out"
      }
    }
  }
}
```

(`--from` is no longer needed once the package is installable from PyPI; all
environment variables are optional — see the Test Host section for defaults.
`LYNX_MCP_ALLOW_HOST: "1"` is deliberately **not** in the defaults — it opts
the server into starting/stopping LYNX via `lynx_host`.)

### Skill for agents (optional)

[`skills/lynx-remote-control/SKILL.md`](skills/lynx-remote-control/SKILL.md)
is the workflow skill for that file set (OpenCode/Claude Code format), written in
English so any model can act on it: the choreography of all 37 tools in tables,
an error vocabulary, ten worked recipes and a troubleshooting section. MCP
clients without skill support don't need it — the rules are also in the tool
descriptions.

## Development / classic installation

```console
pip install -e .
python -m lynx_mcp --help
python -m lynx_mcp probe     # connection test against a running instance
python -m lynx_mcp serve     # MCP server over stdio (default)
```

## Test host (start/stop LYNX)

For development and smoke tests, you can start LYNX with Remote Control
enabled via the environment variable `LYNX_CONTROL_ENABLED=1`:

```console
uv run python -m lynx_mcp.testhost start     # detached run, remote control on,
                                             # waits for the discovery file
uv run python -m lynx_mcp.testhost start --demo   # + developer automation mode
uv run python -m lynx_mcp.testhost status    # instance, exe, and discovery state
uv run python -m lynx_mcp.testhost stop      # only the instance started by testhost
```

- **No hardcoded paths:** `LYNX.exe` is set via env `LYNX_EXE` (or `--exe`);
  without one, testhost only searches the usual install locations
  (`%LOCALAPPDATA%\Programs\LYNX`, `%ProgramFiles%\LYNX`). For a **portable**
  installation (non-standard location), `setx LYNX_EXE "D:\path\to\LYNX.exe"`
  suffices. A project file can optionally be passed with `--project` (`--projekt` still works).
- `--demo` starts `LYNX.exe --demo` (developer automation mode, see the LYNX
  docs `DEMO_MODE.md`): the API gains 29 ops — `file.save`, `ui.open`,
  `file.export`, `mixer.route`, the whole `ui.*` view machine; mapped are
  `lynx_save`, `lynx_project_open`, `lynx_mixer_route`, `lynx_ui_action` (the
  458 key-map actions, catalogue in `skills/lynx-remote-control/ACTIONS.md`)
  and the live export path. Without it those tools answer `demo_mode`.
  `status` shows whether the instance runs with `--demo`.
- Snapshots (`lynx_snapshot`) and export working files land in `out/` inside a
  source checkout, otherwise in `%LOCALAPPDATA%\lynx-mcp\out` — freely
  selectable via env `LYNX_MCP_OUT_DIR`; more important as the agent's tool:
  both tools take an explicit `out_dir` (absolute) so path policies apply to
  the parameter rather than a hidden default.
- `stop` terminates only instances that testhost started itself
  (PID state file + image-name check against PID reuse).
- Stale discovery files (LYNX exited without cleanup) are detected by
  `start`/`status`/`probe` via the dead listener PID.
- **Host control as a tool:** set `LYNX_MCP_ALLOW_HOST=1` in the MCP server's
  env and `lynx_host(action="start"|"stop"|"status")` runs the three verbs of
  this CLI in-process — start never launches a second LYNX (live foreign
  instances answer `foreign_running`), stop only ever terminates the instance
  testhost itself started. Without the env the tool answers `host_disabled`
  and the CLI path stays the only way in.

## CLI

```
lynx-mcp [--discovery PATH] {serve, probe}

  serve   Start the MCP server over stdio (default)
  probe   Test discovery + connection once (no MCP server)
```

The test host has its own CLI: `python -m lynx_mcp.testhost {start,stop,status}`.

## Tools (full remote-control surface)

All 29 ops of build `0.1.31.1` are covered by 29 MCP tools (live verified,
most recently on build `0.1.34`); two more do local file work without an op:
`lynx_export` (headless export via LYNX.exe, cleanly derivable from the API)
and `lynx_project_create` (new native `.lynx` projects, see below). Four more
use LYNX's `--demo` automation mode (29 extra ops, 58 total), and one runs the
test host itself (opt-in via env `LYNX_MCP_ALLOW_HOST=1`):

| Area | Tools |
| --- | --- |
| Observing | `lynx_describe` · `lynx_status` · `lynx_session` · `lynx_changes` · `lynx_device_state` |
| Reading | `lynx_read` (scope `summary`/`pattern_notes`/`playlist`/`session`) · `lynx_snapshot` (JSON on disk, `out_dir` parameter) · `lynx_catalog` (instruments/effects) · `lynx_plugin_inspect` · `lynx_position` (edit cursor in ticks + bar) |
| Document | `lynx_patch` (JSON Patch, 1–128 ops = 1 undo) |
| Typed writes | `lynx_tempo_set` · `lynx_pattern_create` / `_clone` / `_set` · `lynx_notes_replace` · `lynx_channel_create` / `_set` · `lynx_mixer_set` · `lynx_instrument_replace` · `lynx_effect_load` / `_remove` · `lynx_plugin_parameters` · `lynx_playlist_edit` · `lynx_playlist_split` · `lynx_track_names` · `lynx_playlist_group` · `lynx_markers` (list/add/move/remove, ticks or seconds) |
| Transport/history | `lynx_transport` (play/stop) · `lynx_history` (undo/redo) |
| Export | `lynx_export` (audio render: wav/flac/ogg/mp3/aif/m4a; `start_ticks`/`end_ticks` as range, `out_dir`/`filename` as target) |
| Project files | `lynx_project_create` (new native `.lynx`: empty, or one audio track per `wav`/`aif`/`flac`; no connection needed) |
| Demo mode (`--demo`) | `lynx_save` (save/Save-as, no Ctrl+S) · `lynx_project_open` (open a project, guarded) · `lynx_mixer_route` (route/sidechain between Mixer strips) · `lynx_ui_action` (run one of the 458 key-map actions, catalogue in ACTIONS.md) |
| Host control (`LYNX_MCP_ALLOW_HOST=1`) | `lynx_host` (start/stop/status of the testhost instance: `project` opened at startup, `demo` flag, never a second LYNX, stop only its own instance) |

The server sets the fence triple (`expectedProjectId`/`expectedEpoch`/
`expectedRevision`) **itself** from the most recently observed read — write
tools never need it as an argument, and no write goes out without a prior read
(guard error `stale_fence`).

### Audio export (`lynx_export`)

The remote-control API itself has no export ops — but LYNX.exe ships a
windowless export mode (`LYNX.exe --export <in> <out>`). `lynx_export` chains
the two safely (with a `--demo` instance and no range/`sample_rate` override it
instead renders **live** in the running app through `file.export` — same
formats, no second process, and LYNX's 5 s answer watchdog is awaited by
watching the output file):

1. **Full read** of the running session (`project.read`, requires stopped
   playback) → native project JSON (`.lynx`) in the working folder,
2. **a new LYNX process** renders WAV (24-bit), FLAC, OGG, MP3 (320 kbit/s),
   AIFF, or M4A/AAC from it — the running instance is untouched (the export
   branch leaves LYNX's `initialise` before the remote-control listener starts),
3. **Report parsing**: `result`/`peak`/`song_seconds` from the `.txt` written
   by LYNX end up structured in the response.

The path to `LYNX.exe` is required (env `LYNX_EXE`, otherwise install-location
search — same as the test host). A silent render counts as an error
(`silent: true` with a reason) — the file still exists in that case. A timeout
kills the export process and reports `uncertain` (file partially written), so
do not blindly retry.

**Target as parameter:** `lynx_export` and `lynx_snapshot` take an explicit
`out_dir` (absolute, `~` allowed), and `lynx_export` additionally takes a
`filename` (bare name without path/extension) — without one, the default
folder applies (env `LYNX_MCP_OUT_DIR` > `out/` in the repo >
`%LOCALAPPDATA%\lynx-mcp\out`). Hardcoded targets are deliberately not a
one-way street: agent policies that allow or forbid write paths apply to the
parameter — not to a hidden default. Working files (snapshot `.lynx`, render
report) always stay in the working folder; only the finished audio ends up in
the target folder.

**Range export:** LYNX' selection (loop region) is unreachable in headless
export — so `lynx_export` trims the requested range in the snapshot:
`start_ticks`/`end_ticks` (PPQ 960, 1 bar of 4/4 = 3840) shorten playlist
clips, arrangements, and automation points of the written `.lynx`; the running
instance and its selection are untouched (`end_ticks` open = to song end;
empty range → `empty_range` without an export process).

**Getting audio in does not work via the API**: new sample/asset paths are
blocked allowlist-side in `project.edit` ("cannot introduce new sample/zone
paths") — imports remain reserved for the UI; afterwards the agent places
audio clips freely via `lynx_playlist_edit`.

**Track names:** a Playlist row has its own patchable name field
(`playlistTracks [index, name, muted]`); while that field is empty the row shows
the name of the mixer track it is linked to. `lynx_track_names` sets **both** and
takes away the research behind that: without arguments every row is named after
the file of its first audio clip (without extension) or the pattern of its first
pattern clip; `names=[...]` sets names per row directly, `dry_run=true` shows
the plan. The read-before-write, the row→mixer mapping and the atomic
`project.edit` (one undo step) all happen inside the tool.

**Grouping:** `lynx_playlist_group(tracks=[1,2,3], name="Drums")` builds LYNX's
own group-bus layout in one call — a new header row linked to the first free
mixer insert (named like the folder, so it works as the bus), the selected rows
beneath it, their clips and names travelling along, the children routed
post-fader through the bus (`toMaster=false`, first send `[bus, 1.0]`).
`ungroup=<header row>` reverses it: the header disappears, the children return
to the Master. Both directions are one `project.edit` = one undo, and every
guard (unknown row, row already in a folder, folder cut in half, foreign
routing, no free insert, running transport) answers **before** anything is
written.

### New projects (`lynx_project_create`)

The protocol also has no `project.new` — but LYNX opens hand-written native
project files (`lynx-json/1`, the format `lynx_snapshot`/`lynx_export` reveal)
and repairs hand-written audio clips on load. `lynx_project_create` writes
exactly that: an empty project, or **one audio track per file** in
`audio_files` — an `audioClip` channel plus a playlist clip at tick 0 whose
length comes from the file header at the project tempo (PPQ 960; header
parsers for WAV/AIFF/FLAC, no decoder). The samples are referenced by
absolute path and **streamed in place, never copied**. `filename` is a plain
stem (max 96 characters), `out_dir` (absolute, `~` allowed) defaults to the
work folder; an existing file answers `exists` unless `overwrite=true`.
Opening the result means (re)starting LYNX with the file — the server never
launches LYNX itself, the test host CLI offers `start --project` for that.

## Status

Early-stage project following the milestones in [PLAN.md](PLAN.md) (M0–M7):
all milestones are done — M0–M5 and M7 live-verified against a running
instance (the write ride is repeatable via `tests/live_ride.py`), M6 covers
hardening/docs and is complete apart from the optional upstream PR. Open
items: see PLAN.md §5.

## License

MIT ([LICENSE](LICENSE)). The licenses of included third-party components —
including the note on LYNX SHARE (AGPL-3.0, not included, remote API use
only) — are in [THIRD_PARTY.md](THIRD_PARTY.md).
