"""M2 tests: the tool surface of server.py against the mock listener.

Checks the security semantics, not the wire format (test_client covers that):
- writes get the fence filled in server-side; no request without a fresh read
- read ops must NOT send the expected* fields (LYNX rejects them)
- project.edit demands a real snapshot from the last full read
- parameter, playlist and control guards stop invalid calls before the socket
- lynx_export: snapshot -> .lynx -> pseudo-LYNX process (report parsing)
"""

import json
import subprocess
from pathlib import Path

import pytest

from lynx_mcp import client, fence, server

from .mock_lynx import MockLynx, make_read_pages

TRIPLE = {"projectId": "proj-1", "controlEpoch": "epoch-1", "revision": 7}


@pytest.fixture
def mock(tmp_path, monkeypatch):
    m = MockLynx()
    m.start()
    m.write_discovery(tmp_path / "connection.json")
    monkeypatch.setenv("LYNX_CONTROL_DISCOVERY", str(tmp_path / "connection.json"))
    monkeypatch.setattr(server, "_client", client.LynxClient(
        client.default_discovery_path()))
    monkeypatch.setattr(server, "_fence", fence.Fence())
    # Almost every op replies with identity plus empty extra fields
    m.respond("status", dict(TRIPLE))
    m.respond("api.describe", dict(TRIPLE, operations=["status"], capabilities={}))
    m.respond("session.inspect", dict(TRIPLE, channels=[], mixer=[], patterns=[]))
    for op in ("transport.play", "transport.stop", "history.undo", "history.redo",
               "tempo.set", "mixer.set", "channel.set", "channel.create",
               "instrument.replace", "effect.load", "effect.remove",
               "playlist.edit", "plugin.parameters_set", "pattern.create",
               "pattern.clone", "pattern.set", "pattern.replace_notes",
               "project.edit", "device.state", "changes"):
        m.respond(op, dict(TRIPLE))
    yield m
    m.stop()


def _last(mock, op):
    reqs = [r for r in mock.requests if r["op"] == op]
    return reqs[-1]["args"]


def test_status_observes_fence(mock):
    r = server.lynx_status()
    assert r["revision"] == 7
    assert server._fence.state.project_id == "proj-1"


def test_write_requires_fresh_state(mock):
    r = server.lynx_tempo_set(140.0)
    assert r["error"] == "stale_fence"
    assert mock.requests == []          # nichts ging raus
    server.lynx_status()                # Zustand holen
    assert server.lynx_tempo_set(140.0) == dict(TRIPLE)
    args = _last(mock, "tempo.set")
    assert args == {"bpm": 140.0, "expectedProjectId": "proj-1",
                    "expectedEpoch": "epoch-1", "expectedRevision": 7}


def test_read_ops_never_carry_fence_fields(mock):
    server.lynx_status()
    server.lynx_session()
    server.lynx_device_state()
    server.lynx_catalog("instruments", offset=2, limit=5)
    sess_args = _last(mock, "session.inspect")
    assert "expectedProjectId" not in sess_args
    cat = [r for r in mock.requests if r["op"] == "instrument.catalog"][-1]
    assert cat["args"] == {"offset": 2, "limit": 5}


def test_changed_error_stales_fence_and_blocks_writes(mock):
    server.lynx_status()
    mock.error("mixer.set", "project changed", "changed")
    r = server.lynx_mixer_set(0, volume=0.5)
    assert r["error"] == "changed"
    r = server.lynx_channel_set(1, muted=True)   # next write without a new read
    assert r["error"] == "stale_fence"


def test_control_tools_need_at_least_one_value(mock):
    server.lynx_status()
    assert server.lynx_mixer_set(0)["error"] == "invalid"
    assert server.lynx_channel_set(2)["error"] == "invalid"
    assert mock.requests[-1]["op"] == "status"   # no requests from the guards


def test_plugin_parameters_validates_before_wire(mock):
    server.lynx_status()
    assert server.lynx_plugin_parameters({}, [{"index": 0, "value": 0.5}])["error"] == "invalid"
    assert server.lynx_plugin_parameters({"kind": "instrument"}, [])["error"] == "invalid"
    server.lynx_plugin_parameters(
        {"kind": "effect", "mixerIndex": 0, "effectIndex": 0},
        [{"index": 1, "value": 0.25, "expectedValue": 0.3}])
    args = _last(mock, "plugin.parameters_set")
    assert args["target"] == {"kind": "effect", "mixerIndex": 0, "effectIndex": 0}
    assert args["parameters"][0]["expectedValue"] == 0.3


def test_playlist_edit_count_guard(mock):
    server.lynx_status()
    assert server.lynx_playlist_edit([])["error"] == "invalid"
    assert server.lynx_playlist_edit([{"action": "remove", "clipId": "c"}]) == dict(TRIPLE)


def test_patch_needs_snapshot_from_full_read(mock):
    server.lynx_status()                      # Fence frisch, # fence fresh, but no snapshot
    r = server.lynx_patch([{"op": "replace", "path": "/bpm", "value": 140}])
    assert r["error"] == "no_snapshot"
    doc = json.dumps({"bpm": 130.0}).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_read(scope="summary")
    assert r["tempo"]["bpm"] == 130.0
    assert server.lynx_patch([{"op": "test", "path": "/bpm", "value": 130.0}]) == dict(TRIPLE)
    args = _last(mock, "project.edit")
    assert args["snapshotId"] == "snap-mock-1"
    # snapshot is consumed: a second patch without a new read -> no_snapshot
    assert server.lynx_patch([{"op": "test", "path": "/x", "value": 1}])["error"] == "no_snapshot"


def test_transport_stop_works_without_fresh_fence(mock):
    r = server.lynx_transport("stop")          # no read before this
    assert "error" not in r
    assert _last(mock, "transport.stop") == {}
    assert r["revision"] == 7


def test_changes_gap_marks_stale(mock):
    server.lynx_status()
    mock.respond("changes", dict(TRIPLE, gap=True, changes=[], hasMore=False))
    r = server.lynx_changes(from_revision=1)
    assert r["gap"] is True and "hint" in r
    assert server.lynx_pattern_set(0, name="X")["error"] == "stale_fence"


def test_notes_replace_guards(mock):
    server.lynx_status()
    assert server.lynx_notes_replace(pattern_index=0)["error"] == "invalid"
    assert server.lynx_notes_replace(pattern_index=0,
                                     notes=[{"k": 1}] * 2001)["error"] == "limit"
    server.lynx_notes_replace(pattern_index=1, notes=[{"start": 0}])
    args = _last(mock, "pattern.replace_notes")
    assert args["index"] == 1 and len(args["notes"]) == 1


