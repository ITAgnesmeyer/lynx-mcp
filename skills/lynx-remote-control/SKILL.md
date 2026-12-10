---
name: lynx-remote-control
description: >
  Working guide for the lynx-mcp tool set (lynx_*), which drives a running
  LYNX-SHARE instance over the lynx-control/1 protocol. WHEN: read or change a
  LYNX project, edit patterns/notes/mixer/playlist, set tempo or transport,
  undo/redo, render audio, "play that back", "make pattern X ...".
---

# Operating LYNX Remote Control

`lynx-mcp` is an MCP server (stdio) that mirrors the local TCP API of a **running**
LYNX-SHARE instance (protocol `lynx-control/1`). It does not install LYNX, and it
does not belong to LYNX; it only starts or stops an instance through the opt-in
`lynx_host` (env `LYNX_MCP_ALLOW_HOST=1`).

Every protocol rule is already stated in the individual tool descriptions. This
skill supplies what no single tool can: the **choreography across tools** -- which
call has to precede which, and how to react to each error.

## Before the first tool call

Remote Control is **off by default** in LYNX and must be switched on once in the
GUI: *Settings -> General -> Remote control*. LYNX then writes a discovery file at
`%APPDATA%\LYNX\control\connection.json` holding protocol, port, pid and an API
token.

- The token never passes through this server: no response, log or schema carries
  it. LYNX does not log it either.
- The file is re-read on every request, so a restarted instance is picked up
  automatically.
- Other location: `lynx-mcp --discovery <path>` or env `LYNX_CONTROL_DISCOVERY`.
- `lynx-mcp probe` (a CLI command, not a tool) checks discovery, handshake and op
  list once and prints which ops the build supports.

## Golden rules

1. **Read first, then write.** Every write needs a fresh project state --
   `lynx_status` (cheapest) or `lynx_read scope=summary`. The server fills the
   fence triple (`projectId` / `controlEpoch` / `revision`) into write requests
   itself. Never invent `expected*` arguments, and never send them to read ops --
   LYNX rejects unknown fields there.
2. **One accepted write = exactly one native undo step.** There is no automatic
   rollback; to step back use `lynx_history action=undo`. A `lynx_patch` with many
   operations is still **one** undo step.
3. **`changed`** -- the project moved since your read (possibly by the human at
   the GUI). Re-read, then re-plan. Do not simply resend the call.
4. **`uncertain: true`** -- the connection broke after the request may already
   have been applied. **Never repeat it automatically**; read the state first.
5. **Writes need stopped playback** -- `lynx_transport action=stop` first. The
   full read behind `lynx_read scope=summary`, `lynx_snapshot`, `lynx_export` and
   `lynx_device_state` needs it stopped as well. `play` goes through the same
   write path and therefore also needs a fresh fence; `stop` deliberately works
   with a stale fence and aborts recording.
6. **Indices are volatile.** Channel, mixer, pattern and effect indices describe
   the state of the last read. After any structural change (create channel or
   pattern, load an effect) re-read with `lynx_session` before using indices.
7. **Replies are capped** at roughly 200 KiB. A large answer comes back as
   `{"truncated": true, ...}` -- then read to disk (`lynx_snapshot`) or paginate.

## Tool map (37 tools)

### Observe -- no side effects

