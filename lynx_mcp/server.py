"""MCP tool surface (stdio) -- the complete lynx-control/1 interface.

All 29 ops of build 0.1.31.1 are covered (verified by live probing,
Nov 2026). Rules from the protocol docs, which the tool schemas carry:
Write operations require stopped playback and a fresh fence triple
(projectId/epoch/revision -- set server-side, never by the caller);
never automatically repeat an `uncertain` error; after a structural change
always read again; patches never touch assets/paths/plugin states (allowlist).
With LYNX running `--demo` 29 more ops appear (58 total: ui.*, file.save,
file.export, mixer.route, midi, sessions, app.quit); this package adds
lynx_save, lynx_project_open, lynx_mixer_route, lynx_ui_action (the key-map
catalogue ACTIONS.md) and the live export path, plus local file work
(lynx_project_create) and the opt-in host tool lynx_host.

Token discipline: discovery is only read inside the client; the token appears in
no response, no log, no schema. stdout belongs to the MCP protocol.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import MCPServer

from . import __version__, client, fence, project, summarize, testhost

MAX_REPLY_CHARS = 200_000     # tool replies are capped (~200 KiB, PLAN sec. 4)
SUMMARY_PAGES = 16            # <= 16 pages of 32 KiB per summary read
NOTE_WARN = 2000

# The verified field shapes of the project document (from the LYNX-SHARE
# writer/reader) -- lynx_describe ships them so a lynx_patch plan does not
# need the C++ source. A patch must look like what the native writer would
# emit itself, else LYNX' round-trip check refuses the edit.
DOCUMENT_SHAPES: dict[str, str] = {
    "units": "everything ticks; ticksPerBeat from status.ppq (960 in current "
             "builds); tick = seconds * bpm/60 * ppq; bar 1.1 = tick 0",
    "bpm beatsPerBar beatUnit": "float, int, 1|2|4|8 at the root",
    "playlist": "arrangement 0's clips: [[pattern, row, start, length, offset, "
                "kind, channel], ...] kind 0 pattern 1 audio 2 automation; "
                "extra fields only as far as they differ from the default",
    "arrangements": "[{name, markers, markerNotes, loop:[start,end], clips}] -- "
                    "the key only exists with >1 arrangement or any markers/"
                    "blocks; arrangement 0's clips live in the root playlist",
    "markers": "[[tick, name, numerator, denominator(, action)], ...] sorted by "
               "tick; numerator 0 = plain marker, else a time signature marker; "
               "action only for Key/Scale markers -- lynx_markers handles these",
    "playlistTracks": "[[row, name, muted], ...] SPARSE: only rows that are "
                      "named or muted may appear, empty rows must not be listed",
    "playlistTrackModes": "[[row, 'audio'|'instrument', mixerInsert, channel], "
                          "...] assigned rows only; -1 = nothing linked",
    "playlistTrackGroups": "[[row, grouped, collapsed], ...] grouped=1 joins "
                           "the header row one row above; the header itself is "
                           "not listed and carries no clips",
    "channels": "[{name, instrument, mixer, sample, ...}] mixer = the insert "
                "the strip sounds through; sample = absolute file path",
    "mixer": "[{name, volume, pan, muted, solo, monitor, effects}, ...] index 0 "
             "= master; bus routing = sends [[insert, level], ...] on the child "
             "plus toMaster false there (lynx_playlist_group does this)",
    "patterns": "[{name, notes, markers, ...}] pattern markers like the "
                "arrangement ones; notes read via lynx_read scope=pattern_notes",
}


def _pointer(doc: Any, path: str) -> Any:
    """RFC 6901 pointer read (None when that branch does not exist)."""
    cur = doc
    for raw in path.split("/")[1:]:
        tok = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(cur, list):
            if not tok.isdigit() or int(tok) >= len(cur):
                return None
            cur = cur[int(tok)]
        elif isinstance(cur, dict):
            cur = cur.get(tok)
        else:
            return None
    return cur


def out_dir() -> Path:
    """Target for lynx_snapshot: LYNX_MCP_OUT_DIR > out/ in the repo (dev checkout)
    %LOCALAPPDATA%\\lynx-mcp\\out (installed run, e.g. via uvx -- there
    the package directory would be ephemeral/read-only)."""
    env = os.environ.get("LYNX_MCP_OUT_DIR")
    if env:
        return Path(env)
    repo = Path(__file__).resolve().parents[1]
    if (repo / "pyproject.toml").is_file():
        return repo / "out"
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "lynx-mcp" / "out"


def _dir_arg(p: str | None) -> Path:
    """Optional target folder from a tool parameter: explicit instead of
    hard-coded, so that the agent path policies can take effect here.
    None/empty = default (out_dir()). Must be absolute, ~ is expanded."""
    if p is None or not str(p).strip():
        return out_dir()
    d = Path(str(p)).expanduser()
    if not d.is_absolute():
        raise ValueError("out_dir must be given as an absolute path "
                         "(for example D:\\music\\project)")
    return d


def _name_arg(s: str | None) -> str | None:
    """File stem without path and without extension; None = automatic name.
    Separators, '..', control characters and lengths > 96 are rejected."""
    if s is None or not str(s).strip():
        return None
    stem = str(s).strip()
    if ".." in stem or re.search(r'[\\/:*?"<>|\x00-\x1f]', stem) \
            or len(stem) > 96:
        raise ValueError("filename must be a plain name without a path "
                         "(max 96 characters)")
    return stem

_fence = fence.Fence()
_client: client.LynxClient | None = None

mcp = MCPServer("lynx-mcp", version=__version__)


def run(discovery_path: Path | None = None) -> None:
    """Starts the MCP server over stdio (blocking)."""
    global _client
    if discovery_path is not None:
        _client = client.LynxClient(discovery_path)
    mcp.run(transport="stdio")


def _lynx() -> client.LynxClient:
    global _client
    if _client is None:
        _client = client.LynxClient()
    return _client


# --- Error mapping (readable, without tokens) ---------------------------------

def _fail(exc: Exception) -> dict[str, Any]:
    if isinstance(exc, client.LynxError):
        if exc.code == "changed":
            _fence.mark_stale("changed")
            detail = (f"{exc}. The project changed since the last read -- "
                      "refresh the state with lynx_status or lynx_read (scope=summary), "
                      "then plan again.")
        elif exc.code == "busy":
            detail = (f"{exc}. LYNX is busy (playback/recording?) -- "
                      "use lynx_transport action=stop or wait.")
        elif "unsupported operation" in str(exc).lower():
            return {"error": "demo_mode",
                    "detail": f"{exc} -- this build runs without demo mode; "
                              "start it with: .venv\\Scripts\\python.exe "
                              "-m lynx_mcp.testhost start --demo (see "
                              "docs/DEMO_MODE.md in the LYNX source)"}
        else:
            detail = str(exc)
        return {"error": exc.code, "detail": detail, "uncertain": exc.uncertain}
    if isinstance(exc, client.DiscoveryError):
        return {"error": "not_running", "detail": str(exc)}
    if isinstance(exc, client.ProtocolError):
        return {"error": "protocol", "detail": str(exc)}
    return {"error": exc.__class__.__name__, "detail": str(exc)}


def _read(op: str, args: dict | None = None) -> Any:
    """Read op; fresh fence fields from the reply are observed.

    Read ops reject expected* fields ('Unknown field') -- never send them here.
    """
    try:
        result = _lynx().request(op, args)
        _fence.observe(project_id=result.get("projectId"),
                       control_epoch=result.get("controlEpoch"),
                       revision=result.get("revision"))
        return _cap(result)
    except Exception as exc:
        return _fail(exc)


def _write(op: str, args: dict, snapshot: bool = False) -> Any:
    """Write op with fence fields set server-side (read-before-write)."""
    try:
        _fence.require_fresh(op)
        guarded = dict(args)
        guarded.update({
            "expectedProjectId": _fence.state.project_id,
            "expectedEpoch": _fence.state.control_epoch,
            "expectedRevision": _fence.state.revision,
        })
        if snapshot:
            snap = _fence.take_snapshot()
            if snap is None:
                return {"error": "no_snapshot",
                        "detail": "project.edit needs a fresh full read: "
                                  "run lynx_read scope=summary or lynx_snapshot first."}
            guarded.update(snap)
        result = _lynx().request(op, guarded)
        _fence.observe(project_id=result.get("projectId"),
                       control_epoch=result.get("controlEpoch"),
                       revision=result.get("revision"))
        # Snapshots are spent after every write (every change transaction
        # invalidates old snapshots); observe() ignores None, so clear it explicitly.
        _fence.state.snapshot_id = None
        _fence.state.document_hash = None
        return _cap(result)
    except fence.StaleFenceError as exc:
        return {"error": "stale_fence", "detail": str(exc)}
    except Exception as exc:
        out = _fail(exc)
        if op == "project.edit" and isinstance(out, dict) and out.get("error") == "invalid":
            out = _explain_refusal(out, args.get("patch") or [])
        return out


def _explain_refusal(out: dict, patch: list) -> dict:
    """Self-explanation for a project.edit the native round-trip check refused
    (RemoteProjectDocument.cpp stage()): answer with the CURRENT values at the
    patched paths, so the client fixes the shape from the reply itself instead
    of reading the LYNX source."""
    detail = str(out.get("detail", ""))
    if "discard or clamp" not in detail and "not a supported native" not in detail:
        return out
    try:
        proj, meta = _lynx().project_read_full(max_pages=SUMMARY_PAGES)
        _fence.observe_snapshot(meta)
    except Exception:
        return out
    current: dict[str, Any] = {}
    for o in patch[:8]:
        if not isinstance(o, dict):
            continue
        path = str(o.get("path", ""))
        try:
            text = json.dumps(_pointer(proj, path), ensure_ascii=False)
        except (TypeError, ValueError):
            continue
        current[path] = json.loads(text) if len(text) <= 320 else {"truncated": text[:320] + "..."}
    if not current:
        return out
    return dict(out, current=current,
                hint="these paths, as the project holds them NOW -- compare "
                     "with lynx_describe()'s documentShapes; the typed tools "
                     "(lynx_playlist_group, lynx_markers, ...) apply these rules themselves")


def _cap(obj: Any) -> Any:
    """Cap replies at ~200 KiB, otherwise the context floods (PLAN sec. 4)."""
    try:
        text = json.dumps(obj, ensure_ascii=False)
    except (TypeError, ValueError):
        return obj
    if len(text) <= MAX_REPLY_CHARS:
        return obj
    return {"truncated": True, "sizeBytes": len(text.encode("utf-8")),
            "hint": "Reply too large for the context -- lynx_snapshot writes "
                    "whole thing to disk, or read it paginated (offset/limit)."}


def _clean(**pairs: Any) -> dict[str, Any]:
    """Args dict without None values (LYNX reports 'Unknown field' for null fields)."""
    return {k: v for k, v in pairs.items() if v is not None}


# --- Observing -----------------------------------------------------------------

@mcp.tool()
def lynx_describe() -> dict[str, Any]:
    """Ops/capabilities/limits (api.describe) plus the document field shapes.

    Authoritative source for which ops this build has AND how the project JSON
    fields look (documentShapes) -- the shape knowledge a lynx_patch plan needs
    without reading the LYNX source. Works without a running LYNX: the shapes
    arrive next to the 'not_running' status."""
    result = _read("api.describe")
    if isinstance(result, dict):
        return dict(result, documentShapes=DOCUMENT_SHAPES)
    return result


@mcp.tool()
def lynx_status() -> dict[str, Any]:
    """Identity, revision, tempo, meter, transport, position, counts (status).

    Cheapest way to refresh the fence (projectId/epoch/revision) -- check the
    state with this or lynx_read before planning any write."""
    return _read("status")


@mcp.tool()
def lynx_session() -> dict[str, Any]:
    """Bounded overview: project name/path, channels, mixer, patterns,
    playlist clips, transport, canUndo/canRedo (session.inspect).

    Far cheaper than a full read; the channel/mixer entries supply the
    index values for the .set tools."""
    return _read("session.inspect")


@mcp.tool()
def lynx_changes(from_revision: int | None = None, limit: int | None = None) -> dict[str, Any]:
    """Bounded polling feed of revision changes, max 128 (changes).

    gap:true means: changes outside the buffer -- before drawing further
    conclusions do a full read (lynx_read scope=summary). No push subscription."""
    if from_revision is None:
        if _fence.state.revision is None:
            return {"error": "stale_fence",
                    "detail": "Without from_revision a known state is needed: "
                              "call lynx_status first."}
        from_revision = _fence.state.revision
    result = _read("changes", _clean(fromRevision=from_revision,
                                     limit=min(int(limit), 128) if limit else None))
    if isinstance(result, dict) and result.get("gap"):
        _fence.mark_stale("changes-gap")
        result = dict(result, hint="gap -- full read needed (lynx_read scope=summary)")
    return result


@mcp.tool()
def lynx_device_state() -> dict[str, Any]:
    """deviceStateHash over channel/mixer/nested device state (device.state).

    Vendor GUIs can change opaque state without a revision -- check it besides
    revisions. Requires stopped playback/recording."""
    return _read("device.state")


# --- Reading ---------------------------------------------------------------------

@mcp.tool()
def lynx_read(scope: str = "summary", pattern_index: int | None = None,
              pattern_id: str | None = None, offset: int | None = None,
              limit: int | None = None) -> dict[str, Any]:
    """Read the project state without flooding the context.

    scope=summary (default): an internal full read, digest plus the fence for
    the write memory. pattern_notes: paginated notes (before replace_notes
    always read ALL of them to the end!). playlist: clips/tracks of an arrangement.
    Raw full JSON pages deliberately only go to disk via lynx_snapshot."""
    try:
        if scope == "summary":
            project, meta = _lynx().project_read_full(max_pages=SUMMARY_PAGES)
            _fence.observe_snapshot(meta)
            out = summarize.summarize(project)
            out["fence"] = {k: meta[k] for k in
                            ("projectId", "controlEpoch", "revision")}
            return out
        if scope == "pattern_notes":
            return _read("pattern.notes",
                         _clean(index=pattern_index, patternId=pattern_id,
                                offset=offset, limit=limit))
        if scope == "playlist":
            return _read("playlist.inspect", _clean(offset=offset, limit=limit))
        if scope == "session":
            return _read("session.inspect")
        return {"error": "invalid",
                "detail": f"unknown scope {scope!r} "
                          "(summary|pattern_notes|playlist|session)"}
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def lynx_snapshot(max_pages: int = 2048,
                  out_dir: str | None = None) -> dict[str, Any]:
    """Complete project JSON to disk instead of into the context.

    Target: out_dir (absolute, ~ allowed) or the default -- env LYNX_MCP_OUT_DIR,
    otherwise out/ next to the repo (dev) or %LOCALAPPDATA%\\lynx-mcp\\out.
    An explicit target folder instead of hard-coded paths, so that the
    agent policies can check the write path. Returns path +
    documentHash + fence; the basis for large lynx_patch plans.
    Requires stopped playback; snapshot max 64 MiB, 4 retained snapshots."""
    try:
        odir = _dir_arg(out_dir)
    except ValueError as exc:
        return {"error": "invalid", "detail": str(exc)}
    try:
        project, meta = _lynx().project_read_full(
            max_pages=max_pages, page_limit=65536)
        _fence.observe_snapshot(meta)
        odir.mkdir(parents=True, exist_ok=True)
        path = odir / f"snapshot-{meta['projectId']}-r{meta['revision']}.json"
        path.write_text(json.dumps(project, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        return {"path": str(path), "bytes": path.stat().st_size,
                "documentHash": meta["documentHash"],
                "revision": meta["revision"],
                "hint": "Plan the patch against this snapshot (lynx_patch)."}
    except Exception as exc:
        return _fail(exc)


@mcp.tool()
def lynx_catalog(kind: str, offset: int = 0, limit: int | None = None) -> dict[str, Any]:
    """Instrument/effect catalogs (instrument.catalog | effect.catalog).

    IDs are opaque strings ('lynx:gen:Kick', 'native:0', 'plugin:VST-...') and
    are passed to channel.create / instrument.replace / effect.load.
    Paginated via offset; count = total number."""
    op = {"instruments": "instrument.catalog", "effects": "effect.catalog"}.get(kind)
    if op is None:
        return {"error": "invalid", "detail": "kind: instruments|effects"}
    return _read(op, _clean(offset=offset, limit=limit))


@mcp.tool()
def lynx_plugin_inspect(target: dict | None = None) -> dict[str, Any]:
    """Read hosted parameters (plugin.inspect): without target all devices,
    with target {kind:'instrument',channelIndex} or
    {kind:'effect',mixerIndex,effectIndex} the parameters one by one.

    Values are normalised 0..1; displayValue/label give the native units.
    target returns exactly the structure for lynx_plugin_parameters."""
    return _read("plugin.inspect", target and {"target": target} or {})


# --- Document patch ----------------------------------------------------------------

@mcp.tool()
def lynx_patch(patch: list[dict]) -> dict[str, Any]:
    """Atomic project change via JSON Patch (RFC 6902, 1-128 ops) = ONE undo.

    Only test/add/replace/remove; paths as JSON pointers. The fence and
    snapshotId/documentHash are set server-side from the last full read
    (so run lynx_read scope=summary or lynx_snapshot first!).
    Arrays/references are literal -- carry dependent indices in the same
    transaction; prefer the typed tools for structural actions.
    Assets/paths/plugin states are read-only (allowlist).
    After success always read again."""
    if not (1 <= len(patch) <= 128):
        return {"error": "invalid", "detail": "patch needs 1-128 ops"}
    return _write("project.edit", {"patch": patch}, snapshot=True)


# --- Typed write tools --------------------------------------------------------------

@mcp.tool()
def lynx_tempo_set(bpm: float) -> dict[str, Any]:
    """Set the song tempo in BPM (tempo.set). Same value = no-op without undo."""
    return _write("tempo.set", {"bpm": float(bpm)})


@mcp.tool()
def lynx_pattern_create(index: int | None = None, name: str | None = None,
                        length_ticks: int | None = None) -> dict[str, Any]:
    """Create a new pattern (pattern.create): append or at index 0..count.

    name defaults to 'Pattern N'; lengthTicks 0 = follows the notes.
    Result: index/patternId/name/lengthTicks/patternCount -- delivers the
    index fields for the follow-up tools."""
    return _write("pattern.create", _clean(index=index, name=name,
                                           lengthTicks=length_ticks))


@mcp.tool()
def lynx_pattern_clone(index: int, name: str | None = None) -> dict[str, Any]:
    """Copy of a pattern directly after it (pattern.clone).

    Notes, expression, events, markers, loops and colour are preserved;
    new pattern ID. The original must exist (index from lynx_session)."""
    return _write("pattern.clone", _clean(index=index, name=name))


@mcp.tool()
def lynx_pattern_set(index: int, name: str | None = None,
                     length_ticks: int | None = None) -> dict[str, Any]:
    """Set the name and/or lengthTicks of a pattern (pattern.set).

    lengthTicks: 0 (follows the notes) or a whole multiple of bars
    (barTicks from lynx_status x 1..999). A no-op creates no undo.
    Deleting is not a typed op -- use lynx_patch for that."""
    return _write("pattern.set", _clean(index=index, name=name,
                                        lengthTicks=length_ticks))


@mcp.tool()
def lynx_notes_replace(pattern_index: int | None = None, pattern_id: str | None = None,
                       notes: list[dict] | None = None) -> dict[str, Any]:
    """REPLACE ALL notes of a pattern (pattern.replace_notes).

    Precondition from the docs: FIRST read all notes exhaustively with
    lynx_read(scope=pattern_notes) and carry over all 18 fields (also
    expression/chanceOne) -- otherwise the MPE curves get lost.
    expression: {pitch|timbre|pressure: [[tick, value], ...]} with all three
    lanes required (empty array = none). > 2000 notes: prefer lynx_patch."""
    if not notes:
        return {"error": "invalid", "detail": "notes (the complete list) is missing"}
    if len(notes) > NOTE_WARN:
        return {"error": "limit",
                "detail": f"{len(notes)} notes above the context guideline {NOTE_WARN} -- "
                          "using lynx_patch on its own is recommended"}
    return _write("pattern.replace_notes",
                   _clean(index=pattern_index, patternId=pattern_id, notes=notes))


@mcp.tool()
def lynx_channel_create(instrument_id: str, name: str | None = None,
                        mixer_index: int | None = None) -> dict[str, Any]:
    """Create a new channel with an instrument (channel.create).

    instrument_id from lynx_catalog('instruments'). The name defaults to the
    instrument; mixer_index picks the mixer slot. Result: channelIndex +
    mixerIndex -- the basis for plugin parameter access."""
    return _write("channel.create", _clean(instrumentId=instrument_id,
                                           name=name, mixerIndex=mixer_index))


@mcp.tool()
def lynx_channel_set(index: int, name: str | None = None, volume: float | None = None,
                     pan: float | None = None, muted: bool | None = None) -> dict[str, Any]:
    """Set channel properties (channel.set): name/volume/pan/muted.

    At least one control; anything omitted stays. There is no solo here
    (only in the mixer). volume 0..~1.26, pan -1..1 (normalised)."""
    args = _clean(index=index, name=name, volume=volume, pan=pan, muted=muted)
    if len(args) == 1:
        return {"error": "invalid",
                "detail": "Give at least one control (name/volume/pan/muted)."}
    return _write("channel.set", args)


@mcp.tool()
def lynx_mixer_set(index: int, volume: float | None = None, pan: float | None = None,
                   muted: bool | None = None, solo: bool | None = None) -> dict[str, Any]:
    """Control a mixer track/setting (mixer.set): volume/pan/muted/solo.

    index from lynx_session (mixer list; 0 = master). At least one control."""
    args = _clean(index=index, volume=volume, pan=pan, muted=muted, solo=solo)
    if len(args) == 1:
        return {"error": "invalid",
                "detail": "Give at least one control (volume/pan/muted/solo)."}
    return _write("mixer.set", args)


@mcp.tool()
def lynx_instrument_replace(channel_index: int, instrument_id: str) -> dict[str, Any]:
    """Swap the instrument of a channel for a fresh instance
    (instrument.replace). instrument_id from lynx_catalog('instruments').
    The opaque state of the old device is deliberately lost."""
    return _write("instrument.replace",
                  {"channelIndex": channel_index, "instrumentId": instrument_id})


@mcp.tool()
def lynx_effect_load(mixer_index: int, effect_id: str,
                     effect_index: int | None = None) -> dict[str, Any]:
    """Load an effect onto a mixer track (effect.load).

    effect_id from lynx_catalog('effects'); effect_index = position in the
    chain (appended when omitted)."""
    return _write("effect.load", _clean(mixerIndex=mixer_index,
                                        effectId=effect_id,
                                        effectIndex=effect_index))


@mcp.tool()
def lynx_effect_remove(mixer_index: int, effect_index: int) -> dict[str, Any]:
    """Remove an effect from the chain of a mixer track (effect.remove)."""
    return _write("effect.remove", {"mixerIndex": mixer_index,
                                    "effectIndex": effect_index})


@mcp.tool()
def lynx_plugin_parameters(target: dict, parameters: list[dict]) -> dict[str, Any]:
    """Set device parameters (plugin.parameters_set), 1-64 per call.

    {kind:'instrument', channelIndex} or
            {kind:'effect', mixerIndex, effectIndex}  -- exactly as
            lynx_plugin_inspect returns it. Native instruments are excluded
            here (hosted devices plus mixer effects only).
    parameters: [{index, value, expectedValue?}] with value normalised 0..1;
    expectedValue (from plugin.inspect) = guard against stale vendor values.
    changed in the result = the number of parameters set."""
    if not (1 <= len(parameters) <= 64):
        return {"error": "invalid", "detail": "parameters needs 1-64 entries"}
    kind = (target or {}).get("kind")
    if kind not in ("instrument", "effect"):
        return {"error": "invalid",
                "detail": "target.kind must be 'instrument' or 'effect'"}
    return _write("plugin.parameters_set", {"target": target,
                                            "parameters": parameters})


@mcp.tool()
def lynx_playlist_edit(edits: list[dict]) -> dict[str, Any]:
    """Edit the playlist/arrangement (playlist.edit), 1-128 edits.

    Per edit: action 'add' (kind 'pattern'|'audio'|'automation', pattern/
    channel/automation + track/start, optional length/offset/offsetFraction/
    gain/pan/muted/fadeIn/fadeOut/reversed/pitch/stretch -- a clipId is
    assigned), 'update' (clipId + fields), 'duplicate' (clipId),
    'remove' (clipId). Content-locked rows: first set
    lynx_patch lockedToContent=false, then edit.
    clipIds from lynx_read(scope=playlist)."""
    if not (1 <= len(edits) <= 128):
        return {"error": "invalid", "detail": "edits needs 1-128 entries"}
    return _write("playlist.edit", {"edits": edits})


@mcp.tool()
def lynx_position() -> dict[str, Any]:
    """Edit cursor: transport position in ticks + bar/beat (status read).

    Bar 1.1 is tick 0. Feeds lynx_playlist_split (tick=None uses the same
    position). Fills the fence -- a write may follow without another read."""
    st = _read("status")
    pos, bt = int(st.get("positionTicks", 0)), int(st.get("barTicks", 3840)) or 3840
    return _cap(dict(st, positionTicks=pos, bar=1 + pos / bt))


@mcp.tool()
def lynx_playlist_split(
        tick: int | float | None = None) -> dict[str, Any]:  # noqa: PYI041 -- int = ticks, float = bar: the union is the point
    """Split every clip the position cuts through -- one transaction, one undo.

    tick=None splits at the edit cursor (lynx_position), an int is ticks, a
    float a bar position (bar 1.1 = tick 0). Every clip with start < tick <
    start+length becomes a left and a right half keeping gain, pan, pitch,
    stretch, reversed, muted and offsetFraction; the sample offset moves on
    the right half, so both pieces play the same source where the old clip
    played. At an audio cut the fades vanish on the cut sides (LYNX' own
    splitClip, as in the GUI). Clips that only touch the position, group
    headers and empty rows stay as they are. playlist.edit cannot carry
    crossfades, clip envelopes or grooves -- a crossing clip using one of
    those aborts the whole call, nothing changes (split that one in the GUI).
    Errors: busy (transport running), invalid (tick, too many crossing
    clips), stale_fence, unsupported."""
    if tick is not None and (isinstance(tick, bool) or not isinstance(tick, (int, float))):
        return {"error": "invalid", "detail": "tick must be a number (ticks or bar)"}
    st = _read("status")
    if "error" in st:
        return st
    if st.get("playing"):
        return {"error": "busy", "detail": "stop the transport before splitting"}
    bt = int(st.get("barTicks", 3840)) or 3840
    pos = int(st.get("positionTicks", 0))
    cut = pos if tick is None else int(tick) if isinstance(tick, int) else round((tick - 1) * bt)
    if cut < 0:
        return {"error": "invalid", "detail": "split position before song start"}

    clips: list[dict] = []
    while True:  # the flat clip list, paged like lynx_read(scope=playlist)
        pl = _read("playlist.inspect", {"offset": len(clips), "limit": 512})
        if "error" in pl:
            return pl
        if pl.get("truncated"):
            return {"error": "invalid", "detail": "inspect page too large -- retry the split"}
        batch = pl.get("clips") or []
        if not batch:
            break
        clips += batch
        if len(clips) >= int(pl.get("totalClips", len(clips))) or len(clips) > 131072:
            break
    crossed = [(i, c) for i, c in enumerate(clips)
               if isinstance(c.get("start"), int) and isinstance(c.get("length"), int)
               and c["length"] >= 2 and c["start"] < cut < c["start"] + c["length"]]
    if not crossed:
        return {"changed": False, "cutTick": cut, "cutBar": 1 + cut / bt, "split": 0,
                "note": "no clip crosses this position",
                **{k: st[k] for k in ("projectId", "controlEpoch", "revision") if k in st}}
    if len(crossed) > 64:
        return {"error": "invalid", "detail": "too many clips cross the position (>64)"}
    if any(c.get("crossfadeIn") or c.get("crossfadeOut") for _, c in crossed):
        return {"error": "invalid",
                "detail": "a crossing clip carries crossfades -- split it in the GUI"}

    # envelope/groove markers only show in the raw document arrays (variable
    # length, ProjectFile.cpp clipsToVar): an entry of 25+ fields carries one
    try:
        proj, meta = _lynx().project_read_full(max_pages=SUMMARY_PAGES)
    except Exception as exc:
        return _fail(exc)
    _fence.observe_snapshot(meta)
    raw = proj.get("playlist") or []
    if len(raw) == len(clips):
        extended = any(isinstance(raw[i], list) and len(raw[i]) >= 25 for i, _ in crossed)
    else:  # cannot align the two views -- be conservative
        extended = any(isinstance(r, list) and len(r) >= 25 for r in raw)
    if extended:
        return {"error": "invalid",
                "detail": "a crossing clip carries an envelope or groove -- split it in the GUI"}

    edits: list[dict] = []
    for _, c in crossed:
        head = cut - c["start"]
        rest = c["start"] + c["length"] - cut
        left: dict[str, Any] = {"action": "update", "clipId": str(c.get("clipId")), "length": head}
        right: dict[str, Any] = {
            "action": "add", "track": c.get("track", 0), "start": cut, "length": rest,
            "offset": int(c.get("offset", 0)) + head,
            "fadeIn": c.get("fadeIn", 0), "fadeOut": c.get("fadeOut", 0),
            "offsetFraction": c.get("offsetFraction", 0), "gain": c.get("gain", 1),
            "pan": c.get("pan", 0), "pitch": c.get("pitch", 0),
            "reversed": bool(c.get("reversed")), "stretch": c.get("stretch", 1),
            "muted": bool(c.get("muted"))}
        kind = c.get("kind")
        if kind == "audio":
            right["kind"] = "audio"
            right["channel"] = c.get("channel", 0)
            left["fadeIn"] = min(int(c.get("fadeIn", 0)), head)  # splitClip's clamps
            left["fadeOut"] = 0
            right["fadeIn"] = 0
            right["fadeOut"] = min(int(c.get("fadeOut", 0)), rest)
        elif kind == "automation":
            right["kind"] = "automation"
            right["automation"] = c.get("automation", 0)
        else:
            right["kind"] = "pattern"
            right["pattern"] = c.get("pattern", 0)
        edits += [left, right]
    res = _write("playlist.edit", {"edits": edits})
    if "error" in res:
        return res
    return _cap(dict(res, cutTick=cut, cutBar=1 + cut / bt, split=len(crossed),
                     positionTicks=pos, bar=1 + pos / bt))


# --- Project files and routing (LYNX demo mode, needs --demo) ------------------

def _demo_call(op: str, args: dict, timeout_s: float | None = None) -> Any:
    """Call a demo-mode op: no fence fields (DemoMode does not read them),
    but the replies carry the identity, so the fence is observed as always.
    timeout_s bumps the socket timeout for one slow op (open, render)."""
    cl = _lynx()
    old = cl.timeout
    if timeout_s is not None:
        cl.timeout = max(old, float(timeout_s))
    try:
        result = cl.request(op, _clean(**args))
        _fence.observe(project_id=result.get("projectId"),
                       control_epoch=result.get("controlEpoch"),
                       revision=result.get("revision"))
        return _cap(result)
    except Exception as exc:
        return _fail(exc)
    finally:
        cl.timeout = old


def _abs_project_path(path: str, suffixes: tuple[str, ...]) -> Path:
    """Absolute existing file with one of the suffixes; ValueError else."""
    p = Path(str(path)).expanduser()
    if not p.is_absolute():
        raise ValueError(f"path must be absolute: {path}")
    if p.suffix.lower() not in suffixes:
        raise ValueError(f"not a file LYNX opens: {p.name} "
                         f"({'|'.join(suffixes)})")
    return p


def _await_file(p: Path, timeout_s: float) -> bool:
    """True if the file appears and stops growing (LYNX's 5 s watchdog cut
    the answer off while the op itself kept running in the app)."""
    end = time.monotonic() + max(5.0, float(timeout_s))
    last, stable = -1, 0
    while time.monotonic() < end:
        time.sleep(0.5)
        size = p.stat().st_size if p.exists() else -1
        if size > 0 and size == last:
            stable += 1
            if stable >= 2:
                return True
        else:
            stable = 0
        last = size
    return False


@mcp.tool()
def lynx_save(path: str | None = None, new_version: bool = False,
              overwrite: bool = False) -> dict[str, Any]:
    """Write the project to disk -- no dialog, no Ctrl+S (file.save, demo mode).

    Without path: saves to the project's own file; an untitled project needs
    a path (then it is a Save as). path = absolute .lynx file; an existing
    file is only replaced with overwrite=true (the project's own path always
    passes). new_version = File > Save new version (a numbered copy, the
    open project keeps its file); excludes path. modified:false in the reply
    means the disk now matches the session. Undo/revision are untouched --
    this persists, it does not change. Needs LYNX started with --demo
    (testhost start --demo), otherwise error demo_mode."""
    if path is not None and new_version:
        return {"error": "invalid",
                "detail": "path (Save as) and new_version exclude each other"}
    if path is not None:
        try:
            p = _abs_project_path(path, (".lynx",))
        except ValueError as exc:
            return {"error": "invalid", "detail": str(exc)}
    else:
        p = None
    st = _read("status")
    if "error" in st:
        return st
    own = str((st.get("project") or {}).get("path") or "")
    if p is None and not own:
        return {"error": "invalid",
                "detail": "the project has no file yet -- give path (Save as), "
                          "or save it with lynx_project_create first"}
    if p is not None and own:
        same = os.path.normcase(str(p)) == os.path.normcase(own)
        if p.exists() and not same and not overwrite:
            return {"error": "exists", "file": str(p),
                    "detail": "another project file is already there -- "
                              "overwrite=true replaces it in one step (the "
                              "session is saved into it, its own file stays)"}
    args: dict[str, Any] = {}
    if p is not None:
        args["path"] = str(p)
    if new_version:
        args["newVersion"] = True
    return _demo_call("file.save", args)


@mcp.tool()
def lynx_project_open(path: str, discard_unsaved: bool = False,
                      timeout_s: int = 120) -> dict[str, Any]:
    """Open a project file in the running LYNX (ui.open, demo mode).

    The absolute path of an existing file; LYNX also imports .flp/.als/.flm/
    .dawproject/.band here, not just .lynx. LYNX never asks the open project
    -- unsaved changes would die silently -- so this tool refuses while
    status says modified, unless discard_unsaved=true; save first with
    lynx_save. A big project needs seconds to load (timeout_s). The fence
    is refreshed from the opened project afterwards. Needs --demo."""
    try:
        p = _abs_project_path(path, (".lynx", ".flp", ".als", ".flm",
                                     ".dawproject", ".band", ".blx"))
    except ValueError as exc:
        return {"error": "invalid", "detail": str(exc)}
    if not p.is_file():
        return {"error": "invalid", "detail": f"no such file: {p}"}
    st = _read("status")
    if "error" in st:
        return st
    if (st.get("project") or {}).get("modified") and not discard_unsaved:
        return {"error": "unsaved_changes",
                "detail": "the open project has unsaved changes -- save them "
                          "with lynx_save, or pass discard_unsaved=true to "
                          "let them go (undo does not bring them back)"}
    r = _demo_call("ui.open", {"file": str(p)}, timeout_s=max(5, int(timeout_s)))
    if isinstance(r, dict) and r.get("error") == "uncertain":
        # LYNX's 5 s watchdog cut off while the open kept running -- wait for
        # the path to arrive in the status (reads queue behind the load)
        end = time.monotonic() + max(10, int(timeout_s))
        settled = False
        while time.monotonic() < end:
            time.sleep(1.0)
            st2 = _read("status")
            got = str((st2.get("project") or {}).get("path") or "") if isinstance(st2, dict) else ""
            if os.path.normcase(got) == os.path.normcase(str(p)):
                settled = True
                break
        if not settled:
            return {"error": "uncertain", "uncertain": True,
                    "detail": "ui.open did not settle in time -- check lynx_status, "
                              "never repeat blindly"}
        r = {"opened": p.name}
    if "error" in r:
        return r
    st2 = _read("status")  # the fence must speak the new project from now on
    if "error" in st2:
        return st2
    return {"opened": r.get("opened"),
            "project": st2.get("project"), "revision": st2.get("revision"),
            "projectId": st2.get("projectId"),
            "controlEpoch": st2.get("controlEpoch")}


MIXER_ROUTE_KINDS = ("route", "routeOnly", "sidechain", "sidechainOnly")


@mcp.tool()
def lynx_mixer_route(from_index: int, to_index: int, kind: str = "route",
                     level: float | None = None) -> dict[str, Any]:
    """Route a Mixer track to another track in ONE undo step (mixer.route, demo mode).

    Mixer indices: 0 = Master, 1.. = the inserts listed by lynx_session --
    from must be an insert, to another track. Same semantics as the route
    arrow's menu: route (a send at unity, the track keeps going to the
    Master too), routeOnly (the send replaces its own Master signal),
    sidechain (a level-0 send the target's compressors listen to; the
    target must be an insert), sidechainOnly. level 0..1.25 linear applies
    to the two route kinds only. Routes that make a loop are refused by
    LYNX. Reads the session first (fence + range check); reply carries the
    from track's sends. Needs --demo."""
    if kind not in MIXER_ROUTE_KINDS:
        return {"error": "invalid",
                "detail": f"kind: {'|'.join(MIXER_ROUTE_KINDS)}"}
    if not isinstance(from_index, int) or not isinstance(to_index, int):
        return {"error": "invalid", "detail": "from_index/to_index are integers"}
    if from_index < 1:
        return {"error": "invalid", "detail": "from_index must be >= 1 (0 is the Master)"}
    if to_index < 0 or to_index == from_index:
        return {"error": "invalid",
                "detail": "to_index must be a different track (0 = Master allowed)"}
    if kind in ("sidechain", "sidechainOnly") and to_index == 0:
        return {"error": "invalid",
                "detail": "a sidechain goes to an insert, not to the Master"}
    if level is not None and not 0.0 <= float(level) <= 1.25:
        return {"error": "invalid", "detail": "level 0..1.25 (linear)"}
    sess = _read("session.inspect")
    if "error" in sess:
        return sess
    count = len(sess.get("mixer") or [])
    if count and max(from_index, to_index) >= count:
        return {"error": "invalid",
                "detail": f"track index >= {count} -- this project has fewer "
                          "mixer strips (lynx_session)"}
    return _demo_call("mixer.route",
                      {"from": from_index, "to": to_index, "kind": kind,
                       "level": level})