def test_summary_sets_fence_and_snapshot_together(mock):
    doc = json.dumps({"bpm": 120.0,
                      "patterns": [{"name": "A"}, {"name": "B"}]}).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_read(scope="summary")
    assert r["collections"]["patterns"]["count"] == 2
    assert r["fence"]["revision"] == 7
    assert server._fence.state.snapshot_id == "snap-mock-1"
    # write after a summary read: the fence fields come along automatically
    server.lynx_pattern_create(name="C")
    args = _last(mock, "pattern.create")
    assert args["expectedRevision"] == 7 and args["name"] == "C"


def test_large_reply_is_capped_not_dumped(mock):
    server.lynx_status()
    mock.respond("session.inspect", dict(TRIPLE, blob="x" * (server.MAX_REPLY_CHARS + 10)))
    r = server.lynx_session()
    assert r.get("truncated") is True and "lynx_snapshot" in r["hint"]


def test_out_dir_prefers_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LYNX_MCP_OUT_DIR", str(tmp_path / "elsewhere"))
    assert server.out_dir() == tmp_path / "elsewhere"


def test_out_dir_falls_back_to_localappdata_outside_checkout(tmp_path, monkeypatch):
    # simulate a uvx run: Lynx_mcp in site-packages without a pyproject.toml
    monkeypatch.delenv("LYNX_MCP_OUT_DIR", raising=False)
    monkeypatch.setattr(server, "__file__",
                        str(tmp_path / "site-packages" / "lynx_mcp" / "server.py"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "lap"))
    assert server.out_dir() == tmp_path / "lap" / "lynx-mcp" / "out"


# --- lynx_export: chain without a real LYNX (pseudo process) -----------------

class _Proc:
    def __init__(self, returncode): self.returncode = returncode


_REAL_RUN = subprocess.run   # client._info() checks the listener pid through tasklist


def _export_only(fake):
    """Patch for subprocess.run: LYNX calls go to the fake, everything real
    (such as tasklist) keeps using the real runner."""
    def run(args, **kw):
        if len(args) > 1 and args[1] == "--export":
            return fake(args, **kw)
        return _REAL_RUN(args, **kw)
    return run


def _export_env(tmp_path, monkeypatch):
    monkeypatch.setenv("LYNX_MCP_OUT_DIR", str(tmp_path / "out"))
    exe = tmp_path / "LYNX.exe"
    exe.write_bytes(b"")
    monkeypatch.setattr(server.testhost, "_exe_path", lambda cli=None: exe)
    mock_pages = json.dumps({"bpm": 120.0}).encode()
    return mock_pages


def test_export_format_guard_before_any_io(mock, tmp_path, monkeypatch):
    monkeypatch.setattr(server.testhost, "_exe_path", lambda cli=None: None)
    r = server.lynx_export("mp4")
    assert r["error"] == "invalid"
    assert mock.requests == []           # nothing went out, neither a read nor a process


def test_export_success_chain(mock, tmp_path, monkeypatch):
    doc = _export_env(tmp_path, monkeypatch)
    seen = {}

    def fake_run(args, **kw):
        seen["args"] = args
        out = Path(args[3])
        out.write_bytes(b"RIFF-dummy")
        Path(str(out) + ".txt").write_text(
            "peak=0.5\nsong_seconds=3.25\nresult=OK\n", encoding="utf-8")
        return _Proc(0)

    monkeypatch.setattr(server.subprocess, "run", _export_only(fake_run))
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("wav")
    assert r["ok"] is True and r["format"] == "wav"
    assert r["seconds"] == 3.25 and r["peak"] == 0.5
    assert Path(r["file"]).is_file()
    # called as: exe --export <native .lynx> <out.wav>
    args = seen["args"]
    assert args[1] == "--export" and args[2].endswith(".lynx") and args[3].endswith(".wav")
    assert json.loads(Path(args[2]).read_text(encoding="utf-8"))["bpm"] == 120.0


def test_export_silent_render_reports_reason(mock, tmp_path, monkeypatch):
    doc = _export_env(tmp_path, monkeypatch)

    def fake_run(args, **kw):
        out = Path(args[3])
        out.write_bytes(b"RIFF-dummy")            # file exists but is silent
        Path(str(out) + ".txt").write_text(
            "peak=0\nsong_seconds=6.23\nresult=ERROR the render is silent"
            " (its peak stays below -60 dBFS)\n", encoding="utf-8")
        return _Proc(1)

    monkeypatch.setattr(server.subprocess, "run", _export_only(fake_run))
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("wav")
    assert r["ok"] is False and r["silent"] is True
    assert "silent" in r["detail"] and r["file"]            # the path stays usable


