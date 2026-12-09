"""Manueller Live-Smoke (M4/M5): vollständiger Write-Ritt gegen eine laufende Instanz.

Wird von pytest NICHT gesammelt (kein test_-Präfix). Start via
``python -m lynx_mcp.testhost start``, dann
``uv run python tests/live_ride.py``.

Akzeptanz aus PLAN.md §5:
- pattern.create, notes_replace, transport, history — jeder Write = 1 Undo
- lynx_patch (tempo+rename) in EINER Transaktion = EIN Undo-Schritt
- Undo-Ritt zurück auf Ausgangszustand, Redo/Delete-rückgängig danach sauber
"""

import json
import sys
import time

from lynx_mcp import client, server

server._client = client.LynxClient()


def step(name, result):
    if isinstance(result, dict) and "error" in result:
        print(f"FAIL {name}: {json.dumps(result, ensure_ascii=False)}")
        sys.exit(f"Abbruch bei {name}")
    keys = ("revision", "changed", "canUndo", "patternCount", "playing", "index")
    brief = {k: v for k, v in result.items() if k in keys}
    print(f"ok   {name}: {json.dumps(brief, ensure_ascii=False)}", flush=True)
    return result


def note(start, key, velocity=0.8):
    """Note mit ALLEN Pflichtfeldern der Doku (replace_notes verlangt sie;
    slide/porta sind bool, colour/group vorzeichenlos)."""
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
# Aufräumen: Reste früherer Rides per undo zuruecknehmen (patternCount -> 1)
while st.get("patternCount", 1) > 1:
    st = step("cleanup undo", server.lynx_history(action="undo"))
    if not st.get("changed", True):
        sys.exit("cleanup-undo ohne Fortschritt — manuell prüfen")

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
       [(0, 36), (480, 41), (960, 48), (1440, 41)], "notes nicht wie geschrieben"

# Patch: tempo + Name in EINER Transaktion = EIN Undo (M5). Vorher frischer
# Vollread, denn jeder Write verbraucht den Snapshot.
step("summary fresh (für patch)", server.lynx_read(scope="summary"))
patch = [
    {"op": "test", "path": "/bpm", "value": bpm0},
    {"op": "replace", "path": "/bpm", "value": 138.0},
    {"op": "replace", "path": f"/patterns/{pidx}/name", "value": "Ride-Patched"},
]
pr = step("patch (tempo+rename, 1 undo)", server.lynx_patch(patch))
assert pr["revision"] == back["revision"] + 1, "patch war mehr als 1 Undo-Schritt"

step("transport play", server.lynx_transport(action="play"))
time.sleep(1.5)
step("transport stop", server.lynx_transport(action="stop"))

# Undo-Ritt: echte Schritte an `changed` erkennen (No-op-undos erhöhen nichts)
steps = 0
r = server.lynx_session()
while r.get("canUndo"):
    r = step(f"undo {steps + 1}", server.lynx_history(action="undo"))
    steps += 1
    assert steps < 50, "undo-Ritt ohne Ende"
print(f"     {steps} Undo-Schritte für create+notes+patch+play-Spur erwartet >= 3")
assert steps >= 3, "weniger Undos als Writes — Schritte zusammengefallen?"

ses = step("session nach undos", server.lynx_session())
assert ses["patternCount"] == 1 and ses["bpm"] == bpm0, \
    "Zielzustand nach Undos nicht erreicht"

step("redo 1", server.lynx_history(action="redo"))
step("undo erneut", server.lynx_history(action="undo"))
print("RITT OK")