# ui.action runs LYNX's own keyboard actions; quitting is the host tool's job.
_UI_ACTION_BLOCKED = frozenset({"file.exit"})


@mcp.tool()
def lynx_ui_action(id: str) -> dict[str, Any]:  # id = the protocol's arg name
    """Run one of LYNX's 458 key-map actions exactly as its shortcut would (demo mode).

    id = the action's stable id. The full catalogue with what each action
    does, its panel context and default key lives next to this skill in
    ACTIONS.md -- pick from there, do not guess. LYNX answers "No action
    ran" when the id does not fit the current state (wrong panel focus,
    layout, selection): that is a diagnosis, not a retry hint. Selection
    based ids (playlist./pianoRoll./rack.) act on what is selected NOW.
    Every run marks the fence stale (an action may have edited the song),
    so read again before any write. file.exit is refused (lynx_host owns
    the process); prefer the typed tools (and lynx_save/_open/_export)
    over file.* ids -- those dialogs block the UI. Needs --demo."""
    if id in _UI_ACTION_BLOCKED:
        return {"error": "invalid",
                "detail": 'file.exit quits LYNX -- stop the instance with '
                          'lynx_host(action="stop") or ask the user'}
    r = _demo_call("ui.action", {"id": id})
    if r.get("ran"):
        _fence.mark_stale("ui-action")   # only a read knows what it changed
    return r