def test_export_no_exe_after_read(mock, tmp_path, monkeypatch):
    monkeypatch.setenv("LYNX_MCP_OUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(server.testhost, "_exe_path", lambda cli=None: None)
    doc = json.dumps({"bpm": 120.0}).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("wav")
    assert r["error"] == "no_exe" and "LYNX_EXE" in r["detail"]


def test_export_timeout_is_uncertain(mock, tmp_path, monkeypatch):
    doc = _export_env(tmp_path, monkeypatch)

    def hang(args, **kw):
        raise subprocess.TimeoutExpired(cmd=args[0], timeout=kw["timeout"])

    monkeypatch.setattr(server.subprocess, "run", _export_only(hang))
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("ogg")
    assert r["error"] == "timeout" and r["uncertain"] is True


# --- lynx_export: Bereichs-Export (Selection als Snapshot-Schnitt) -------------

def test_export_range_crops_snapshot(mock, tmp_path, monkeypatch):
    _export_env(tmp_path, monkeypatch)
    seen = {}

    def fake_run(args, **kw):
        seen["project"] = json.loads(Path(args[2]).read_text(encoding="utf-8"))
        out = Path(args[3])
        out.write_bytes(b"RIFF-dummy")
        Path(str(out) + ".txt").write_text(
            "peak=0.5\nsong_seconds=4.6\nresult=OK\n", encoding="utf-8")
        return _Proc(0)

    monkeypatch.setattr(server.subprocess, "run", _export_only(fake_run))
    doc = json.dumps({
        "bpm": 130.0,
        "playlist": [
            [0, 0, 0, 526850, 0, 1, 5],      # audio: over both edges
            [1, 5, 2000, 1000, 0, 0, 0],     # pattern: fully inside the range
            [0, 1, 9000, 500, 0, 0, 0],      # pattern: behind end
            [0, 2, 500, 700, 0, 0, 0],       # audio: over start
        ],
        "automations": [{"name": "A", "points": [[0, 0.5], [1500, 0.7],
                                                 [8000, 0.2]]}],
    }).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("wav", start_ticks=1000, end_ticks=5000)
    assert r["ok"] is True and r["range"] == [1000, 5000]
    assert "1000x5000" in r["file"]
    pl = seen["project"]["playlist"]
    assert pl[0] == [0, 0, 0, 4000, 1000, 1, 5]          # gekuerzt, offset folgt
    assert pl[1] == [1, 5, 1000, 1000, 0, 0, 0]          # pushed forward
    assert pl[2] == [0, 2, 0, 200, 500, 0, 0]            # front edge trimmed
    assert seen["project"]["automations"][0]["points"] == [[500, 0.7]]


def test_export_range_start_only(mock, tmp_path, monkeypatch):
    _export_env(tmp_path, monkeypatch)

    def fake_run(args, **kw):
        out = Path(args[3])
        out.write_bytes(b"RIFF-dummy")
        Path(str(out) + ".txt").write_text("peak=0.5\nresult=OK\n",
                                          encoding="utf-8")
        return _Proc(0)

    monkeypatch.setattr(server.subprocess, "run", _export_only(fake_run))
    doc = json.dumps({"playlist": [[0, 0, 1000, 500, 0, 0, 0]]}).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("wav", start_ticks=1200)
    assert r["ok"] is True and r["range"] == [1200, None]
    assert r["seconds"] == 0.5 or r["seconds"] is None   # report without song_seconds


def test_export_empty_range_needs_no_process(mock, tmp_path, monkeypatch):
    _export_env(tmp_path, monkeypatch)
    ran = []
    monkeypatch.setattr(server.subprocess, "run",
                        _export_only(lambda a, **kw: ran.append(a) or _Proc(0)))
    doc = json.dumps({"playlist": [[0, 0, 0, 500, 0, 0, 0]]}).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("wav", start_ticks=10000, end_ticks=20000)
    assert r["error"] == "empty_range" and ran == []


def test_export_range_validation_before_io(mock):
    r = server.lynx_export("wav", start_ticks=5000, end_ticks=5000)
    assert r["error"] == "invalid" and mock.requests == []


# --- lynx_export/lynx_snapshot: target folder as a parameter ------------------------

def _ok_fake(seen=None):
    def fake_run(args, **kw):
        if seen is not None:
            seen.append(args)
        out = Path(args[3])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"RIFF-dummy")
        Path(str(out) + ".txt").write_text("result=OK\npeak=0.5\n",
                                          encoding="utf-8")
        return _Proc(0)
    return fake_run


def test_export_out_dir_target_gets_only_audio(mock, tmp_path, monkeypatch):
    doc = _export_env(tmp_path, monkeypatch)      # work = tmp/out
    monkeypatch.setattr(server.subprocess, "run", _export_only(_ok_fake()))
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    target = tmp_path / "music"
    r = server.lynx_export("wav", out_dir=str(target), filename="preview")
    assert r["ok"] is True
    assert Path(r["file"]) == target / "preview.wav"
    assert list(target.iterdir()) == [target / "preview.wav"]  # report moved along
    assert any(p.name.endswith(".wav.txt") for p in (tmp_path / "out").iterdir())
    assert any(p.suffix == ".lynx" for p in (tmp_path / "out").iterdir())


def test_export_out_dir_relative_rejected_before_io(mock):
    r = server.lynx_export("wav", out_dir="music/target")
    assert r["error"] == "invalid" and mock.requests == []


def test_export_filename_with_path_rejected(mock):
    r = server.lynx_export("wav", filename="folder/preview")
    assert r["error"] == "invalid" and mock.requests == []
    r = server.lynx_export("wav", filename="a..b")
    assert r["error"] == "invalid" and mock.requests == []


def test_snapshot_out_dir_param(mock, tmp_path):
    doc = json.dumps({"bpm": 120.0}).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_snapshot(out_dir=str(tmp_path / "snap"))
    assert Path(r["path"]).parent == tmp_path / "snap"
    assert (tmp_path / "snap").is_dir()
    r = server.lynx_snapshot(out_dir="relative")
    assert r["error"] == "invalid"


# --- lynx_track_names: Spur-Namen aus Clips --------------------------------------

def _names_doc():
    return json.dumps({
        "bpm": 130.0,
        "channels": [{"name": "a", "sample": "D:\\musik\\a.wav"},
                     {"name": "b", "sample": "D:/musik/Becken.wav"},
                     {"name": "c", "sample": ""}],
        "patterns": [{"name": "Pattern 1"}],
        "playlist": [
            [0, 0, 0, 1061920, 0, 1, 0],     # row 0: audio via a.wav
            [0, 1, 0, 960, 0, 1, 1],         # row 1: audio via Becken.wav
            [0, 2, 0, 960, 0, 1, 2],         # row 2: no sample -> nothing
            [0, 3, 0, 960, 0, 0, 0],         # row 3: pattern clip
        ],
        "playlistTrackModes": [[0, "audio", 1, -1], [1, "audio", 2, -1],
                               [2, "audio", 3, -1], [3, "audio", -1, -1]],
        "mixer": [{"name": "Master"}, {"name": "Insert 1"},
                  {"name": "Insert 2"}, {"name": "Insert 3"}],
    }).encode()


def test_track_names_derived_from_clips(mock):
    mock.respond("project.read", make_read_pages(_names_doc(), page_size=64))
    r = server.lynx_track_names()
    assert [a["name"] for a in r["applied"]] == ["a", "Becken", "Pattern 1"]
    assert r["skipped"] == []
    ops = _last(mock, "project.edit")["patch"]
    assert [o["path"] for o in ops] == ["/mixer/1/name", "/mixer/2/name",
                                        "/playlistTracks"]
    assert ops[-1]["value"] == [[0, "a", False], [1, "Becken", False],
                                [2, "", False], [3, "Pattern 1", False]]
    assert all(o["op"] == "replace" for o in ops[:2])
    assert ops[2]["op"] == "add"          # the key may not exist yet in the tree
    assert _last(mock, "project.edit")["snapshotId"] == "snap-mock-1"


def test_track_names_explicit_null_skips_and_dry_run(mock):
    mock.respond("project.read", make_read_pages(_names_doc(), page_size=64))
    r = server.lynx_track_names(names=["Kick", None, "Ghost"], dry_run=True)
    assert r["dryRun"] is True and r["revision"] == 7
    assert r["applied"] == [{"track": 0, "name": "Kick", "target": "mixer/1"},
                            {"track": 2, "name": "Ghost", "target": "mixer/3"}]
    assert not [q for q in mock.requests if q["op"] == "project.edit"]


