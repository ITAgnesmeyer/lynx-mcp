"""Project JSON -> short structure for context-cheap reads (PLAN.md sec. 2.3).

`summarize()` reduces a `project.read` result to top level: tempo/meter,
counts plus names/UIDs of the large collections (patterns, channels, mixer,
playlist/arrangements, automations) and reference paths for follow-up reads
(`/patterns/3/notes/...`). Full pages are only ever written to disk by
`lynx_snapshot`.

The native format varies with the build - which is why the function detects
collections heuristically (list of objects) instead of relying on fixed keys;
`api.describe`/`status` remain the authority on individual fields.
"""

from __future__ import annotations

import hashlib
from typing import Any

MAX_NOTE_WARN = 2000   # warn above 2000 notes per pattern (sec. 7 risk)
MAX_SAMPLES = 12       # names shown per collection


def document_hash(payload: bytes | str) -> str:
    """Byte hash over the read reply (SHA-256, like documentHash in the docs)."""
    if isinstance(payload, str):
        payload = payload.encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _entry_name(item: Any) -> Any:
    if isinstance(item, dict):
        return item.get("name") or item.get("title") or item.get("label")
    return None


def _note_count(items: list) -> int:
    total = 0
    for it in items:
        if isinstance(it, dict):
            for key in ("notes", "events"):
                v = it.get(key)
                if isinstance(v, list):
                    total = max(total, len(v))
    return total


def summarize(project: dict[str, Any]) -> dict[str, Any]:
    """Short view of a project tree; detail paths instead of a full dump."""
    out: dict[str, Any] = {"collections": {}, "notesLarge": False}
    if not isinstance(project, dict):
        raise TypeError("summarize expects a JSON object")
    for key in ("bpm", "tempo"):
        if key in project:
            out["tempo"] = {key: project[key]}
    if isinstance(project.get("meter"), dict):
        out["meter"] = project["meter"]
    arrs = project.get("arrangements")
    if isinstance(arrs, list) and arrs and isinstance(arrs[0], dict):
        markers = arrs[0].get("markers")
        if isinstance(markers, list) and markers:
            out["markers"] = {
                "count": len(markers),
                "at": "/arrangements/0/markers",
                "first": [{"tick": m[0], "name": m[1]} for m in markers[:20]
                          if isinstance(m, list) and len(m) >= 2],
                "more": len(markers) > 20,
            }
    for key, value in project.items():
        if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            names = [_entry_name(v) for v in value[:MAX_SAMPLES]]
            notes = _note_count(value) if key in ("patterns", "pattern") else 0
            if notes > MAX_NOTE_WARN:
                out["notesLarge"] = True
            out["collections"][key] = {
                "count": len(value),
                "names": [n for n in names if n is not None],
                "maxNotesOrEvents": notes or None,
                "readPath": f"/{key}/<index>",
            }
        elif isinstance(value, dict):
            out.setdefault("objects", {})[key] = sorted(value.keys())[:20]
    return out