def _stem_of(path: str) -> str:
    """Last path segment without extension; works with / and \\ separators."""
    base = re.split(r"[/\\]", path.rstrip("/\\"))[-1]
    return re.sub(r"\.[^.]*$", "", base) or base


def _row_count(proj: dict) -> int:
    """Number of Playlist rows the document actually uses (any list's max + 1)."""
    rows = 0
    for key, field in (("playlistTrackModes", 0), ("playlistTracks", 0),
                       ("playlistTrackGroups", 0), ("playlist", 1)):
        for entry in proj.get(key) or []:
            if isinstance(entry, list) and len(entry) > field and isinstance(entry[field], int):
                rows = max(rows, entry[field] + 1)
    return rows


def _stored_names(proj: dict) -> dict[int, tuple[str, bool]]:
    """playlistTracks rows as {index: (name, muted)}."""
    out = {}
    for t in proj.get("playlistTracks") or []:
        if isinstance(t, list) and len(t) == 3 and isinstance(t[0], int):
            out[t[0]] = (str(t[1]), bool(t[2]))
    return out


@mcp.tool()
def lynx_track_names(names: list[str | None] | None = None,
                     dry_run: bool = False) -> dict[str, Any]:
    """Name the Playlist tracks (arrangement rows) -- ONE atomic project.edit = ONE undo.

    Without `names` every row takes the file name of its first audio clip
    (without extension) or the name of its first pattern clip; with `names`
    entry i renames row i (null = leave it). A row shows its own name field
    (`playlistTracks`) and falls back to the linked mixer track's name while
    that field is empty -- so the tool sets BOTH: the row name always, the
    mixer name when the row is linked. Rows beyond the last known row appear
    in `skipped`. The read-before-write runs here -- no lynx_read needed
    before this call. dry_run=true only returns the plan. Reply: applied
    [{track, name, target}], skipped, revision."""
    if names is not None:
        if len(names) > 500:
            return {"error": "invalid", "detail": "names covers at most 500 rows"}
        bad = [i for i, n in enumerate(names) if n is not None and not isinstance(n, str)]
        if bad:
            return {"error": "invalid",
                    "detail": f"names[{bad[0]}] must be a string or null"}
    try:
        proj, meta = _lynx().project_read_full(max_pages=SUMMARY_PAGES)
        _fence.observe_snapshot(meta)
    except Exception as exc:
        return _fail(exc)
    if names is not None:
        plan = {i: n.strip() for i, n in enumerate(names)
                if isinstance(n, str) and n.strip()}
    else:
        plan = {}
        channels = proj.get("channels") or []
        patterns = proj.get("patterns") or []
        for clip in proj.get("playlist") or []:
            # audio clip: [pattern, track, start, length, offset, 1, channel, ...]
            if not isinstance(clip, list) or len(clip) < 7 or not isinstance(clip[1], int):
                continue
            row = clip[1]
            if row in plan:
                continue
            if clip[5] == 1 and isinstance(clip[6], int) and 0 <= clip[6] < len(channels):
                ch = channels[clip[6]]
                sample = ch.get("sample") if isinstance(ch, dict) else None
                if isinstance(sample, str) and sample:
                    plan[row] = _stem_of(sample)
            elif clip[5] == 0 and isinstance(clip[0], int) and 0 <= clip[0] < len(patterns):
                pt = patterns[clip[0]]
                pname = pt.get("name") if isinstance(pt, dict) else None
                if isinstance(pname, str) and pname:
                    plan[row] = pname
    row_mixer = {m[0]: m[2] for m in (proj.get("playlistTrackModes") or [])
                 if isinstance(m, list) and len(m) >= 3
                 and isinstance(m[0], int) and isinstance(m[2], int) and m[2] >= 0}
    n_rows = _row_count(proj)
    stored = _stored_names(proj)
    applied, skipped, ops = [], [], []
    for row in sorted(plan):
        if row >= n_rows:
            skipped.append({"track": row, "name": plan[row],
                            "reason": "no such row in this project"})
            continue
        mixer = row_mixer.get(row)
        if mixer is not None:
            ops.append({"op": "replace", "path": f"/mixer/{mixer}/name",
                        "value": plan[row]})
        applied.append({"track": row, "name": plan[row],
                        "target": f"mixer/{mixer}" if mixer is not None
                        else "playlistTracks"})
    if applied and not dry_run:
        # the row's own name field wins over the mixer fallback in the UI --
        # set both so the label is right no matter which one was shown before
        names_arr = [[r, plan.get(r, stored.get(r, ("", False))[0]),
                      stored.get(r, ("", False))[1]] for r in range(n_rows)]
        ops.append({"op": "add", "path": "/playlistTracks", "value": names_arr})
    if dry_run:
        return {"dryRun": True, "applied": applied, "skipped": skipped,
                "revision": meta["revision"]}
    if not ops:
        return {"applied": [], "skipped": skipped, "revision": meta["revision"],
                "hint": "nothing to rename -- rows beyond the last row answer "
                        "in skipped, or pass explicit names."}
    result = _write("project.edit", {"patch": ops}, snapshot=True)
    if isinstance(result, dict) and result.get("error"):
        return result
    return _cap(dict(result, applied=applied, skipped=skipped))