def test_track_names_invalid_before_any_io(mock):
    too_many: list[str | None] = ["x"] * 501
    assert server.lynx_track_names(names=too_many)["error"] == "invalid"
    assert server.lynx_track_names(names=json.loads("[42]"))["error"] == "invalid"
    assert mock.requests == []


def test_track_names_write_error_passes_through(mock):
    mock.respond("project.read", make_read_pages(_names_doc(), page_size=64))
    mock.error("project.edit", "row locked", "invalid")
    r = server.lynx_track_names()
    assert r["error"] == "invalid" and "applied" not in r


# --- lynx_playlist_group: Ordner + Bus in einem Schritt --------------------------

def _group_doc(groups=None, nest=None):
    doc = {
        "bpm": 130.0,
        "channels": [{"name": f"c{i}", "sample": f"D:/m/{i}.wav"} for i in range(5)],
        "playlist": [[0, r, r, 0 if r == 0 else 960, 0, 1, r] for r in range(5)],
        "playlistTrackModes": [[r, "audio", r + 1, -1] for r in range(5)],
        "playlistTracks": [[r, f"row{r}", r == 3] for r in range(5)],  # row 3 muted
        "mixer": [{"name": "Master"}, {"name": "Insert 1"}, {"name": "Insert 2"},
                  {"name": "Insert 3"}, {"name": "Insert 4"}, {"name": "Insert 5"},
                  {"name": "Insert 6"}, {"name": "Insert 7"}],
    }
    if groups is not None:
        doc["playlistTrackGroups"] = groups
    if nest is not None:
        doc["playlistTrackNest"] = nest
    return json.dumps(doc).encode()


# foldered layout: header row 1 -> bus insert 2, children rows 2,3 -> inserts 3,4
def _folder_doc() -> bytes:
    proj = json.loads(_group_doc(groups=[[2, 1, 0], [3, 1, 0]]))
    proj["mixer"][2]["name"] = "Drums"
    for i in (3, 4):
        proj["mixer"][i]["toMaster"] = False
        proj["mixer"][i]["sends"] = [[2, 1.0]]
    proj["playlist"] = [c for c in proj["playlist"] if c[1] != 1]  # header: no clips
    return json.dumps(proj).encode()


def test_group_builds_folder_and_bus(mock):
    mock.respond("project.read", make_read_pages(_group_doc(), page_size=64))
    r = server.lynx_playlist_group(tracks=[1, 2], name="Drums")
    assert (r["header"], r["bus"], r["folder"]) == (1, 6, "Drums")
    assert r["moved"] == [{"from": 1, "to": 2}, {"from": 2, "to": 3}]
    ops = {o["path"]: o for o in _last(mock, "project.edit")["patch"]}
    assert [c[1] for c in ops["/playlist"]["value"]] == [0, 2, 3, 4, 5]
    assert [1, "audio", 6, -1] in ops["/playlistTrackModes"]["value"]
    assert ops["/playlistTrackGroups"]["value"] == [[2, 1, 0], [3, 1, 0]]
    assert ops["/playlistTracks"]["value"] == [
        [0, "row0", False], [1, "Drums", False], [2, "row1", False],
        [3, "row2", False], [4, "row3", True], [5, "row4", False]]   # muted travels
    assert ops["/mixer/6/name"]["value"] == "Drums"
    for kid in (2, 3):                       # children -> bus, post-fader
        assert ops[f"/mixer/{kid}/toMaster"]["value"] is False
        assert ops[f"/mixer/{kid}/sends"]["value"] == [[6, 1.0]]
    assert all(o["op"] == "add" for o in _last(mock, "project.edit")["patch"]
               if "toMaster" in o["path"])   # key may not exist in the tree yet


def test_group_in_unnamed_doc_keeps_tracks_sparse(mock):
    # project_create rows have no playlistTracks entries -- the native format
    # sparsifies them, listing empties the round-trip check would discard
    doc = json.loads(_group_doc())
    doc.pop("playlistTracks")
    mock.respond("project.read", make_read_pages(json.dumps(doc).encode(), page_size=64))
    r = server.lynx_playlist_group(tracks=[1, 2], name="Drums")
    assert r["header"] == 1
    ops = {o["path"]: o for o in _last(mock, "project.edit")["patch"]}
    assert ops["/playlistTracks"]["value"] == [[1, "Drums", False]]


def test_group_invalid_args_before_any_io(mock):
    assert server.lynx_playlist_group()["error"] == "invalid"
    assert server.lynx_playlist_group(tracks=[1], ungroup=1)["error"] == "invalid"
    assert server.lynx_playlist_group(tracks=[])["error"] == "invalid"
    assert server.lynx_playlist_group(tracks=[1, 1])["error"] == "invalid"
    assert server.lynx_playlist_group(tracks=[1], name="  ")["error"] == "invalid"
    assert mock.requests == []


def test_group_guards_on_existing_folders(mock):
    mock.respond("project.read", make_read_pages(_folder_doc(), page_size=64))
    assert "already inside a folder" in server.lynx_playlist_group(tracks=[2])["detail"]
    assert "folder header" in server.lynx_playlist_group(tracks=[1, 4])["detail"]
    assert "does not exist" in server.lynx_playlist_group(tracks=[9])["detail"]
    assert not [q for q in mock.requests if q["op"] == "project.edit"]


def test_group_rejects_nested_and_already_routed(mock):
    mock.respond("project.read", make_read_pages(_group_doc(nest=[[1, 2]]), page_size=64))
    assert "playlistTrackNest" in server.lynx_playlist_group(tracks=[0, 2])["detail"]
    proj = json.loads(_group_doc())
    proj["mixer"][2] = dict(proj["mixer"][2], toMaster=False, sends=[[5, 1.0]])
    mock.respond("project.read", make_read_pages(json.dumps(proj).encode(), page_size=64))
    r = server.lynx_playlist_group(tracks=[1, 2])   # kids carry foreign routes
    assert r["error"] == "invalid" and "already routed" in r["detail"]


def test_ungroup_drops_header_and_routing(mock):
    mock.respond("project.read", make_read_pages(_folder_doc(), page_size=64))
    r = server.lynx_playlist_group(ungroup=1)
    assert (r["header"], r["bus"]) == (1, 2)
    assert r["moved"] == [{"from": 2, "to": 1}, {"from": 3, "to": 2}]
    ops = {o["path"]: o for o in _last(mock, "project.edit")["patch"]}
    assert [c[1] for c in ops["/playlist"]["value"]] == [0, 1, 2, 3]
    assert ops["/playlistTrackGroups"]["value"] == []
    assert [t[1] for t in ops["/playlistTracks"]["value"]] == \
        ["row0", "row2", "row3", "row4"]
    for kid in (3, 4):                       # children -> Master again
        assert ops[f"/mixer/{kid}/sends"]["value"] == []
        assert ops[f"/mixer/{kid}/toMaster"]["value"] is True


