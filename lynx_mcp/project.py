"""Native .lynx project files (lynx-json/1) without a running instance.

The lynx-control/1 protocol has no `project.new` and no asset import (PLAN
sec. 5: "Kein Asset-Import"), but LYNX opens hand-written project JSON and
repairs hand-written audio clips on load (`audioclips::repairChannels`,
ProjectFile.cpp). So a new project with audio tracks is a written file, not
a remote call: one `audioClip` channel + one audio playlist track per file,
clip at tick 0, length in PPQ-960 ticks at the project tempo -- the shape
LYNX itself saves (schema from LYNX-SHARE 0.1.34: clipsToVar,
channelToVar, playlistTrackModes; live-verified by opening the result).

Token discipline: pure file work, nothing here touches discovery or socket.
"""

from __future__ import annotations

import struct
import time
from pathlib import Path
from typing import Any

PPQ = 960                       # ticks per quarter note, fixed in lynx-json/1
MAX_TRACKS = 250                # playlist rows are bounded (< 500 in the loader)

# The extensions LYNX loads as samples (core/SampleFiles.h)...
SAMPLE_EXTENSIONS = (".wav", ".aif", ".aiff", ".flac", ".ogg", ".mp3", ".wv",
                     ".ncw", ".speech", ".m4a", ".aac")
# ... but only these carry a readable duration in their header (RIFF/FORM/
# STREAMINFO); for the rest a clip length cannot be computed, so the file is
# refused instead of guessed (a wrong length would cut or pad the playback).
MEASURABLE_EXTENSIONS = (".wav", ".aif", ".aiff", ".flac")


def _riff_seconds(path: Path) -> float:
    """RIFF/WAVE and FORM/AIFF(-C): chunk walk, no codec -- frames / sample rate.
    Float and extensible WAVs are fine (a plain `wave` module refuses tag 3).
    Chunk sizes are little-endian in RIFF, big-endian in IFF FORM."""
    with path.open("rb") as f:
        head = f.read(12)
        if len(head) < 12 or head[:4] not in (b"RIFF", b"FORM"):
            raise ValueError("not a RIFF/FORM file")
        wave = head[8:12] == b"WAVE"
        endian = "<I" if head[:4] == b"RIFF" else ">I"
        if not wave and head[8:12] not in (b"AIFF", b"AIFC"):
            raise ValueError("unknown RIFF form type")
        channels = rate = bits = frames = 0
        while True:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            cid, size = hdr[:4], struct.unpack(endian, hdr[4:])[0]
            if cid in (b"fmt ", b"COMM"):
                data = f.read(size + (size & 1))
                if wave:
                    if len(data) < 16:
                        raise ValueError("short fmt chunk")
                    _, channels, rate, _, _, bits = struct.unpack("<HHIIHH", data[:16])
                else:
                    if len(data) < 18:
                        raise ValueError("short COMM chunk")
                    channels, frames = struct.unpack(">HI", data[:6])
                    rate = _extended_to_float(data[8:18])
            elif cid == b"data" and wave:
                if size >= 0xFFFFFFF0:       # streamed placeholder -- unusable
                    raise ValueError("data chunk size is a placeholder")
                frames = size // max(1, channels * (bits // 8))
                break
            else:
                f.seek(size + (size & 1), 1)
    if not rate or not channels or frames <= 0:
        raise ValueError("header lacks sample rate or frames")
    return frames / rate


def _extended_to_float(raw: bytes) -> float:
    """80-bit IEEE extended (AIFF sample rate): sign + 15-bit exponent in the
    first two bytes, explicit integer bit as the mantissa's top bit."""
    sign, exponent = raw[0] >> 7, int.from_bytes(raw[:2], "big") & 0x7FFF
    mantissa = int.from_bytes(raw[2:10], "big")
    value = mantissa * 2.0 ** (exponent - 16446)
    return -value if sign else value


def _flac_seconds(path: Path) -> float:
    """fLaC -> first metadata block must be STREAMINFO (total samples, rate)."""
    with path.open("rb") as f:
        if f.read(4) != b"fLaC":
            raise ValueError("not a FLAC file")
        while True:
            hdr = f.read(4)
            if len(hdr) < 4:
                break
            last, kind, size = hdr[0] >> 7, hdr[0] & 0x7F, int.from_bytes(hdr[1:], "big")
            block = f.read(size)
            if kind == 0:
                if len(block) < 18:
                    raise ValueError("short STREAMINFO block")
                rate = int.from_bytes(block[10:13], "big") >> 4
                frames = int.from_bytes(block[13:18], "big") & ((1 << 36) - 1)
                if not rate or not frames:
                    raise ValueError("STREAMINFO lacks rate or total samples")
                return frames / rate
            if last:
                break
    raise ValueError("no STREAMINFO block")


