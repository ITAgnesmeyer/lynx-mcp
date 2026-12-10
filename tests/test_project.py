"""Tests for the hand-written project files (lynx_mcp.project + the tool).

No LYNX connection is involved -- lynx_project_create is pure file work;
these tests also pin that down (server._client stays None). The audio
fixtures are real minimal WAV/AIFF/FLAC files so the header parsers run
against the same bytes LYNX would read.
"""

import json
import math
import re
import struct
from pathlib import Path

import pytest

from lynx_mcp import project, server


def make_wav(path: Path, seconds: float, rate: int = 48000, ch: int = 2,
             bits: int = 32, tag: int = 3) -> Path:
    """RIFF/WAVE with a data chunk of `seconds` worth of frames."""
    frames = round(seconds * rate)
    block = ch * (bits // 8)
    data = bytes(block) * frames if frames <= 64 else bytes(block * frames)
    frames = len(data) // block
    fmt = struct.pack("<HHIIHH", tag, ch, rate, rate * block, block, bits)
    body = b"fmt " + struct.pack("<I", len(fmt)) + fmt \
        + b"data" + struct.pack("<I", len(data)) + data
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body)
    return path


def make_aiff(path: Path, seconds: float, rate: int = 48000, ch: int = 2) -> Path:
    frames = round(seconds * rate)
    mant, exp = math.frexp(float(rate))
    # 80-bit extended: sign|exponent in bits 79..64, mantissa (integer bit set) below
    ext = (((exp + 16382) << 64) | int(mant * 2 ** 64)).to_bytes(10, "big")
    comm = struct.pack(">HIH", ch, frames, 16) + ext
    body = b"COMM" + struct.pack(">I", len(comm)) + comm \
        + b"SSND" + struct.pack(">I", 8) + b"\0" * 8
    path.write_bytes(b"FORM" + struct.pack(">I", len(body) + 4) + b"AIFF" + body)
    return path


def make_flac(path: Path, seconds: float, rate: int = 44100, ch: int = 2) -> Path:
    frames = round(seconds * rate)
    bits = 0
    for value, width in ((rate, 20), (ch - 1, 3), (16 - 1, 5), (frames, 36)):
        bits = (bits << width) | value         # the fields span exactly 64 bits
    info = bytes(10) + bits.to_bytes(8, "big") + bytes(16)
    path.write_bytes(b"fLaC" + bytes([0x80, 0, 0, len(info)]) + info)
    return path


# --- header measuring -----------------------------------------------------

def test_wav_float32_length(tmp_path):
    f = make_wav(tmp_path / "a.wav", 2.0, tag=3, bits=32)
    assert project.audio_length_seconds(f) == pytest.approx(2.0)


def test_wav_pcm16_and_odd_chunks(tmp_path):
    f = tmp_path / "b.wav"
    frames = 4800
    data = bytes(frames * 2 * 2)
    fmt = struct.pack("<HHIIHH", 1, 2, 48000, 48000 * 4, 4, 16)
    odd = b"abc"                                # size 3 -> 4 bytes on disk
    body = (b"fmt " + struct.pack("<I", 16) + fmt
            + b"LIST" + struct.pack("<I", len(odd)) + odd + b"\0"
            + b"data" + struct.pack("<I", len(data)) + data)
    f.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body)
    assert project.audio_length_seconds(f) == pytest.approx(0.1)


def test_aiff_length(tmp_path):
    f = make_aiff(tmp_path / "a.aif", 3.5)
    assert project.audio_length_seconds(f) == pytest.approx(3.5)


def test_flac_length(tmp_path):
    f = make_flac(tmp_path / "a.flac", 1.25)
    assert project.audio_length_seconds(f) == pytest.approx(1.25)


def test_unmeasurable_extension_rejected(tmp_path):
    f = tmp_path / "a.mp3"
    f.write_bytes(b"\xff\xfb" * 10)
    with pytest.raises(ValueError, match="length cannot be read"):
        project.audio_length_seconds(f)


def test_ticks_follow_bpm():
    assert project.ticks_for(1.0, 120.0) == 1920          # 2 quarters * PPQ
    assert project.ticks_for(0.5, 60.0) == 480            # half a quarter
    assert project.ticks_for(1e-9, 120.0) == 1            # never a zero clip


# --- document building -----------------------------------------------------