| Tool | Gives you |
|---|---|
| `lynx_describe()` | Ops, capabilities and limits of this build -- the authoritative answer whenever another tool says `unsupported op` -- **plus `documentShapes`**, the verified field shapes of the project JSON (what a `lynx_patch` value must look like to survive LYNX' round-trip check), so planning needs no source access. Also answers with a friendly `not_running` when LYNX is closed -- shapes included. |
| `lynx_status()` | Identity, revision, tempo, meter, transport, position, counts. Cheapest way to refresh the fence. |
| `lynx_position()` | The edit cursor: `positionTicks` plus `bar` (bar 1.1 = tick 0) -- the anchor for `lynx_playlist_split()`. A status read, so it also refreshes the fence. |
| `lynx_session()` | Bounded overview: project name/path, channels, mixer, patterns, playlist clips, transport, `canUndo`/`canRedo`. Far cheaper than a full read; the entries supply the index values for the `.set` tools. |
| `lynx_changes(from_revision?, limit?)` | Polling feed of revision changes, max 128. No push subscription. `gap: true` means changes fell out of the buffer -- the fence is marked stale, do a full read. Without `from_revision` a known state is required (`stale_fence` otherwise). |
| `lynx_device_state()` | `deviceStateHash` over channel/mixer/nested device state. Vendor GUIs can change opaque state **without** a revision bump, so check it besides the revision. Requires stopped playback/recording. |

### Read

| Tool | Gives you |
|---|---|
| `lynx_read(scope="summary", pattern_index?, pattern_id?, offset?, limit?)` | `summary` (default): an internal full read returning a digest **plus** the fence memory for writes. `pattern_notes`: paginated note rows. `playlist`: clips/tracks of the arrangement. `session`: the cheap overview again. Raw full JSON pages deliberately go only to disk via `lynx_snapshot`. |
| `lynx_snapshot(max_pages=2048, out_dir?)` | The whole project JSON **written to disk** instead of into the context; returns path, `documentHash` and fence. This is the base for large `lynx_patch` plans. Requires stopped playback; snapshot max 64 MiB, 4 snapshots retained. `out_dir` must be absolute (`~` is expanded) so path policies can govern it. |
| `lynx_catalog(kind, offset=0, limit?)` | Instruments (`kind="instruments"`) or effects (`kind="effects"`) -- anything else gives `invalid`. IDs are opaque strings (`lynx:gen:Kick`, `native:0`, `plugin:VST-...`) and are passed to `lynx_channel_create`, `lynx_instrument_replace`, `lynx_effect_load`. Paginated by `offset`, `count` = total. |
| `lynx_plugin_inspect(target?)` | Without `target`: all devices. With `target` (`{kind:'instrument', channelIndex}` or `{kind:'effect', mixerIndex, effectIndex}`): the parameters one by one. Values are **normalised 0..1**; `displayValue`/`label` give the native units. The `target` structure returned is exactly what `lynx_plugin_parameters` expects. |

### Write -- all of them need a fresh fence and stopped playback

| Tool | Contract |
|---|---|
| `lynx_tempo_set(bpm)` | Song tempo in BPM (`tempo.set`). Setting the same value is a no-op **without** an undo step. |
| `lynx_patch(patch)` | Atomic change via JSON Patch (RFC 6902), **1-128 operations = one undo**. Allowed ops: `test`, `add`, `replace`, `remove`; paths are JSON pointers. `snapshotId`/`documentHash` come from the last full read, so run `lynx_read scope=summary` or `lynx_snapshot` first. Arrays and references are literal -- carry dependent indices inside the same transaction; for structural actions prefer the typed tools. Assets, paths and plugin states are read-only (allowlist). Field shapes: `lynx_describe()`. When LYNX' round-trip check refuses the edit, the reply carries `current` -- the values at your patched paths as the project holds them now. Always read again after success. |
| `lynx_pattern_create(index?, name?, length_ticks?)` | New pattern appended or inserted at `index` 0..count. `name` defaults to "Pattern N", `lengthTicks` 0 = follows the notes. The reply carries `index`, `patternId`, `name`, `lengthTicks`, `patternCount` -- the values the follow-up tools need. |
| `lynx_pattern_clone(index, name?)` | Copy **directly after** the original. Notes, expression, events, markers, loops and colour are preserved; the copy gets a new pattern ID. The original must exist (index from `lynx_session`). |
| `lynx_pattern_set(index, name?, length_ticks?)` | Rename and/or set the length. `lengthTicks` = 0 (follows the notes) or a whole multiple of bars (`barTicks` from `lynx_status` times 1..999). A no-op creates no undo. **Deleting patterns is not a typed op** -- use `lynx_patch`. |
| `lynx_notes_replace(pattern_index?, pattern_id?, notes)` | Replaces **all** notes of a pattern (`pattern.replace_notes`). Read every note page to the end first with `lynx_read scope=pattern_notes` and carry over **all 18 fields** (including `expression` and `chanceOne`), otherwise the MPE curves are lost. `expression` = `{pitch/timbre/pressure: [[tick, value], ...]}` with all three lanes required (empty array = none). Empty `notes` gives `invalid`; more than 2000 notes gives `error: limit` -- plan that with `lynx_patch`. |
| `lynx_channel_create(instrument_id, name?, mixer_index?)` | New channel with an instrument from `lynx_catalog("instruments")`; the name defaults to the instrument, `mixer_index` picks the slot. Returns `channelIndex` + `mixerIndex` -- the basis for all parameter access. |
| `lynx_channel_set(index, name?, volume?, pan?, muted?)` | At least one control, otherwise `invalid`; omitted values stay. **No solo here** (mixer only). `volume` 0..~1.26, `pan` -1..1, normalised. |
| `lynx_mixer_set(index, volume?, pan?, muted?, solo?)` | Controls one mixer track; `index` from `lynx_session` (0 = master). At least one control. |
| `lynx_instrument_replace(channel_index, instrument_id)` | Swaps the instrument for a fresh instance. The opaque state of the old device is deliberately lost. |
| `lynx_effect_load(mixer_index, effect_id, effect_index?)` | `effect_id` from `lynx_catalog("effects")`; `effect_index` = position in the chain, appended when omitted. |
| `lynx_effect_remove(mixer_index, effect_index)` | Removes one effect from the chain of a mixer track; both indices from `lynx_session`. |
| `lynx_plugin_parameters(target, parameters)` | Sets device parameters, **1-64 per call**. `target` exactly as `lynx_plugin_inspect` returned it. `parameters` = `[{index, value, expectedValue?}]` with `value` **normalised 0..1**; `expectedValue` (from `plugin.inspect`) guards against stale vendor values. Native instruments are excluded -- hosted devices and mixer effects only. `changed` in the reply = number of parameters set. |
| `lynx_playlist_edit(edits)` | Edits the arrangement, **1-128 edits**. Each edit carries an `action`: `add` (kind `pattern` \| `audio` \| `automation`, plus `pattern`/`channel`/`automation` with `track`/`start`, optional `length`, `offset`, `offsetFraction`, `gain`, `pan`, `muted`, `fadeIn`, `fadeOut`, `reversed`, `pitch`, `stretch`; a `clipId` is assigned), `update` (`clipId` + fields), `duplicate` (`clipId`), `remove` (`clipId`). Content-locked rows need `lynx_patch` with `lockedToContent=false` **first**, then the edit. Clip IDs come from `lynx_read scope=playlist`. |
| `lynx_playlist_split(tick?)` | Splits **every clip the position cuts through** (start < tick < end) into a left and right half that keep all copyable fields (gain, pan, pitch, stretch, reversed, muted, offsetFraction; sample offset moves on the right half) in **one playlist.edit = one undo**. `tick`: omitted = edit cursor (like Ctrl+L in the GUI), `int` = ticks, `float` = bar (5.1 → tick 4·barTicks). Audio cuts zero the fades on the cut sides exactly like LYNX' `splitClip`. Clips that only touch the position and empty rows are untouched (reply `changed: false`). Guards answer before the write: `busy` (transport running), `invalid` for crossfades/envelopes/grooves on a crossing clip (playlist.edit cannot copy those -- GUI job) and for >64 crossing clips. Reply: `split`, `cutTick`, `cutBar`, `createdClipIds`, `revision`. |
| `lynx_track_names(names?, dry_run?)` | Names the Playlist rows in **one atomic project.edit = one undo**. A row has its own patchable name field (`playlistTracks`); while it is empty the linked mixer track's name shows through -- the tool sets **both**, no research needed. Without `names`: each row takes the first audio clip's file name (extension stripped) or the first pattern clip's pattern name; with `names`: entry *i* renames row *i*, `null` leaves it. Rows beyond the last real row appear in `skipped`. The read-before-write happens inside; `dry_run=true` returns the plan without writing. Reply: `applied[]`, `skipped[]`, `revision`. |
| `lynx_playlist_group(tracks?, name?, ungroup?)` | Folder + mixer bus in **one atomic project.edit = one undo**, exactly LYNX' own group layout. `tracks=[rows]` inserts a header row at the lowest selected row, links it to the **first free mixer insert** (renamed `name`, default "Group") and marks the children (`playlistTrackGroups [row,1,0]`); their clips and row names travel along, and their strips go `toMaster=false` with first send `[bus, 1.0]` (post-fader). `ungroup=<header row>` removes that folder -- header gone, children back to the Master. Exactly one of `tracks`/`ungroup`. Guards answer before the write: unknown row, row already grouped, selection cutting a folder in half, `playlistTrackNest` present, child already on another bus, no free insert (`no_free_insert`), playback running (`busy`). Reply: `header`, `bus`, `folder`, `moved[{from,to}]`, `revision`. |
| `lynx_markers(action?, tick?, seconds?, name?, index?, arrangement?)` | Time markers in **one typed call**: `list` (no write) \| `add` \| `move` \| `remove`, as ONE `project.edit` = ONE undo. The server builds the native `arrangements[i].markers` rows `[tick, name, num, denom]`, keeps them sorted by tick and remaps `markerNotes` indices -- no shape knowledge needed. Position as `tick` **or `seconds`** (converted with bpm × ppq -- use it for onsets you measured in audio). `add` names the marker "1", "2", ... unless `name`; `move`/`remove` take `index`. Key/Scale markers are listed but never edited (`invalid`). Reply: `markers [{index, tick, seconds, bar, beat, name}]`, `revision`. |

### Transport, history, render

| Tool | Contract |
|---|---|
| `lynx_transport(action)` | `play` \| `stop` (anything else = `invalid`). `play` uses the current song/pattern mode. `stop` also works with a stale fence and aborts recording. |
| `lynx_history(action, expected_device_state_hash?)` | `undo` \| `redo`, native only -- no selective per-client reverting. Requires ownership of the topmost step; foreign UI steps belong to the user, so check `canUndo`/`canRedo` in `lynx_session` first. `expectedDeviceStateHash` (from `lynx_device_state`) guards against restoring after unrelated opaque device changes. |
| `lynx_export(format="wav", sample_rate?, timeout_s=120, start_ticks?, end_ticks?, out_dir?, filename?)` | Renders offline: full read -> native `.lynx` in the work folder -> a **separate windowless** `LYNX.exe --export` process. With `--demo` and no range/`sample_rate` override it instead renders **live** in the running instance (`file.export`, reply `path: "live"`, `peakDb` in the answer; the 5 s watchdog is awaited by watching the output file). The running instance stays untouched in the offline chain (its export branch leaves LYNX before the listener starts); either way only the read needs stopped playback. Formats `wav`/`flac`/`aif` at 24 bit, `mp3` at 320 kbit/s, `m4a` as AAC 192 kbit/s, plus `ogg`. `sample_rate` (8000..384000) applies to wav only. `start_ticks`/`end_ticks` are **PPQ 960** (one 4/4 bar = 3840) and cut the snapshot (playlist clips, arrangements, automation points, without edge interpolation) -- the instance and its selection stay as they were; without `end_ticks` it renders to the end of the song. An empty range answers `empty_range` without starting a process. Timeout answers `timeout` with `uncertain: true`. A silent render counts as an error (`silent: true`) although the file exists. `out_dir` (absolute, `~` allowed) receives the audio only; work files and the render report stay in the work folder. `filename` must be a plain stem without path or extension (max 96 characters). LYNX.exe comes from env `LYNX_EXE`, otherwise the installation search -- missing: `no_exe`. |

### Files (no op, no connection)

| Tool | Contract |
|---|---|
| `lynx_project_create(out_dir?, filename?, audio_files?, bpm=120, beats_per_bar=4, overwrite=false)` | Writes a **new native `.lynx` file** (lynx-json/1) -- the protocol has no `project.new` and no asset import, but LYNX opens hand-written projects and repairs their audio clips on load. Without `audio_files` an empty project; otherwise one `audioClip` channel + one audio playlist track per file, clip at tick 0 with the length measured from the file header (`wav`/`aif(f)`/`flac` measurable, mp3/ogg/... answer `invalid`). The files are **streamed in place, never copied** -- they must stay where they are. `out_dir` (absolute, `~` allowed) defaults to the work folder, `filename` is a plain stem -> `<file>.lynx`; an existing file answers `exists` unless `overwrite=true` (it replaces the whole project, never edits in place). Nothing launches -- to open it, LYNX restarts with the file (the testhost CLI has `--project`). Reply: `file`, `project`, `tracks`, `bpm`, `clips[]`. |

### Demo mode -- only when LYNX runs with `--demo`

Developer automation mode (LYNX docs `DEMO_MODE.md`): the API gains 29 more
ops -- view, file, routing and the whole action machine. `lynx_describe()`
lists them when present; without `--demo` the tools below answer `demo_mode`.

| Tool | Contract |
|---|---|
| `lynx_save(path?, new_version=false, overwrite=false)` | Saves the project through `file.save` -- no dialog, no Ctrl+S. Without `path` it writes the project's own file (untitled: `path` required); with `path` it is a Save-as (absolute `.lynx`; an existing other file needs `overwrite=true`). `new_version` = File > Save new version. Persists, changes nothing: revision/undo untouched; `modified: false` in the reply confirms the disk matches. |
| `lynx_project_open(path, discard_unsaved=false, timeout_s=120)` | Opens a project through `ui.open` (`.lynx` and the import formats `.flp`/`.als`/`.flm`/`.dawproject`/`.band`/`.blx`). LYNX never asks the open project, so the tool **refuses while changes are unsaved** (`unsaved_changes`) unless `discard_unsaved=true`. The fence is refreshed from the opened project; a long load that outlives LYNX's 5 s watchdog is awaited, not re-sent. |
| `lynx_mixer_route(from_index, to_index, kind="route", level?)` | Routes one Mixer strip to another in **one undo step** (`mixer.route`): `route`/`routeOnly`/`sidechain`/`sidechainOnly`, 0 = Master (sidechains need an insert as target), `level` 0..1.25 linear for the route kinds. Loop routes are refused by LYNX. Reply carries the from track's sends. |
| `lynx_ui_action(id)` | Runs one of LYNX's **458 key-map actions** (`ui.action`), exactly as its shortcut key does. Pick the id from **`ACTIONS.md` in this skill folder** -- the full catalogue with what each action does, its panel context and its default key; do not invent ids. LYNX's `No action ran` answer means panel/focus/layout did not fit the action -- fix the state (a `panel.*` action first) or leave it to the user. Every run ages the fence: read again before writing. `file.exit` is refused (lynx_host owns the process); prefer the typed tools and the save/open/export trio over `file.*`. |

### Host control -- only with env `LYNX_MCP_ALLOW_HOST=1`

| Tool | Contract |
|---|---|
| `lynx_host(action="status", exe?, project?, demo=false, force=false, timeout_s=30)` | Runs the testhost CLI in-process. `status`: own instance, exe, discovery (pure read). `start`: launches LYNX detached with Remote Control forced -- `already_running` for your own instance, `foreign_running` for a live LYNX you did not start (never a second one); `demo=true` adds `--demo` (the demo tools need it), `project` (absolute `.lynx`) opens at startup. `stop`: terminates **only** the instance testhost started (never a user-opened LYNX); `force=true` cuts hard, a stuck dialog answers `terminated: false` -- then say so, do not repeat. Without the env every action answers `host_disabled` and the CLI (`python -m lynx_mcp.testhost ...`) is the only way in. |

## Error vocabulary

Tools answer with plain JSON and treat an `"error"` key as the failure signal.

| `error` | Meaning | What you do |
|---|---|---|
| `not_running` | No usable discovery file (LYNX closed, or Remote Control off). | Ask the user to start LYNX and enable Remote Control; with host control enabled (`LYNX_MCP_ALLOW_HOST=1`) `lynx_host(action="start")` is the single-call way. |
| `stale_fence` | The state was never read or is no longer valid. | `lynx_status` or `lynx_read scope=summary`, then re-plan. |
| `changed` | The project moved since your read. | Refresh and re-plan -- do not resend blindly. |
| `uncertain: true` | Result unknown. | **Neither write again nor roll back.** Read, then decide. |
| `no_snapshot` | A full read is missing for this call. | `lynx_read scope=summary` or `lynx_snapshot`, then retry. |
| `invalid` | Argument rejected locally, nothing was transmitted. | Fix the argument -- `detail` names the limit -- then repeat. |
| `unsupported` | This build lacks the op. | `lynx_describe()`; fall back to `lynx_patch`. |
| `demo_mode` | The op needs LYNX's `--demo` automation mode (save/open/route/action tools, live export). | Ask for a demo-mode start (`testhost start --demo`, or `lynx_host(action="start", demo=true)` where enabled) or fall back: the user's Ctrl+S, File > Open, or the offline export chain. |
| `host_disabled` | `lynx_host` is off (env `LYNX_MCP_ALLOW_HOST` not set on the server). | Use the CLI path (`python -m lynx_mcp.testhost ...`) or ask the user to enable it in the MCP config. |
| `busy` | LYNX is busy (playback or recording). | `lynx_transport action=stop`, or wait. |
| `protocol` | Wire or framing fault. | Re-read; if it persists, stop and report to the user. |
| `truncated: true` | Reply exceeded the size cap. | `lynx_snapshot` to disk, or paginate with `offset`/`limit`. |

## Recipe 1 -- a small change

"Make channel 2 quieter and set the tempo to 140":

```
lynx_session                      # current indices and state
lynx_transport action=stop        # only if it is playing
lynx_mixer_set(index=2, volume=0.6)
lynx_tempo_set(bpm=140)
lynx_status                       # read the new revision back
```

Two accepted writes are two undo steps -- mention that in your reply.

## Recipe 2 -- re-write a pattern safely

```
lynx_status                                   # barTicks, meter, revision
lynx_read scope=pattern_notes pattern_index=0 offset=0 limit=500
                                              # ... keep reading until the end
lynx_notes_replace(pattern_index=0, notes=[...])   # every row, all 18 fields
lynx_read scope=pattern_notes pattern_index=0      # verify
```

Leaving optional fields out (`expression`, `chanceOne`, ...) silently destroys MPE
curves. Copy everything you read, or work with `lynx_patch` instead.

## Recipe 3 -- structural work from a snapshot

```
lynx_transport action=stop
lynx_snapshot                                # path + documentHash + fence
lynx_patch patch=[{"op": "replace", "path": "/patterns/1/name", "value": "Intro"}]
lynx_read scope=summary                      # re-establish the fence
```

After a structural change every index in the context is stale -- `lynx_session`
before the next write. Prefer the typed tools for structure; `lynx_patch` is for
bulk and dependent edits inside one transaction.

## Recipe 4 -- audition a stretch

```
lynx_read scope=summary
lynx_patch patch=[...]                       # e.g. renamed pattern
lynx_transport action=play
# ... a while later
lynx_transport action=stop
lynx_status
```

Cheap reads (`lynx_status`, `lynx_session`, `lynx_changes`) work during
playback; writes and the full read behind them require it stopped.

## Recipe 5 -- render a delivery

```
lynx_transport action=stop
lynx_status                                  # revision, for your own records
lynx_export format="wav" start_ticks=0 end_ticks=19200 \
            out_dir="D:\\music\\project" filename="preview"
```

`end_ticks=19200` is five 4/4 bars at PPQ 960. `out_dir` is the folder your path
policy can govern; the name is a plain stem. A `timeout` reply carries
`uncertain: true` -- check the file size and `lynx_status` instead of repeating.

## Recipe 6 -- undo or redo

```
lynx_session                                 # canUndo / canRedo
lynx_device_state                            # current deviceStateHash
lynx_history action=undo expected_device_state_hash="..."
lynx_status                                  # the revision moved
```

If `canUndo` is false or the topmost step belongs to the GUI user, do nothing and
say so -- the user's edits remain theirs.

## Recipe 7 -- a new project from audio files

"Create a LYNX project with these stems, each on its own track":

```
lynx_project_create out_dir="D:\\musik\\band" filename="live" \
    audio_files=["D:\\musik\\band\\Audio Files\\bass.wav", "..."] bpm=130
```

No connection needed -- this writes the `.lynx` file directly (the protocol has
neither `project.new` nor an asset import). The WAVs stay where they are and are
streamed from there, so say so before anyone moves them. To open the result the
user restarts LYNX with the file (`python -m lynx_mcp.testhost start --project
<file>` is the sanctioned launcher on dev machines -- the server itself never
starts LYNX). Then `lynx_session` to confirm channels and clips landed, and
`lynx_track_names()` to give the rows readable names (the stems of the files,
see the tool map).

## Recipe 8 -- group rows into a folder

    lynx_read(scope="summary")                     # how many rows are there
    lynx_playlist_group(tracks=[2, 3, 4], name="Drums")

One undo step, and LYNX shows the folder exactly as if it had been built in the
UI: header row 2 on a free bus insert, rows 3-5 (the old 2-4) nested beneath it,
their strips feeding the bus post-fader. `lynx_playlist_group(ungroup=2)`
reverses it. Check first with `lynx_read(scope="playlist")` if the selection
might touch an existing folder -- the tool refuses rather than halving one.
Afterwards save with `lynx_save()` (demo mode) or let the user press Ctrl+S.

## Recipe 9 -- split every track at the edit cursor

    lynx_position()                                 # where is the cursor?
    lynx_playlist_split()                           # cut all crossing clips there

One undo step for the whole arrangement cut -- the tool reads the cursor and the
clips itself. For a fixed point pass `tick` (integer = ticks, float = bar:
`tick=5.0` cuts at the start of bar 5). If a clip only *touches* the position it
stays whole (`changed: false` when nothing crosses). Clips carrying crossfades,
envelopes or grooves cannot be copied field-perfect through the protocol: the
tool refuses and that one clip gets split in the GUI by hand.

## Recipe 10 -- finish the job by saving (demo mode)

    lynx_status()                                   # modified? revision?
    server ... lynx_save()                          # modified: false now

With LYNX started via `testhost start --demo`, `lynx_save()` ends the
"please press Ctrl+S" tail of every edit recipe -- it writes the project's own
file through `file.save`. It only persists: nothing in the reply changes the
revision or undo history. An untitled project needs a `path` (Save as). Before
switching projects use `lynx_project_open()` -- it refuses to discard unsaved
changes. Without `--demo` these answers are `demo_mode`: fall back to the
user's Ctrl+S, or let `lynx_project_create()`/the offline chain do the file
work locally.

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Every call answers `not_running` | LYNX is closed or Remote Control is off. Ask the user to enable *Settings -> General -> Remote control*; `lynx-mcp probe` prints the exact reason. |
| `discovery file is not private` | Windows: the ACL on `connection.json` is too loose -- the **user who runs LYNX** needs Full control and `S-1-5-18` Read, inheritance off. Inspect with `icacls`; fix it in LYNX, not through the tool. POSIX: the file must be mode 0600. |
| `token not usable` | LYNX rotated the token (restart). A retry re-reads the file; if it persists the instance is gone. |
| `LYNX ended the connection` | The instance closed. `transport.stop` may still work once (documented), nothing else. |
| Revision "did not advance" | A write reported success but the revision stayed -- report it, do not assume the change landed. |
| `No action ran for "…"` | The `lynx_ui_action` id does not fit the state -- its panel is not open/focused or the layout is wrong. Open the panel (a `panel.*` action) and decide from ACTIONS.md whether the action applies at all; repeating it unchanged does nothing. |
| A tool added to the source is missing/unknown | The bridge was likely started with `uvx --from <dir>`, whose wheel cache is keyed by name+version and can serve a stale build after an un-bumped version. Start it as `uv run --directory <repo> lynx-mcp` instead (always the checkout), or bump the version and `uv cache clean lynx-mcp`. |

## Limits and what this server will not do

- It never starts, restarts or terminates LYNX -- the exception is the opt-in
  `lynx_host` (env `LYNX_MCP_ALLOW_HOST=1`), which only ever touches the
  instance the testhost itself started. Only `lynx_transport` touches
  playback, and `lynx_export` spawns a separate headless render process (in
  demo mode it renders inside the running instance instead, no extra process).
  Demo mode adds file save/open, mixer routing and, through `lynx_ui_action`,
  LYNX's own key-map actions -- never project deletion; `file.exit` stays refused.
- No write leaves without a fresh fence; nothing is ever auto-repeated after an
  `uncertain` result.
- `lynx_patch` cannot address assets, paths or plugin state -- deliberate, those
  changes are not undo-safe.
- The discovery token appears in no reply, log or schema.
- `lynx_changes` is polling only: LYNX pushes nothing, so after a longer pause
  re-read before trusting your picture of the project.

## Starting LYNX for tests

For automated runs the package ships a helper that launches and stops an instance
and records the process, so it can only ever terminate its own:

```
python -m lynx_mcp.testhost start [--exe PATH] [--project FILE] [--demo]
python -m lynx_mcp.testhost status
python -m lynx_mcp.testhost stop [--force]
```

`--project` is optional and overrides any auto-detected demo project.
`--demo` starts LYNX in developer automation mode (`LYNX.exe --demo`): the
API gains 29 ops -- `file.save`/`ui.open`/`file.export`/`mixer.route`, the
whole `ui.*` view machine and more; mapped are the tools `lynx_save`,
`lynx_project_open`, `lynx_mixer_route`, `lynx_ui_action` (catalogue:
**ACTIONS.md** next to this file) and the live export path.
Where the MCP server runs with env `LYNX_MCP_ALLOW_HOST=1`, the tool
`lynx_host(action="start"|"stop"|"status")` performs all of this in one call
without a terminal.