@mcp.tool()
def lynx_playlist_group(tracks: list[int] | None = None, name: str | None = None,
                        ungroup: int | None = None) -> dict[str, Any]:
    """Group Playlist rows into a folder with a mixer bus (or undo it) -- ONE atomic project.edit.

    group: `tracks`=[1,2,3] puts those rows under a new header row at the
    first of them and routes their mixer inserts through the first free
    insert, named `name` (default "Group") -- LYNX' own group-bus layout:
    children toMaster=false with the bus as their first send [bus, 1.0].
    Clips and row names travel with their rows, other rows keep their order.
    Selected rows must exist and be no folder member/header; no selection may
    cut an existing folder in half.
    ungroup=<header row> removes that folder: the header row itself
    disappears (it holds no clips), children return to the Master. Every
    guard answers BEFORE the write -- nothing is ever half-applied. The
    read-before-write runs here. Reply: header, bus, moved [{from, to}],
    revision."""
    if (tracks is None) == (ungroup is None):
        return {"error": "invalid",
                "detail": "give tracks (to group) or ungroup (to undo) -- exactly one"}
    if ungroup is not None and not isinstance(ungroup, int):
        return {"error": "invalid", "detail": "ungroup must be a row index"}
    folder = "Group"
    if tracks is not None:
        if not tracks or len(tracks) > 500 or any(not isinstance(t, int) for t in tracks):
            return {"error": "invalid", "detail": "tracks needs 1-500 row indices"}
        if len(set(tracks)) != len(tracks):
            return {"error": "invalid", "detail": "tracks has duplicate rows"}
        if name is not None:
            if not isinstance(name, str) or not name.strip():
                return {"error": "invalid", "detail": "name must be a non-empty string"}
            folder = name.strip()
    try:
        proj, meta = _lynx().project_read_full(max_pages=SUMMARY_PAGES)
        _fence.observe_snapshot(meta)
    except Exception as exc:
        return _fail(exc)

    channels = proj.get("channels") or []
    mixer = proj.get("mixer") or []
    clips = proj.get("playlist") or []
    n_rows = _row_count(proj)
    if n_rows == 0 or not mixer:
        return {"error": "invalid", "detail": "no playlist rows to group"}
    if proj.get("playlistTrackNest"):
        return {"error": "invalid",
                "detail": "nested folders -- restructure playlistTrackNest via lynx_patch"}

    modes: dict[int, list] = {}
    for m in proj.get("playlistTrackModes") or []:
        if isinstance(m, list) and len(m) == 4 and isinstance(m[0], int):
            modes[m[0]] = m
    flags: dict[int, list] = {}
    for g in proj.get("playlistTrackGroups") or []:
        if isinstance(g, list) and len(g) == 3 and isinstance(g[0], int):
            flags[g[0]] = g

    def insert_of(row: int) -> int | None:
        """The mixer insert a row's audio flows through (its link, or its
        channel's strip for pattern rows)."""
        e = modes.get(row)
        if e is None:
            return None
        if e[1] == "audio":
            return e[2] if isinstance(e[2], int) and e[2] > 0 else None
        ch = e[3]
        if isinstance(ch, int) and 0 <= ch < len(channels) and isinstance(channels[ch], dict):
            m2 = channels[ch].get("mixer")
            return m2 if isinstance(m2, int) and m2 > 0 else None
        return None

    def entry(i: int) -> dict:
        return mixer[i] if 0 <= i < len(mixer) and isinstance(mixer[i], dict) else {}

    HEADER = -1
    sel: set[int] = set()
    children: list[int] = []
    bus_h: int | None = None

    def is_grouped(row: int) -> bool:
        g = flags.get(row)
        return bool(g and len(g) > 1 and g[1] == 1 and row > 0)

    if tracks is not None:
        sel = set(tracks)
        first = min(tracks)
        for r in tracks:
            if not 0 <= r < n_rows:
                return {"error": "invalid",
                        "detail": f"row {r} does not exist (project has {n_rows} rows)"}
            if is_grouped(r):
                return {"error": "invalid",
                        "detail": f"row {r} is already inside a folder"}
            if is_grouped(r + 1):
                return {"error": "invalid",
                        "detail": f"row {r} is a folder header itself"}
            if insert_of(r) is None:
                return {"error": "invalid",
                        "detail": f"row {r} has no mixer strip to route"}
        # every existing folder (header + consecutive grouped rows) must stay
        # in one piece -- a selection may only start before or end behind it
        r = 1
        while r < n_rows:
            if is_grouped(r):
                head, start = r - 1, r
                while r < n_rows and is_grouped(r):
                    r += 1
                if head < first <= r - 1:
                    return {"error": "invalid",
                            "detail": f"the selection cuts the folder at row {head} "
                                      f"(rows {start}-{r - 1})"}
            else:
                r += 1
        new_rows: list[int] = ([r for r in range(first)] + [HEADER]
                               + sorted(sel) + [r for r in range(first + 1, n_rows) if r not in sel])
    else:
        h = ungroup if ungroup is not None else 0
        if not 0 <= h < n_rows:
            return {"error": "invalid", "detail": f"row {h} does not exist"}
        if is_grouped(h):
            return {"error": "invalid", "detail": f"row {h} is inside a folder, not a header"}
        children = [r for r in range(h + 1, n_rows) if is_grouped(r)]
        until = h + 1
        while until < n_rows and is_grouped(until):
            until += 1
        if not children or children != list(range(h + 1, until)):
            return {"error": "invalid",
                    "detail": f"row {h} is not a folder header with contiguous children"}
        if any(isinstance(c, list) and len(c) >= 2 and c[1] == h for c in clips):
            return {"error": "invalid",
                    "detail": f"row {h} holds clips -- move them first (lynx_playlist_edit)"}
        sel = set(children)
        bus_h = insert_of(h)
        new_rows = [r for r in range(n_rows) if r != h]

    mapping = {r: i for i, r in enumerate(new_rows) if r != HEADER}
    header_i = new_rows.index(HEADER) if tracks is not None else -1

    # --- rewrite the row-indexed lists ------------------------------------------
    new_clips = []
    for c in clips:
        if not isinstance(c, list) or len(c) < 2 or not isinstance(c[1], int) or c[1] not in mapping:
            return {"error": "invalid", "detail": "cannot read the playlist clips"}
        new_clips.append(list(c[:1]) + [mapping[c[1]]] + list(c[2:]))
    new_modes = {}
    for r, e in modes.items():
        if r in mapping:
            new_modes[mapping[r]] = [mapping[r]] + list(e[1:])
    if tracks is not None:
        new_modes[header_i] = [header_i, "audio", -1, -1]  # bus insert filled below
    new_flags = {}
    for r, g in flags.items():
        if r in mapping:
            new_flags[mapping[r]] = [mapping[r], g[1], g[2]]
    for r in (sel if tracks is not None else children):
        if tracks is not None:
            new_flags[mapping[r]] = [mapping[r], 1, 0]
        else:
            new_flags.pop(mapping[r], None)
    stored = _stored_names(proj)
    new_tracks = []
    for i, r in enumerate(new_rows):
        if r == HEADER:
            new_tracks.append([i, folder, False])
        else:
            nm, mt = stored.get(r, ("", False))
            if nm or mt:      # native sparsifies playlistTracks (ProjectFile.cpp:3827)
                new_tracks.append([i, nm, mt])   # -- empty rows must not be listed

    # --- mixer routing ------------------------------------------------------------
    ops: list[dict] = []
    bus: int | None = None
    if tracks is not None:
        used = {insert_of(r) for r in range(n_rows)} | {0}
        used |= {c.get("mixer") for c in channels if isinstance(c, dict)}
        used.discard(None)
        for i in range(1, len(mixer)):
            if i not in used and not entry(i).get("sends") and not entry(i).get("toMaster"):
                bus = i
                break
        if bus is None:
            return {"error": "no_free_insert",
                    "detail": "every mixer insert is in use -- free one (or route via lynx_patch)"}
        new_modes[header_i][2] = bus
        ops.append({"op": "replace", "path": f"/mixer/{bus}/name", "value": folder})
        for m2 in dict.fromkeys(insert_of(r) for r in sel):
            if m2 is None or m2 == bus:
                continue
            if entry(m2).get("toMaster") is False or entry(m2).get("sends"):
                return {"error": "invalid",
                        "detail": f"mixer {m2} is already routed to a bus -- ungroup first"}
            ops.append({"op": "add", "path": f"/mixer/{m2}/toMaster", "value": False})
            ops.append({"op": "add", "path": f"/mixer/{m2}/sends", "value": [[bus, 1.0]]})
    else:
        bus = bus_h
        for m2 in dict.fromkeys(insert_of(r) for r in sel):
            if m2 is None or m2 == bus:
                continue
            kept = [s for s in (entry(m2).get("sends") or [])
                    if isinstance(s, list) and len(s) >= 1 and s[0] != bus]
            ops.append({"op": "add", "path": f"/mixer/{m2}/sends", "value": kept})
            if not kept and entry(m2).get("toMaster") is False:
                ops.append({"op": "add", "path": f"/mixer/{m2}/toMaster", "value": True})

    ops = ([{"op": "add", "path": "/playlist", "value": new_clips},
            {"op": "add", "path": "/playlistTrackModes",
             "value": [e for _, e in sorted(new_modes.items())]},
            {"op": "add", "path": "/playlistTrackGroups",
             "value": [g for _, g in sorted(new_flags.items()) if g[1] or g[2]]},
            {"op": "add", "path": "/playlistTracks", "value": new_tracks}] + ops)

    result = _write("project.edit", {"patch": ops}, snapshot=True)
    if isinstance(result, dict) and result.get("error"):
        return result
    moved = [{"from": r, "to": mapping[r]} for r in sorted(sel) if r in mapping]
    return _cap(dict(result, header=header_i if tracks is not None else ungroup,
                     bus=bus, folder=folder, moved=moved))