def test_group_write_error_passes_through(mock):
    mock.respond("project.read", make_read_pages(_group_doc(), page_size=64))
    mock.error("project.edit", "revision moved", "invalid")
    r = server.lynx_playlist_group(tracks=[1, 2])
    assert r["error"] == "invalid" and "moved" not in r


# --- lynx_markers -----------------------------------------------------------------

def _marker_doc(markers=None, notes=None, name="Arrangement 1", extra=None) -> bytes:
    doc = json.loads(_group_doc())            # bpm 130 -> 0.5 s = tick 1040 (ppq 960)
    ent: dict = {"name": name}
    if markers is not None:
        ent["markers"] = markers
    if notes is not None:
        ent["markerNotes"] = notes
    ent.update(extra or {})
    doc["arrangements"] = [ent]
    return json.dumps(doc).encode()


def test_markers_invalid_before_io(mock):
    assert server.lynx_markers(action="teleport")["error"] == "invalid"
    assert server.lynx_markers(action="add", tick=1, seconds=2)["error"] == "invalid"
    assert not mock.requests


def test_markers_list_writes_nothing(mock):
    mock.respond("project.read", make_read_pages(
        _marker_doc(markers=[[100, "2", 0, 4], [0, "1", 3, 4]]), page_size=64))
    r = server.lynx_markers()
    assert r["count"] == 2 and r["markers"][1]["meter"] == "3/4"
    assert not [q for q in mock.requests if q["op"] == "project.edit"]


def test_markers_add_sorts_and_remaps_notes(mock):
    mock.respond("project.read", make_read_pages(
        _marker_doc(markers=[[100, "1", 0, 4], [50, "2", 0, 4]], notes=[[0, "intro"]]),
        page_size=64))
    r = server.lynx_markers(action="add", tick=75)
    assert r["action"] == "add" and r["count"] == 3
    ops = {o["path"]: o for o in _last(mock, "project.edit")["patch"]}
    assert ops["/arrangements/0/markers"]["value"] == \
        [[50, "2", 0, 4], [75, "3", 0, 4], [100, "1", 0, 4]]
    assert ops["/arrangements/0/markerNotes"]["value"] == [[2, "intro"]]
    assert r["markers"][1]["tick"] == 75 and r["markers"][1]["bar"] == 1


def test_markers_seconds_use_bpm_and_ppq(mock):
    mock.respond("project.read", make_read_pages(_marker_doc(), page_size=64))
    r = server.lynx_markers(action="add", seconds=0.5)
    m = r["markers"][0]
    assert m["tick"] == round(0.5 * 130 / 60 * 960) == 1040 and m["name"] == "1"


def test_markers_add_creates_the_arrangements_key(mock):
    mock.respond("project.read", make_read_pages(_group_doc(), page_size=64))
    r = server.lynx_markers(action="add", tick=52752)
    assert not r.get("error")
    assert _last(mock, "project.edit")["patch"] == [
        {"op": "add", "path": "/arrangements",
         "value": [{"name": "Arrangement 1", "markers": [[52752, "1", 0, 4]]}]}]


def test_markers_move_rename_then_remove(mock):
    mock.respond("project.read", make_read_pages(
        _marker_doc(markers=[[0, "1", 0, 4], [100, "2", 0, 4]]), page_size=64))
    r = server.lynx_markers(action="move", index=1, name="Kick")
    assert r["markers"][1]["name"] == "Kick"
    assert _last(mock, "project.edit")["patch"][0]["value"] == \
        [[0, "1", 0, 4], [100, "Kick", 0, 4]]
    r = server.lynx_markers(action="remove", index=0)
    assert r["count"] == 1 and r["markers"][0]["tick"] == 100   # mock doc is unchanged


def test_markers_remove_last_marker_collapses(mock):
    mock.respond("project.read", make_read_pages(
        _marker_doc(markers=[[10, "1", 0, 4]]), page_size=64))
    r = server.lynx_markers(action="remove", index=0)
    assert r["count"] == 0
    assert _last(mock, "project.edit")["patch"] == [
        {"op": "remove", "path": "/arrangements"}]


def test_markers_removes_notes_key_with_the_last_marker(mock):
    mock.respond("project.read", make_read_pages(
        _marker_doc(markers=[[10, "1", 0, 4], [20, "2", 0, 4]], notes=[[1, "x"]]),
        page_size=64))
    r = server.lynx_markers(action="remove", index=1)
    assert r["count"] == 1
    ops = _last(mock, "project.edit")["patch"]
    assert {"op": "remove", "path": "/arrangements/0/markerNotes"} in ops
    assert ops[0] == {"op": "add", "path": "/arrangements/0/markers",
                      "value": [[10, "1", 0, 4]]}


def test_markers_refuse_key_scale_markers(mock):
    mock.respond("project.read", make_read_pages(
        _marker_doc(markers=[[0, "C", 0, 4, 5]]), page_size=64))
    r = server.lynx_markers(action="add", tick=10)
    assert r["error"] == "invalid" and "carries an action" in r["detail"]


def test_read_summary_includes_markers(mock):
    mock.respond("project.read", make_read_pages(
        _marker_doc(markers=[[42, "hit", 0, 4]]), page_size=64))
    r = server.lynx_read(scope="summary")
    assert r["markers"]["count"] == 1
    assert r["markers"]["first"] == [{"tick": 42, "name": "hit"}]


# --- self-explaining replies ---------------------------------------------------------

def test_describe_carries_document_shapes(mock):
    r = server.lynx_describe()
    assert "playlistTracks" in r["documentShapes"] and "markers" in r["documentShapes"]
    mock.error("api.describe", "no LYNX around", "not_running")
    r = server.lynx_describe()
    assert r["error"] == "not_running" and "units" in r["documentShapes"]


def test_edit_refusal_comes_back_with_current_values(mock):
    mock.error("project.edit", "Edited document has unsupported fields, invalid "
                               "types or values the native format would discard "
                               "or clamp", "invalid")
    mock.respond("project.read", make_read_pages(_group_doc(), page_size=64))
    server.lynx_read(scope="summary")          # the patch needs a fresh snapshot
    r = server.lynx_patch([{"op": "add", "path": "/playlistTracks",
                            "value": [[0, "", False]]}])
    assert r["error"] == "invalid"
    assert r["current"]["/playlistTracks"] == json.loads(_group_doc())["playlistTracks"]
    assert "documentShapes" in r["hint"]