def audio_length_seconds(path: Path) -> float:
    """Playtime of an audio file from its header. ValueError if unreadable."""
    ext = path.suffix.lower()
    if ext not in MEASURABLE_EXTENSIONS:
        raise ValueError(
            f"length cannot be read from a {ext or 'extensionless'} file -- "
            f"here: {'/'.join(e[1:] for e in MEASURABLE_EXTENSIONS)}")
    if ext == ".flac":
        return _flac_seconds(path)
    return _riff_seconds(path)


def ticks_for(seconds: float, bpm: float) -> int:
    """File length in timeline ticks: seconds -> quarter notes -> PPQ ticks."""
    return max(1, round(seconds * (bpm / 60.0) * PPQ))


# A Sampler channel's neutral settings block, as LYNX saves them (an audioClip
# channel carries the sample in the same `samplerSettings` shape).
SAMPLER_SETTINGS = {
    "pitch": 0.0, "attack": 0.0, "decay": 0.0, "sustain": 1.0, "release": 0.0,
    "stretchBeats": 0.0, "keepPitch": False, "region": [0.0, 1.0],
    "reverse": False, "cut": False, "filter": [20000.0, 0.0, 0], "declickMode": 1,
}


def _default_mixer(tracks: int) -> list[dict[str, Any]]:
    """Master (with the new-project limiter) + inserts, like Song::defaultMixer.
    LYNX would also default this on load; writing it keeps the file explicit."""
    insert_count = max(16, tracks)
    mixer: list[dict[str, Any]] = [{
        "name": "Master", "volume": 0.8, "pan": 0.0, "muted": False,
        "solo": False, "monitor": 1,
        "effects": [{"kind": "limiter", "on": True,
                     "params": [0.975, 0.0, 0.5], "engineRev": 3}],
    }]
    mixer += [{"name": f"Insert {i}", "volume": 0.8, "pan": 0.0, "muted": False,
               "solo": False, "monitor": 1} for i in range(1, insert_count + 1)]
    return mixer


def build_project(files: list[Path], bpm: float = 120.0,
                  beats_per_bar: int = 4) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """A new lynx-json/1 document with one audio track per file (absolute
    paths, existing files expected -- the caller validates). Returns the
    document and the per-track summary (name, file, lengthTicks)."""
    if not 10.0 <= float(bpm) <= 999.0:
        raise ValueError("bpm must be 10..999")
    if not 1 <= int(beats_per_bar) <= 32:
        raise ValueError("beatsPerBar must be 1..32")
    if len(files) > MAX_TRACKS:
        raise ValueError(f"too many audio files (max {MAX_TRACKS} tracks)")

    channels, playlist, modes, summary = [], [], [], []
    for track, path in enumerate(files):
        try:
            length = ticks_for(audio_length_seconds(path), bpm)
        except (ValueError, struct.error, OSError) as exc:
            raise ValueError(f"{path}: {exc}") from exc
        channels.append({
            "name": path.stem,
            "instrument": "audioClip",
            "volume": 0.8,
            "pan": 0.0,
            "muted": False,
            "sample": str(path),
            "engineRev": 1,
            "mixer": track + 1,
            "samplerSettings": dict(SAMPLER_SETTINGS),
        })
        # clip: [pattern, track, start, length, offset, kind 1 = audio, channel]
        playlist.append([0, track, 0, length, 0, 1, track])
        # mode: [index, "audio" | "instrument", mixer track, channel]
        modes.append([track, "audio", track + 1, -1])
        summary.append({"track": track, "name": path.stem, "file": str(path),
                        "startTicks": 0, "lengthTicks": length})

    doc: dict[str, Any] = {
        "format": "lynx-project",
        "version": 1,
        # The laws below are what 0.1.34 saves; written explicitly so the file
        # never depends on a savedBy heuristic.
        "savedBy": "0.1.34",
        "beatsLaw190gx": True, "warpLaw190ik": True, "clipNotes190lq": True,
        "mixerLevelPdc190hq": True, "sfModBase190he": True,
        "clipFadesPerClip": True, "autoCrossfades": True,
        "playTruncatedNotes": True, "muteRunsEffects": True,
        "slideNoteProps": True, "exportMarkers": True,
        "patternClipTakeover": True, "pluginLevels": "fl",
        "bpm": float(bpm),
        "beatsPerBar": int(beats_per_bar),
        "mode": "song",
        "currentPattern": 0,
        "patterns": [{"name": "Pattern 1", "notes": []}],
        "channels": channels,
        "playlist": playlist,
        "playlistTrackModes": modes,
        "mixer": _default_mixer(len(files)),
        "info": {"created": round(time.time(), 1)},
    }
    return doc, summary