@mcp.tool()
def lynx_markers(action: str = "list", tick: int | None = None,
                 seconds: float | None = None, name: str | None = None,
                 index: int | None = None,
                 arrangement: int = 0) -> dict[str, Any]:
    """Time markers of an arrangement: list | add | move | remove.

    LYNX stores them in arrangements[i].markers as rows
    [tick, name, numerator, denominator(, action)] sorted by tick (numerator
    0 = a plain marker, else a time signature marker) -- this tool builds and
    re-sorts that shape server-side, so the patch survives LYNX' round-trip
    check without the client knowing it. Position as `tick` or `seconds`
    (converted with bpm x status ppq -- for stems whose onset you measured in
    seconds). add: `name` defaults to the next free number; move: `index`
    plus new tick/seconds and/or `name`; remove: `index`. Marker notes
    (markerNotes) travel with their marker; markers carrying an action
    (Key/Scale) are listed but never edited. list answers WITHOUT a write;
    the others are ONE project.edit = ONE undo (the full read runs here).
    Reply: markers [{index, tick, seconds, bar, beat, name}], revision."""
    if action not in ("list", "add", "move", "remove"):
        return {"error": "invalid", "detail": "action: list|add|move|remove"}
    if tick is not None and seconds is not None:
        return {"error": "invalid", "detail": "give tick or seconds -- not both"}
    if tick is not None and (isinstance(tick, bool) or not isinstance(tick, int)
                             or tick < 0):
        return {"error": "invalid", "detail": "tick must be an integer >= 0"}
    if seconds is not None and (isinstance(seconds, bool)
                                or not isinstance(seconds, (int, float)) or seconds < 0):
        return {"error": "invalid", "detail": "seconds must be a number >= 0"}
    if index is not None and (isinstance(index, bool) or not isinstance(index, int)
                              or index < 0):
        return {"error": "invalid", "detail": "index must be an integer >= 0"}
    if name is not None and (not isinstance(name, str) or not name.strip()):
        return {"error": "invalid", "detail": "name must be a non-empty string"}
    if isinstance(arrangement, bool) or not isinstance(arrangement, int) or arrangement < 0:
        return {"error": "invalid", "detail": "arrangement must be an index >= 0"}
    try:
        proj, meta = _lynx().project_read_full(max_pages=SUMMARY_PAGES)
        _fence.observe_snapshot(meta)
    except Exception as exc:
        return _fail(exc)
    st = _read("status")
    if isinstance(st, dict) and st.get("error"):
        return st
    tps = float(st.get("bpm", proj.get("bpm", 120.0))) / 60.0 * (st.get("ppq") or 960)
    bar_ticks = int(st.get("barTicks", 3840)) or 3840
    beats = int(st.get("beatsPerBar", 4)) or 4
    if seconds is not None:
        tick = round(float(seconds) * tps)

    arrs = proj.get("arrangements")
    if arrs is None:
        arrs = []
    if not isinstance(arrs, list):
        return {"error": "invalid", "detail": "the arrangements key is not a list"}
    if arrangement >= len(arrs) and arrangement > 0:
        return {"error": "invalid",
                "detail": f"no arrangement {arrangement} (the project has {len(arrs)})"}
    ent = arrs[arrangement] if arrangement < len(arrs) else None
    if ent is not None and not isinstance(ent, dict):
        return {"error": "invalid", "detail": f"arrangement {arrangement} is not an object"}

    rows: list[list] = []
    for k, m in enumerate((ent or {}).get("markers") or []):
        if (not isinstance(m, list) or not 4 <= len(m) <= 5
                or not isinstance(m[0], int) or not isinstance(m[1], str)
                or not isinstance(m[2], int) or not isinstance(m[3], int)):
            return {"error": "invalid",
                    "detail": f"marker {k} is not [tick, name, num, denom(, action)]"
                              " -- see lynx_describe() documentShapes"}
        if len(m) == 5 and m[4] != 0 and action != "list":
            return {"error": "invalid",
                    "detail": f"marker {k} carries an action (Key/Scale) -- "
                              "lynx_markers never edits those (use lynx_patch)"}
        rows.append(list(m[:4]))
    notes_raw = ent.get("markerNotes") if ent else None
    if isinstance(notes_raw, list) and action != "list" and any(
            not isinstance(n, list) or len(n) < 2 or not isinstance(n[0], int)
            for n in notes_raw):
        return {"error": "invalid",
                "detail": "the markerNotes are not [[markerIndex, text], ...]"}
    notes = ([[n[0], n[1]] for n in notes_raw] if isinstance(notes_raw, list) else [])

    def shown() -> list[dict]:
        return [{"index": k, "tick": m[0], "name": m[1],
                 "seconds": round(m[0] / tps, 4),
                 "bar": 1 + m[0] // bar_ticks,
                 "beat": 1 + (m[0] % bar_ticks) * beats // bar_ticks,
                 **({"meter": f"{m[2]}/{m[3]}"} if m[2] else {})}
                for k, m in enumerate(rows)]

    if action == "list":
        return _cap({"action": "list", "count": len(rows),
                     "markers": shown(), "arrangements": len(arrs)})

    if action == "add":
        if tick is None:
            return {"error": "invalid", "detail": "add needs a position: tick or seconds"}
        taken = {m[1] for m in rows}
        nm = (name.strip() if name
              else next(str(k) for k in range(1, 100000) if str(k) not in taken))
        rows.append([tick, nm, 0, 4])
        order = sorted(range(len(rows)), key=lambda k: rows[k][0])
        rows = [rows[k] for k in order]
        old2new = {k: j for j, k in enumerate(order)}
        notes = [[old2new[n[0]], n[1]] for n in notes if n[0] in old2new]
    elif action == "move":
        if index is None:
            return {"error": "invalid", "detail": "move needs the marker index"}
        if index >= len(rows):
            return {"error": "invalid",
                    "detail": f"no marker {index} (there are {len(rows)})"}
        if tick is None and name is None:
            return {"error": "invalid", "detail": "move needs a new tick/seconds or name"}
        m = rows[index]
        rows[index] = [m[0] if tick is None else tick,
                       m[1] if name is None else name.strip(), m[2], m[3]]
        order = sorted(range(len(rows)), key=lambda k: rows[k][0])
        rows = [rows[k] for k in order]
        old2new = {k: j for j, k in enumerate(order)}
        notes = [[old2new[n[0]], n[1]] for n in notes if n[0] in old2new]
    else:  # remove
        if index is None:
            return {"error": "invalid", "detail": "remove needs the marker index"}
        if index >= len(rows):
            return {"error": "invalid",
                    "detail": f"no marker {index} (there are {len(rows)})"}
        rows.pop(index)
        notes = [[n[0] - (1 if n[0] > index else 0), n[1]]
                 for n in notes if n[0] != index]

    ops: list[dict] = []
    collapsed = False
    path_m = f"/arrangements/{arrangement}/markers"
    if rows:
        if ent is None:
            ops.append({"op": "add", "path": "/arrangements",
                        "value": [{"name": "Arrangement 1", "markers": rows}]})
        else:
            ops.append({"op": "add", "path": path_m, "value": rows})
    else:  # the native writer omits empty markers -- keep it that way
        if ent is None or "markers" not in ent:
            return {"error": "invalid", "detail": "there are no markers to remove"}
        extra = {k for k in ent if k not in ("markers", "markerNotes")}
        if len(arrs) == 1 and not (extra - {"name"}) \
                and ent.get("name", "Arrangement 1") == "Arrangement 1":
            collapsed = True   # the whole arrangements key collapses with it
            ops.append({"op": "remove", "path": "/arrangements"})
        else:
            ops.append({"op": "remove", "path": path_m})
    if isinstance(notes_raw, list) and not collapsed:
        if notes and notes != [[n[0], n[1]] for n in notes_raw]:
            ops.append({"op": "add", "path": f"/arrangements/{arrangement}/markerNotes",
                        "value": notes})
        elif not notes and "markerNotes" in (ent or {}):
            ops.append({"op": "remove", "path": f"/arrangements/{arrangement}/markerNotes"})

    result = _write("project.edit", {"patch": ops}, snapshot=True)
    if isinstance(result, dict) and result.get("error"):
        return result
    return _cap(dict(result, action=action, count=len(rows), markers=shown()))