# --- lynx_position & lynx_playlist_split ------------------------------------------

def _split_doc(rows=(0, 1, 2, 3, 4), envelope_row=None):
    """Five audio rows; raw playlist arrays and matching playlist.inspect clips.

    Layout around the test cut at tick 100 (barTicks 96): row 0 [0,200) crosses,
    row 1 [0,100) ends at the cut, row 2 [100,300) starts at the cut,
    row 3 [0,1) is a 1-tick stub, row 4 [50,250) crosses."""
    spans = {0: (0, 200, 0), 1: (0, 100, 0), 2: (100, 200, 7), 3: (0, 1, 0), 4: (50, 200, 0)}
    raw, clips = [], []
    for i, r in enumerate(rows):
        start, length, off = spans[r]
        entry = [0, r, start, length, off, 1, r]
        if envelope_row == r:
            entry += [0] * 19  # >= 25 fields: clipsToVar carries an envelope/groove marker
        raw.append(entry)
        clips.append({"index": i, "clipId": f"c{i}", "kind": "audio", "pattern": 0,
                      "channel": r, "automation": -1, "track": r, "start": start,
                      "length": length, "offset": off, "offsetFraction": 0, "fadeIn": 0,
                      "fadeOut": 8 if r in (0, 4) else 0, "gain": 1, "pan": 0.1,
                      "muted": False, "pitch": 0, "reversed": False, "stretch": 1,
                      "crossfadeIn": 0, "crossfadeOut": 0})
    doc = json.loads(_group_doc())
    doc["playlist"] = raw
    return doc, clips


