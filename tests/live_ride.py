"""Manual live smoke test (M4/M5): full write ride against a running instance.

pytest does NOT collect this (no test_ prefix). Start the instance with
``python -m lynx_mcp.testhost start``, then
``uv run python tests/live_ride.py``.

Acceptance criteria from PLAN.md sec. 5:
- pattern.create, notes_replace, transport, history: every write is 1 undo
- lynx_patch (tempo + rename) in ONE transaction = ONE undo step
- undo ride back to the start state, redo/delete-undo afterwards clean
"""

import json
import sys
import time

from lynx_mcp import client, server

server._client = client.LynxClient()


def step(name, result):
    if isinstance(result, dict) and "error" in result:
        print(f"FAIL {name}: {json.dumps(result, ensure_ascii=False)}")
        sys.exit(f"aborted at {name}")
    keys = ("revision", "changed", "canUndo", "patternCount", "playing", "index")
    brief = {k: v for k, v in result.items() if k in keys}
    print(f"ok   {name}: {json.dumps(brief, ensure_ascii=False)}", flush=True)
    return result


def note(start, key, velocity=0.8):
    """Note with ALL the fields the spec requires (replace_notes demands them;
    slide/porta are bool, colour/group unsigned)."""
    return {
        "start": start, "length": 240, "channel": 0, "key": key,
        "velocity": velocity, "pan": 0.0, "muted": False, "finePitch": 0.0,
        "slide": False, "porta": False, "release": 0.0, "modX": 0.0,
        "modY": 0.0, "colour": 0, "group": 0, "chance": 1.0,
        "velocityRange": 0.0, "chanceGroup": 0, "chanceOne": False,
        "expression": {"pitch": [], "timbre": [], "pressure": []},
    }


st = step("status", server.lynx_status())
bpm0 = st["bpm"]
# Tidy up: undo the leftovers of earlier rides (patternCount -> 1)
while st.get("patternCount", 1) > 1:
    st = step("cleanup undo", server.lynx_history(action="undo"))
    if not st.get("changed", True):
        sys.exit("cleanup undo made no progress, check manually")

step("session", server.lynx_session())
step("summary read", server.lynx_read(scope="summary"))

pat = step("pattern.create", server.lynx_pattern_create(name="Ride-Test",
                                                        length_ticks=3840))
pidx = pat["index"]
notes = [note(0, 36), note(480, 41), note(960, 48), note(1440, 41)]
step("notes_replace", server.lynx_notes_replace(pattern_index=pidx, notes=notes))
back = step("pattern_notes read",
            server.lynx_read(scope="pattern_notes", pattern_index=pidx))
assert [(n["start"], n["key"]) for n in back.get("notes", [])][:4] == \
       [(0, 36), (480, 41), (960, 48), (1440, 41)], "notes are not what was written"

# Patch: tempo + name in ONE transaction = ONE undo (M5). Before that a fresh
# full read, because every write consumes the snapshot.
step("summary fresh for the patch", server.lynx_read(scope="summary"))
patch = [
    {"op": "test", "path": "/bpm", "value": bpm0},
    {"op": "replace", "path": "/bpm", "value": 138.0},
    {"op": "replace", "path": f"/patterns/{pidx}/name", "value": "Ride-Patched"},
]
pr = step("patch (tempo+rename, 1 undo)", server.lynx_patch(patch))
assert pr["revision"] == back["revision"] + 1, "the patch was more than 1 undo step"

step("transport play", server.lynx_transport(action="play"))
time.sleep(1.5)
step("transport stop", server.lynx_transport(action="stop"))

# Undo ride: real steps show up in `changed` (no-op undos add nothing)
steps = 0
r = server.lynx_session()
while r.get("canUndo"):
    r = step(f"undo {steps + 1}", server.lynx_history(action="undo"))
    steps += 1
    assert steps < 50, "undo ride without end"
print(f"     {steps} undo steps for the track, expected >= 3")
assert steps >= 3, "fewer undos than writes, steps collapsed together?"

ses = step("session after undos", server.lynx_session())
assert ses["patternCount"] == 1 and ses["bpm"] == bpm0, \
    "target state not reached after undos"

step("redo 1", server.lynx_history(action="redo"))
step("undo again", server.lynx_history(action="undo"))
print("RIDE OK")