# --- Transport & history --------------------------------------------------------

@mcp.tool()
def lynx_transport(action: str) -> dict[str, Any]:
    """Start/stop playback: action play|stop (transport.*).

    play uses the current song/pattern mode; stop also works with a stale
    fence (documented) and aborts recording."""
    if action == "stop":
        args = ({"expectedProjectId": _fence.state.project_id,
                 "expectedEpoch": _fence.state.control_epoch,
                 "expectedRevision": _fence.state.revision}
                if _fence.state.fresh else {})
        try:
            result = _lynx().request("transport.stop", args)
            _fence.observe(**{k2: result.get(k1) for k1, k2 in
                              (("projectId", "project_id"),
                               ("controlEpoch", "control_epoch"),
                               ("revision", "revision"))})
            return _cap(result)
        except Exception as exc:
            return _fail(exc)
    if action == "play":
        return _write("transport.play", {})
    return {"error": "invalid", "detail": "action: play|stop"}


@mcp.tool()
def lynx_history(action: str, expected_device_state_hash: str | None = None) -> dict[str, Any]:
    """Native undo/redo (history.*), no per-client selective reverting.

    Ownership of the topmost step is required -- foreign UI steps belong to the
    user. Check canUndo/canRedo in lynx_session.
    expectedDeviceStateHash (from lynx_device_state): guard against restoring
    after unrelated opaque device changes."""
    if action not in ("undo", "redo"):
        return {"error": "invalid", "detail": "action: undo|redo"}
    return _write(f"history.{action}",
                  _clean(expectedDeviceStateHash=expected_device_state_hash))