def _split_setup(mock, doc, clips, playing=False, pos=100, inspect_error=None):
    bar_ticks = 96
    mock.respond("status", {"projectId": "proj-1", "controlEpoch": "epoch-1",
                            "revision": 7, "positionTicks": pos, "barTicks": bar_ticks,
                            "playing": playing})
    if inspect_error:
        mock.error("playlist.inspect", "nope", inspect_error)

    def inspect(args):
        lo, hi = int(args.get("offset", 0)), int(args.get("offset", 0)) + int(args.get("limit", 512))
        return {"clips": clips[lo:hi], "totalClips": len(clips), "tracks": [],
                "projectId": "proj-1", "controlEpoch": "epoch-1", "revision": 7}

    mock.respond("playlist.inspect", inspect)
    mock.respond("project.read", make_read_pages(json.dumps(doc).encode(), page_size=64))
    mock.respond("playlist.edit", lambda a: {"changed": True,
                                            "createdClipIds": [f"new{i}" for i in range(len(a["edits"]) // 2)],
                                            "updated": len(a["edits"]) // 2,
                                            "projectId": "proj-1", "controlEpoch": "epoch-1",
                                            "revision": 8})


def test_position_reports_ticks_and_bar(mock):
    mock.respond("status", {"projectId": "proj-1", "controlEpoch": "epoch-1",
                            "revision": 7, "positionTicks": 384, "barTicks": 96})
    r = server.lynx_position()
    assert r["positionTicks"] == 384 and r["bar"] == 5.0
    assert r["revision"] == 7  # fence filled -> a write may follow


def test_position_error_passthrough(mock):
    mock.error("status", "not running", "not_running")
    assert server.lynx_position()["error"] == "not_running"


def test_split_cuts_every_crossing_clip(mock):
    doc, clips = _split_doc()
    _split_setup(mock, doc, clips)
    r = server.lynx_playlist_split()
    assert r["changed"] is True and r["split"] == 2 and r["cutTick"] == 100
    assert r["cutBar"] == 1 + 100 / 96
    edits = _last(mock, "playlist.edit")["edits"]
    assert len(edits) == 4
    lefts = [e for e in edits if e["action"] == "update"]
    rights = [e for e in edits if e["action"] == "add"]
    assert sorted(e["clipId"] for e in lefts) == ["c0", "c4"]
    for l, head in zip(lefts, (100, 50)):        # heads: cut - start
        assert l["length"] == head and l["fadeOut"] == 0 and l["fadeIn"] == 0
    for rt, (k, head) in zip(rights, ((0, 100), (4, 50))):
        assert (rt["start"], rt["length"]) == (100, 200 - head)
        assert rt["offset"] == head and rt["channel"] == k
        assert rt["fadeIn"] == 0 and rt["fadeOut"] == 8      # splitClip: right keeps fade-out
        assert rt["kind"] == "audio" and rt["pan"] == 0.1 and rt["track"] == k
    assert r["createdClipIds"] == ["new0", "new1"] and r["revision"] == 8


def test_split_explicit_tick_and_bar(mock):
    doc, clips = _split_doc()
    _split_setup(mock, doc, clips)
    r = server.lynx_playlist_split(tick=120)     # int = ticks
    assert r["cutTick"] == 120
    r = server.lynx_playlist_split(tick=2.25)    # float = bar 2.25 -> tick 96 + 24
    assert r["cutTick"] == 120 and r["positionTicks"] == 100


def test_split_only_touching_clips_is_noop(mock):
    doc, clips = _split_doc(rows=(1, 2, 3))      # ends at / starts at / 1-tick stub
    _split_setup(mock, doc, clips)
    r = server.lynx_playlist_split()
    assert r["changed"] is False and r["split"] == 0
    assert not [q for q in mock.requests if q["op"] == "playlist.edit"]


def test_split_busy_before_any_write(mock):
    doc, clips = _split_doc()
    _split_setup(mock, doc, clips, playing=True)
    assert server.lynx_playlist_split()["error"] == "busy"
    assert not [q for q in mock.requests if q["op"] == "playlist.edit"]


def test_split_crossfade_and_envelope_guards(mock):
    doc, clips = _split_doc()
    clips[0]["crossfadeIn"] = 5
    _split_setup(mock, doc, clips)
    assert "crossfade" in server.lynx_playlist_split()["detail"]
    clips[0]["crossfadeIn"] = 0
    doc, clips = _split_doc(envelope_row=4)      # raw entry 25+ fields
    _split_setup(mock, doc, clips)
    assert "envelope" in server.lynx_playlist_split()["detail"]
    assert not [q for q in mock.requests if q["op"] == "playlist.edit"]


def test_split_invalid_args_and_read_errors(mock):
    assert server.lynx_playlist_split(tick="5")["error"] == "invalid"  # type: ignore[arg-type]
    assert server.lynx_playlist_split(tick=-1)["error"] == "invalid"
    doc, clips = _split_doc()
    _split_setup(mock, doc, clips)
    mock.error("status", "gone", "not_running")
    assert server.lynx_playlist_split()["error"] == "not_running"
    mock.respond("status", {"projectId": "proj-1", "controlEpoch": "epoch-1",
                            "revision": 7, "positionTicks": 100, "barTicks": 96})
    mock.error("playlist.inspect", "no playlist", "unsupported")
    assert server.lynx_playlist_split()["error"] == "unsupported"


def test_split_write_error_passes_through(mock):
    doc, clips = _split_doc()
    _split_setup(mock, doc, clips)
    mock.error("playlist.edit", "row locked", "invalid")
    r = server.lynx_playlist_split()
    assert r["error"] == "invalid" and "createdClipIds" not in r


# --- demo mode tools: lynx_save / lynx_project_open / lynx_mixer_route -------

def _own_status(mock, path="D:/projects/x.lynx", modified=False):
    mock.respond("status", dict(TRIPLE, project={"path": path, "name": "x",
                                                 "modified": modified}))


def test_save_without_path_needs_a_project_file(mock):
    # fixture status carries no project -> untitled -> refuse before file.save
    r = server.lynx_save()
    assert r["error"] == "invalid"
    assert not [q for q in mock.requests if q["op"] == "file.save"]


def test_save_plain_sends_no_arguments(mock):
    _own_status(mock)
    mock.respond("file.save", dict(TRIPLE, file="D:/projects/x.lynx",
                                   name="x", modified=False, writing=False))
    r = server.lynx_save()
    assert r["modified"] is False and r["file"].endswith("x.lynx")
    args = _last(mock, "file.save")
    assert args == {}                   # no fence fields on demo ops
    assert "expectedProjectId" not in _last(mock, "status")


def test_save_as_validation_and_overwrite_guard(mock, tmp_path):
    _own_status(mock)
    assert server.lynx_save("relative/x.lynx")["error"] == "invalid"
    assert server.lynx_save(str(tmp_path / "x.wav"))["error"] == "invalid"
    taken = tmp_path / "neu.lynx"
    taken.write_text("{}", encoding="utf-8")
    mock.respond("file.save", dict(TRIPLE, file=str(taken), modified=False))
    r = server.lynx_save(str(taken))
    assert r["error"] == "exists"
    r = server.lynx_save(str(taken), overwrite=True)
    assert r.get("file") == str(taken)
    assert _last(mock, "file.save") == {"path": str(taken)}


def test_save_new_version_excludes_path(mock):
    _own_status(mock)
    r = server.lynx_save("D:/p/y.lynx", new_version=True)
    assert r["error"] == "invalid"
    assert mock.requests == []          # not even the status read ran


def test_save_own_path_needs_no_overwrite(mock, tmp_path):
    own = tmp_path / "eigen.lynx"
    own.write_text("{}", encoding="utf-8")
    _own_status(mock, path=str(own))
    mock.respond("file.save", dict(TRIPLE, file=str(own), modified=False))
    assert server.lynx_save(str(own)).get("file") == str(own)


def test_demo_ops_map_to_demo_mode_error(mock):
    _own_status(mock)
    mock.error("file.save", "Unsupported operation: file.save", "invalid")
    r = server.lynx_save()
    assert r["error"] == "demo_mode" and "--demo" in r["detail"]


def test_project_open_path_validation(mock, tmp_path):
    assert server.lynx_project_open("D:/p/notes.txt")["error"] == "invalid"
    assert server.lynx_project_open("rel.lynx")["error"] == "invalid"
    assert server.lynx_project_open(str(tmp_path / "fehlt.lynx"))["error"] == "invalid"
    assert mock.requests == []


def test_project_open_refuses_unsaved_unless_told(mock, tmp_path):
    proj = tmp_path / "ziel.lynx"
    proj.write_text("{}", encoding="utf-8")
    _own_status(mock, modified=True)
    r = server.lynx_project_open(str(proj))
    assert r["error"] == "unsaved_changes"
    assert not [q for q in mock.requests if q["op"] == "ui.open"]


def test_project_open_refreshes_the_fence(mock, tmp_path):
    proj = tmp_path / "ziel.lynx"
    proj.write_text("{}", encoding="utf-8")
    _own_status(mock)
    calls = {"n": 0}

    def status_after_open(args):
        calls["n"] += 1
        if calls["n"] >= 2:             # the reload read speaks the new project
            return dict(TRIPLE, projectId="proj-2", revision=3,
                        project={"path": str(proj), "name": "ziel",
                                 "modified": False})
        return dict(TRIPLE, project={"path": "D:/projects/x.lynx",
                                     "name": "x", "modified": False})
    mock.respond("status", status_after_open)
    mock.respond("ui.open", dict(TRIPLE, projectId="proj-2", revision=3,
                                 opened="ziel.lynx"))
    r = server.lynx_project_open(str(proj))
    assert r["opened"] == "ziel.lynx" and r["projectId"] == "proj-2"
    assert _last(mock, "ui.open") == {"file": str(proj)}
    # the fence now speaks the opened project
    assert server.lynx_tempo_set(120.0) == dict(TRIPLE)
    args = _last(mock, "tempo.set")
    assert args["expectedProjectId"] == "proj-2" and args["expectedRevision"] == 3


def test_project_open_waits_out_the_watchdog(mock, tmp_path):
    proj = tmp_path / "gross.lynx"
    proj.write_text("{}", encoding="utf-8")
    calls = {"n": 0}

    def status(args):
        calls["n"] += 1
        path = str(proj) if calls["n"] >= 3 else "D:/projects/x.lynx"
        return dict(TRIPLE, project={"path": path, "name": "x", "modified": False})
    mock.respond("status", status)
    mock.error("ui.open", "LYNX did not answer in time; the change may have "
               "run. Inspect the session before retrying", "uncertain")
    r = server.lynx_project_open(str(proj), timeout_s=10)
    assert r["opened"] == "gross.lynx"


def test_mixer_route_argument_guards(mock):
    mock.respond("session.inspect", dict(TRIPLE, mixer=[{}, {}, {}]))
    bad = [{"from_index": 1, "to_index": 0, "kind": "duck"},
           {"from_index": 0, "to_index": 2}, {"from_index": 2, "to_index": 2},
           {"from_index": 1, "to_index": 0, "kind": "sidechain"},
           {"from_index": 1, "to_index": 0, "level": 1.5},
           {"from_index": 1, "to_index": 5}]
    for kw in bad:
        assert server.lynx_mixer_route(**kw)["error"] == "invalid", kw
    assert not [q for q in mock.requests if q["op"] == "mixer.route"]


def test_mixer_route_sends_clean_arguments(mock):
    mock.respond("session.inspect", dict(TRIPLE, mixer=[{}, {}, {}]))
    mock.respond("mixer.route", dict(TRIPLE, revision=8,
                                     sends=[{"to": 0, "level": 1.0}]))
    r = server.lynx_mixer_route(2, 0, kind="routeOnly", level=0.8)
    assert r["revision"] == 8
    assert _last(mock, "mixer.route") == {"from": 2, "to": 0,
                                          "kind": "routeOnly", "level": 0.8}


# --- lynx_export live path (file.export) --------------------------------------

def _live_export(mock, tmp_path, monkeypatch, peak="0.0"):
    monkeypatch.setenv("LYNX_MCP_OUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(server.testhost, "_exe_path", lambda cli=None: None)
    mock.respond("api.describe", dict(TRIPLE, operations=["status", "file.export"]))
    mock.respond("status", dict(TRIPLE, songMode=True, playing=False,
                                recording=False))
    mock.respond("file.export", dict(TRIPLE, file=str(tmp_path / "out/e.wav"),
                                     bytes=4096, seconds=6.5, peakDb=float(peak)))


def test_export_live_when_demo_available(mock, tmp_path, monkeypatch):
    _live_export(mock, tmp_path, monkeypatch, peak="-12.3")
    r = server.lynx_export("wav")
    assert r["ok"] is True and r["path"] == "live" and r["seconds"] == 6.5
    assert _last(mock, "file.export")["format"] == "wav"
    assert r["file"].endswith(".wav")
    # the live render needs no snapshot and no second process
    assert not [q for q in mock.requests if q["op"] == "project.read"]


def test_export_live_aif_maps_to_aiff(mock, tmp_path, monkeypatch):
    _live_export(mock, tmp_path, monkeypatch)
    server.lynx_export("aif")
    assert _last(mock, "file.export")["format"] == "aiff"


def test_export_live_silent_render(mock, tmp_path, monkeypatch):
    _live_export(mock, tmp_path, monkeypatch, peak="-80.0")
    r = server.lynx_export("wav")
    assert r.get("silent") is True and r["ok"] is True


def test_export_live_watchdog_waits_for_the_file(mock, tmp_path, monkeypatch):
    _live_export(mock, tmp_path, monkeypatch)
    f = tmp_path / "out" / "watchdog.wav"
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"RIFF" + b"\0" * 64)      # the render "finished on disk"
    mock.error("file.export", "LYNX did not answer in time; the change may "
               "have run. Inspect the session before retrying", "uncertain")
    r = server.lynx_export("wav", filename="watchdog")
    assert r["ok"] is True and r["file"] == str(f) and "watchdog" in r["note"]


def test_export_ranges_stay_headless(mock, tmp_path, monkeypatch):
    _live_export(mock, tmp_path, monkeypatch)
    doc = json.dumps({"bpm": 120.0,
                      "playlist": [[0, 0, 4000, 0, 0, 0]]}).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("wav", end_ticks=5000)
    # no fake exe -> offline chain stops at no_exe, and file.export never ran
    assert r["error"] == "no_exe"
    assert not [q for q in mock.requests if q["op"] == "file.export"]


def test_export_skips_live_without_demo_ops(mock, tmp_path, monkeypatch):
    monkeypatch.setenv("LYNX_MCP_OUT_DIR", str(tmp_path / "out"))
    monkeypatch.setattr(server.testhost, "_exe_path", lambda cli=None: None)
    doc = json.dumps({"bpm": 120.0}).encode()
    mock.respond("project.read", make_read_pages(doc, page_size=64))
    r = server.lynx_export("wav")       # fixture describe: no file.export
    assert r["error"] == "no_exe"       # plain offline chain as before
    assert not [q for q in mock.requests if q["op"] == "file.export"]


# --- lynx_host (opt-in testhost tool) -------------------------------------------

def test_host_disabled_without_opt_in(mock, monkeypatch):
    monkeypatch.delenv("LYNX_MCP_ALLOW_HOST", raising=False)
    r = server.lynx_host(action="status")
    assert r["error"] == "host_disabled" and "LYNX_MCP_ALLOW_HOST" in r["detail"]
    assert server.lynx_host(action="teleport")["error"] == "invalid"
    assert mock.requests == []          # nothing sent, nothing launched


def test_host_start_validation_and_passthrough(mock, monkeypatch):
    monkeypatch.setenv("LYNX_MCP_ALLOW_HOST", "1")
    calls = {}

    def fake_start(exe=None, project_file=None, demo=False, timeout=30.0):
        calls.update(exe=exe, project_file=project_file, demo=demo)
        return {"ok": True, "action": "start", "started": True, "pid": 4242,
                "ready": True}
    monkeypatch.setattr(server.testhost, "start", fake_start)
    assert server.lynx_host("start", project="rel.lynx")["error"] == "invalid"
    assert calls == {}
    r = server.lynx_host("start", demo=True, timeout_s=999)
    assert r["started"] is True and r["pid"] == 4242
    assert calls == {"exe": None, "project_file": None, "demo": True}
    assert server._fence.state.snapshot_id is None
    server._fence.stale_reason = None   # the guard flag is not sticky here


def test_host_stop_marks_the_fence_stale(mock, monkeypatch):
    monkeypatch.setenv("LYNX_MCP_ALLOW_HOST", "true")
    seen = {}

    def fake_stop(force=False, timeout=15.0):
        seen.update(force=force, timeout=timeout)
        return {"ok": True, "action": "stop", "terminated": True, "pid": 1}
    monkeypatch.setattr(server.testhost, "stop", fake_stop)
    r = server.lynx_host("stop", force=True, timeout_s=200)   # capped at 120
    assert r["terminated"] is True
    assert seen == {"force": True, "timeout": 120.0}
    assert server._fence.stale_reason == "host-stop"
    server._fence.stale_reason = None


# --- lynx_ui_action (demo key-map runner) ----------------------------------------

def test_ui_action_runs_and_ages_the_fence(mock):
    mock.respond("ui.action", {"ran": "transport.playFromStart"})
    r = server.lynx_ui_action("transport.playFromStart")
    assert r["ran"] == "transport.playFromStart"
    assert server._fence.stale_reason == "ui-action"
    server._fence.stale_reason = None


def test_ui_action_guards_and_passthrough(mock):
    assert server.lynx_ui_action("file.exit")["error"] == "invalid"
    assert mock.requests == []                  # quit stays the host tool's job
    mock.error("ui.action", 'No action ran for "pianoRoll.quantize"', "invalid")
    r = server.lynx_ui_action("pianoRoll.quantize")
    assert r["error"] == "invalid" and "No action ran" in r["detail"]
    assert server._fence.stale_reason != "ui-action"   # a failed run changed nothing