def test_build_project_shape(tmp_path):
    files = [make_wav(tmp_path / "kick.wav", 1.0),
             make_wav(tmp_path / "hat.wav", 0.5)]
    doc, clips = project.build_project(files, bpm=130.0)
    assert doc["format"] == "lynx-project" and doc["version"] == 1
    assert [c["instrument"] for c in doc["channels"]] == ["audioClip"] * 2
    assert doc["channels"][0]["sample"] == str(files[0])
    assert doc["channels"][1]["mixer"] == 2
    # clip: [pattern, track, start, length, offset, 1 = audio, channel]
    assert doc["playlist"][0] == [0, 0, 0, project.ticks_for(1.0, 130.0), 0, 1, 0]
    assert doc["playlistTrackModes"][1] == [1, "audio", 2, -1]
    assert len(doc["mixer"]) >= 17 and doc["mixer"][0]["name"] == "Master"
    assert clips[1]["lengthTicks"] == project.ticks_for(0.5, 130.0)


def test_build_empty_project(tmp_path):
    doc, clips = project.build_project([])
    assert doc["channels"] == [] and doc["playlist"] == [] and clips == []


def test_build_rejects_bad_params(tmp_path):
    with pytest.raises(ValueError, match="bpm"):
        project.build_project([], bpm=5)
    f = make_wav(tmp_path / "x.wav", 0.2)
    with pytest.raises(ValueError, match="beatsPerBar"):
        project.build_project([f], beats_per_bar=0)
    with pytest.raises(ValueError, match=re.escape("gone.wav")):  # the cause is named
        project.build_project([f, tmp_path / "gone.wav"])


# --- the tool --------------------------------------------------------------

@pytest.fixture
def no_instance(monkeypatch, tmp_path):
    monkeypatch.setattr(server, "_client", None)
    monkeypatch.delenv("LYNX_MCP_OUT_DIR", raising=False)


def test_tool_writes_openable_project(no_instance, tmp_path):
    (tmp_path / "Audio Files").mkdir()
    wavs = [make_wav(tmp_path / "Audio Files" / n, 2.0)
            for n in ("bass.wav", "guitar.wav", "vocals.wav")]
    r = server.lynx_project_create(out_dir=str(tmp_path), filename="stems",
                                   audio_files=[str(w) for w in wavs], bpm=130)
    assert r["ok"] and r["tracks"] == 3
    assert Path(r["file"]) == tmp_path / "stems.lynx"
    doc = json.loads(Path(r["file"]).read_text(encoding="utf-8"))
    assert len(doc["channels"]) == 3 and len(doc["playlist"]) == 3
    assert [c["name"] for c in doc["channels"]] == ["bass", "guitar", "vocals"]
    assert doc["bpm"] == 130 and doc["mode"] == "song"
    assert len(r["clips"]) == 3 and r["clips"][2]["startTicks"] == 0
    assert server._client is None           # nothing connected


def test_tool_default_folder_and_name(no_instance, tmp_path, monkeypatch):
    monkeypatch.setenv("LYNX_MCP_OUT_DIR", str(tmp_path / "out"))
    r = server.lynx_project_create()
    assert r["ok"] and Path(r["file"]) == tmp_path / "out" / "new-project.lynx"


def test_tool_overwrite_guard(no_instance, tmp_path):
    r = server.lynx_project_create(out_dir=str(tmp_path), filename="p")
    assert r["ok"]
    again = server.lynx_project_create(out_dir=str(tmp_path), filename="p")
    assert again["error"] == "exists"
    forced = server.lynx_project_create(out_dir=str(tmp_path), filename="p",
                                        overwrite=True)
    assert forced["ok"]


def test_tool_validates_arguments(no_instance, tmp_path):
    assert server.lynx_project_create(out_dir="relative/dir")["error"] == "invalid"
    assert server.lynx_project_create(filename="a/b")["error"] == "invalid"
    assert server.lynx_project_create(audio_files=["x.wav"])["error"] == "invalid"
    missing = tmp_path / "nope.wav"
    assert server.lynx_project_create(out_dir=str(tmp_path),
                                      audio_files=[str(missing)])["error"] == "invalid"
    txt = tmp_path / "notes.txt"
    txt.write_text("hi")
    assert server.lynx_project_create(out_dir=str(tmp_path),
                                      audio_files=[str(txt)])["error"] == "invalid"
    mp3 = tmp_path / "loop.mp3"
    mp3.write_bytes(b"\xff\xfb" * 20)
    bad = server.lynx_project_create(out_dir=str(tmp_path), audio_files=[str(mp3)])
    assert bad["error"] == "invalid" and "length" in bad["detail"]
    assert not (tmp_path / "new-project.lynx").exists()