# --- Audio export (headless, without touching the running instance) -----------

EXPORT_FORMATS = ("wav", "flac", "ogg", "mp3", "aif", "m4a")
EXPORT_TIMEOUT_MAX = 600


def _num(s: str | None) -> float | None:
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _clip_crop(c: list, start: int, end: int | None) -> list | None:
    """Crop one playlist clip [pattern, track, start, length, offset, kind, source, ...]
    to the range [start, end); None = it drops out entirely, [] = empty.
    Offset and length follow the crop (audio/pattern/automation use the same
    tick value), the way LYNX makeRenderSong does it for a selection."""
    if len(c) < 7 or not all(isinstance(c[i], int) for i in (2, 3, 4)):
        return None
    s, length, off = c[2], c[3], c[4]
    if length <= 0 or s + length <= start or (end is not None and s >= end):
        return []
    if s < start:
        off += start - s
        length -= start - s
        s = start
    if end is not None and s + length > end:
        length = end - s
    c = list(c)
    c[2], c[3], c[4] = s - start, length, off
    return c


def _clips_crop(items: list, start: int, end: int | None) -> list | None:
    """Crop a clip list; None if an entry is unexpectedly shaped."""
    out = []
    for c in items:
        if not isinstance(c, list):
            return None
        r = _clip_crop(c, start, end)
        if r is None:
            return None
        if r:
            out.append(r)
    return out


def _crop_project(project: dict, start: int, end: int | None) -> tuple[
        dict, int | None]:
    """Trim the snapshot document to [start, end) (PPQ 960). Returns the trimmed
    copy and the number of clips left inside the range
    (None = unknown document shape -> better to pass it through untrimmed)."""
    pl = project.get("playlist")
    if not isinstance(pl, list):
        return project, None
    clips = _clips_crop(pl, start, end)
    if clips is None:
        return project, None
    out = dict(project)
    out["playlist"] = clips
    arrs = project.get("arrangements")
    if isinstance(arrs, list):  # other arrangements with clips likewise
        new_arrs = []
        for a in arrs:
            if isinstance(a, dict) and isinstance(a.get("clips"), list):
                ac = _clips_crop(a["clips"], start, end)
                if ac is None:
                    return project, None
                a = dict(a, clips=ac)
            new_arrs.append(a)
        out["arrangements"] = new_arrs
    autos = project.get("automations")
    if isinstance(autos, list) and (start or end is not None):
        new_autos = []
        for a in autos:  # points: drop outside the range, relativise the ticks
            if isinstance(a, dict) and isinstance(a.get("points"), list):
                pts = []
                for pt in a["points"]:
                    if (isinstance(pt, list) and pt
                            and isinstance(pt[0], (int, float))):
                        if pt[0] < start or (end is not None
                                             and pt[0] > end):
                            continue  # (no edge interpolation, see docstring)
                        pt = list(pt)
                        pt[0] -= start
                    pts.append(pt)
                a = dict(a, points=pts)
            new_autos.append(a)
        out["automations"] = new_autos
    return out, len(clips)


@mcp.tool()
def lynx_export(format: str = "wav", sample_rate: int | None = None,
                timeout_s: int = 120, start_ticks: int | None = None,
                end_ticks: int | None = None, out_dir: str | None = None,
                filename: str | None = None) -> dict[str, Any]:
    """Render the current session to audio offline (lynx_export).

    Chain: project.read (full read) -> native .lynx in the work folder ->
    LYNX.exe --export as a new, windowless process. The running instance
    is not changed (the export branch leaves LYNX initialise before the
    remote-control listener); only the read requires stopped playback.
    Formats: wav/flac/aif 24 bit, mp3 320 kbit/s, m4a AAC 192 kbit/s;
    sample_rate (8000-384000) only applies to wav. LYNX.exe path: env
    LYNX_EXE, otherwise the installation search. A timeout aborts the export
    process -- the output file may be incomplete, then check (lynx_status,
    file size), never blindly repeat. A silent render counts as an
    error (silent:true with a reason); the WAV file still exists.
    start_ticks/end_ticks (PPQ 960, 1 bar 4/4 = 3840) export only this range:
    the cut is applied in the snapshot (playlist clips, arrangements,
    automation points -- without edge interpolation); the instance and its
    selection stay untouched; without end_ticks up to the end of the song.
    An empty range gives empty_range, without an export process.
    With LYNX in demo mode (--demo) a whole-song render goes live through
    file.export instead (reply path:"live", peakDb) -- no second process; the
    offline chain below is the fallback for ranges and sample_rate.
    out_dir (absolute, ~ allowed) writes the audio into that folder instead of
    the default work folder -- a path the policies can reach instead of a
    hard-coded one; filename sets the name (without path/extension). Only the
    audio lands there, work files stay in the work folder."""
    if format not in EXPORT_FORMATS:
        return {"error": "invalid",
                "detail": f"format: {'|'.join(EXPORT_FORMATS)}"}
    if sample_rate is not None and not 8000 <= int(sample_rate) <= 384000:
        return {"error": "invalid", "detail": "sample_rate 8000..384000"}
    try:
        target = _dir_arg(out_dir)
        custom = _name_arg(filename)
    except ValueError as exc:
        return {"error": "invalid", "detail": str(exc)}
    start = int(start_ticks or 0)
    end = None if end_ticks is None else int(end_ticks)
    if start < 0 or (end is not None and end <= start):
        return {"error": "invalid",
                "detail": "start_ticks >= 0, end_ticks > start_ticks"}
    timeout_s = max(5, min(int(timeout_s), EXPORT_TIMEOUT_MAX))
    if start == 0 and end is None and sample_rate is None:
        # Demo mode renders the whole song in the running instance (file.export)
        # -- faster and truer than the offline chain; ranges/SR stay headless.
        desc = _read("api.describe")
        st = _read("status") if "error" not in desc else {}
        if ("file.export" in (desc.get("operations") or [])
                and st.get("songMode", True)
                and not st.get("playing") and not st.get("recording")):
            out = _dir_arg(out_dir) / ((_name_arg(filename) or
                                        f"export-{st.get('projectId', 'live')}"
                                        f"-r{st.get('revision', 0)}") + "." + format)
            out.parent.mkdir(parents=True, exist_ok=True)
            r = _demo_call("file.export",
                           {"format": "aiff" if format == "aif" else format,
                            "path": str(out)}, timeout_s=timeout_s + 5)
            live: dict[str, Any] = {"path": "live", "format": format}
            if isinstance(r, dict) and "error" not in r:
                live.update(ok=True, file=r.get("file"), bytes=r.get("bytes"),
                            seconds=r.get("seconds"), peakDb=r.get("peakDb"))
                if r.get("peakDb") is not None and float(r["peakDb"]) <= -60.0:
                    live["silent"] = True
                    live["hint"] = ("render below -60 dBFS: the project plays "
                                    "nothing -- the file exists, but it is silent.")
            elif isinstance(r, dict) and r.get("error") == "uncertain":
                # the watchdog cut off before the render answered -- file.export
                # itself kept running in the app: wait for the finished file
                if _await_file(out, timeout_s):
                    live.update(ok=True, file=str(out),
                                bytes=out.stat().st_size,
                                note="LYNX's 5 s watchdog cut the answer off; "
                                     "the render finished on disk (peak not "
                                     "measured)")
                else:
                    live.update(ok=False, error="uncertain", uncertain=True,
                                file=str(out) if out.exists() else None,
                                detail="the render did not settle within "
                                       f"{timeout_s}s -- check the app and the "
                                       "file, never repeat blindly")
            elif isinstance(r, dict):
                live.update(ok=False, error=r.get("error"),
                            detail=r.get("detail"), uncertain=r.get("uncertain", False))
                if r.get("error") == "TimeoutError":
                    live["file"] = str(out) if out.is_file() else None
                    live["detail"] += (" -- LYNX may still be rendering; do not "
                                       "repeat blindly.")
            return _cap(live)
    try:
        project, meta = _lynx().project_read_full(
            max_pages=2048, page_limit=65536)
    except Exception as exc:
        return _fail(exc)
    _fence.observe_snapshot(meta)
    if start or end is not None:
        project, left = _crop_project(project, start, end)
        if left == 0:
            return {"error": "empty_range", "range": [start, end],
                    "detail": "no clip inside the range -- was the selection too "
                              "far ahead/behind? (clips: lynx_read "
                              "scope=playlist)"}
    else:
        left = None
    exe = testhost._exe_path()
    if exe is None or not exe.is_file():
        return {"error": "no_exe",
                "detail": "LYNX.exe not found -- set the path via the LYNX_EXE "
                          "variable (setx LYNX_EXE \"C:\\path\\to\\LYNX.exe\") "
                          "or a portable installation: see README"}
    work = _dir_arg(None)        # work folder = default (not the target)
    work.mkdir(parents=True, exist_ok=True)
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        return {"error": "invalid", "detail": f"out_dir cannot be created: {exc}"}
    stem = f"export-{meta['projectId']}-r{meta['revision']}"
    if start or end is not None:
        stem += f"-{start}x{end if end is not None else 'e'}"
    proj_file = work / (stem + ".lynx")  # work file: always the work folder
    proj_file.write_text(json.dumps(project, ensure_ascii=False),
                         encoding="utf-8")
    out = target / ((custom or stem) + "." + format)
    args = [str(exe), "--export", str(proj_file), str(out)]
    if sample_rate is not None and format == "wav":
        args += ["--rate", str(int(sample_rate))]
    try:
        proc = subprocess.run(args, capture_output=True, text=True,
                              timeout=timeout_s, cwd=str(exe.parent),
                              check=False)  # the return code is judged by us
    except subprocess.TimeoutExpired:
        return {"error": "timeout", "uncertain": True,
                "detail": f"export process aborted after {timeout_s}s -- "
                          f"{out} may be incomplete"}
    report = {}
    rtxt = Path(str(out) + ".txt")          # LYNX writes <output>.txt
    if rtxt.is_file():
        for line in rtxt.read_text(encoding="utf-8", errors="replace").splitlines():
            key, _, val = line.partition("=")
            if key in ("result", "peak", "song_seconds"):
                report[key] = val.strip()
        try:  # the report is a work file -- it does not belong in the target dir
            rtxt.replace(work / (stem + "." + format + ".txt"))
        except OSError:
            pass
    result = report.get("result", "")
    exists = out.is_file()
    ok = proc.returncode == 0 and exists
    r: dict[str, Any] = {"ok": ok, "format": format,
                         "file": str(out) if exists else None,
                         "bytes": out.stat().st_size if exists else 0,
                         "seconds": _num(report.get("song_seconds")),
                         "peak": _num(report.get("peak"))}
    if start or end is not None:
        r["range"] = [start, end]
        if left is None:
            r["range_note"] = ("unknown playlist shape -- the range was "
                               "not trimmed, the whole song was rendered")
    if not ok:
        r["detail"] = (result.removeprefix("ERROR ").strip()
                       or f"LYNX.exe exit {proc.returncode}")
        if "silent" in result.lower():
            r["silent"] = True
            r["hint"] = ("render below -60 dBFS: the project plays nothing "
                         "(patterns/clips empty or muted) -- the file "
                         "exists, but it is silent.")
        elif exists:
            r["hint"] = "aborted after the render started -- file incomplete, " \
                        "check the state instead of repeating."
    elif not exists:
        r["detail"] = "LYNX reports success but the output file is missing"
    return r


# --- Files (no op) --------------------------------------------------------------

@mcp.tool()
def lynx_project_create(out_dir: str | None = None, filename: str | None = None,
                        audio_files: list[str] | None = None, bpm: float = 120.0,
                        beats_per_bar: int = 4, overwrite: bool = False) -> dict[str, Any]:
    """Write a new native .lynx project file (lynx-json/1) to disk.

    The protocol has no project.new and no asset import, but LYNX opens
    hand-written projects and repairs their audio clips on load -- so this
    tool creates the file locally: empty project, or one audio track per
    file in `audio_files` (an `audioClip` channel + audio playlist clip at
    tick 0, length from the file header at `bpm`; wav/aif/flac measurable,
    others answer `invalid`). The files stay in place and are streamed --
    do not move them. The project's display name is the file stem.
    out_dir (absolute, ~ allowed) defaults to the work folder; filename is a
    plain stem (max 96 characters); together they give <file>.lynx. An
    existing file answers `exists` unless overwrite=true. Nothing launches:
    open it with `lynx_host(action="start", project=...)` where host control
    is enabled, otherwise with the testhost CLI (see the skill). Reply: file,
    tracks, bpm, clips[]."""
    try:
        target_dir = _dir_arg(out_dir)
        stem = _name_arg(filename)
    except ValueError as exc:
        return {"error": "invalid", "detail": str(exc)}
    target = target_dir / ((stem or "new-project") + ".lynx")
    if target.exists() and not overwrite:
        return {"error": "exists", "file": str(target),
                "detail": "the project file is already there -- pick another "
                          "filename or set overwrite=true (this never edits "
                          "in place, it would replace the whole project)"}

    files: list[Path] = []
    for raw in (audio_files or []):
        p = Path(str(raw)).expanduser()
        if not p.is_absolute():
            return {"error": "invalid",
                    "detail": f"audio_files must be absolute paths: {raw}"}
        if not p.is_file():
            return {"error": "invalid", "detail": f"no such file: {p}"}
        if p.suffix.lower() not in project.SAMPLE_EXTENSIONS:
            return {"error": "invalid",
                    "detail": f"not an audio file LYNX loads: {p.name} "
                              f"({'|'.join(e[1:] for e in project.SAMPLE_EXTENSIONS)})"}
        files.append(p)

    try:
        doc, clips = project.build_project(files, bpm=bpm, beats_per_bar=beats_per_bar)
    except ValueError as exc:
        return {"error": "invalid", "detail": str(exc)}

    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    except OSError as exc:
        return {"error": "invalid", "detail": f"cannot write: {exc}"}
    return {"ok": True, "file": str(target), "project": target.stem,
            "tracks": len(files), "bpm": float(doc["bpm"]),
            "beatsPerBar": doc["beatsPerBar"], "clips": clips}


# --- Host control (testhost as a tool, env-gated) -------------------------------

@mcp.tool()
def lynx_host(action: str = "status", exe: str | None = None,
              project: str | None = None, demo: bool = False,
              force: bool = False, timeout_s: float = 30.0) -> dict[str, Any]:
    """Start/stop/inspect the test instance through the testhost (opt-in).

    Off unless the server was launched with env LYNX_MCP_ALLOW_HOST=1 --
    without it every action answers error host_disabled. This is the one
    deliberate exception to the rule that the server never touches the LYNX
    process. action=status: pure read (own instance, exe, discovery).
    action=start: launches LYNX detached with Remote Control forced; an
    already-running own instance answers already_running, a foreign live
    instance answers foreign_running (never a second LYNX). demo=true adds
    --demo (the demo-mode tools need it); project = absolute existing .lynx
    file to open at startup (it must be the first argument, the tool keeps
    that order). timeout_s bounds the wait for the discovery file.
    action=stop: terminates ONLY the instance testhost started itself
    (PID state file + image-name check) -- never a LYNX the user opened;
    force=true cuts hard, otherwise a stuck dialog reports uncertain.
    Never repeats a start blindly after an uncertain answer -- check status."""
    if action not in ("start", "stop", "status"):
        return {"error": "invalid",
                "detail": "action must be start|stop|status"}
    if os.environ.get("LYNX_MCP_ALLOW_HOST", "") not in ("1", "true", "yes"):
        return {"error": "host_disabled",
                "detail": "host control is off -- launch the server with env "
                          "LYNX_MCP_ALLOW_HOST=1 to allow lynx_host (see "
                          "README); meanwhile: python -m lynx_mcp.testhost "
                          f"{action}"}
    if action == "stop":
        r = testhost.stop(force=force, timeout=min(120.0, max(5.0, timeout_s)))
        _fence.mark_stale("host-stop")   # any connection died with it
        return r
    if action == "status":
        return testhost.status()
    if project is not None:
        try:
            p = _abs_project_path(project, (".lynx",))
        except ValueError as exc:
            return {"error": "invalid", "detail": str(exc)}
        if not p.is_file():
            return {"error": "invalid", "detail": f"no such file: {p}"}
        project = str(p)
    r = testhost.start(exe=exe, project_file=project, demo=demo,
                       timeout=min(600.0, max(5.0, timeout_s)))
    if r.get("started") or r.get("already_running"):
        _fence.mark_stale("host-start")  # a new project needs a fresh read
    return r
