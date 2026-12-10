"""Tests for the test host (state file, .pid detection) without a real LYNX."""

import os
from pathlib import Path

import pytest

from lynx_mcp import client, testhost


@pytest.fixture(autouse=True)
def isolated_data_dir(tmp_path, monkeypatch):
    """Keep state/log in tmp; point discovery at nothing; never let a real
    install location or a foreign environment leak in."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("ProgramFiles", str(tmp_path / "pf-absent"))
    monkeypatch.setenv("ProgramFiles(x86)", str(tmp_path / "pf86-absent"))
    monkeypatch.delenv("LYNX_EXE", raising=False)
    monkeypatch.setenv("LYNX_CONTROL_DISCOVERY", str(tmp_path / "no-conn.json"))
    return tmp_path


def test_state_file_roundtrip():
    assert testhost._read_state() is None
    testhost._write_state({"pid": 4242, "exe": str(Path("X:") / "x" / "LYNX.exe")})
    state = testhost._read_state()
    assert state == {"pid": 4242, "exe": str(Path("X:") / "x" / "LYNX.exe")}
    assert testhost._state_file().parent.exists()
    testhost._clear_state()
    assert testhost._read_state() is None


def test_is_our_instance_requires_matching_image(monkeypatch):
    assert not testhost._is_our_instance(None)
    state = {"pid": 1234, "exe": str(Path("X:") / "x" / "LYNX.exe")}
    monkeypatch.setattr(testhost, "_process_image", lambda pid: None)
    assert not testhost._is_our_instance(state)          # PID dead
    monkeypatch.setattr(testhost, "_process_image", lambda pid: "notepad.exe")
    assert not testhost._is_our_instance(state)          # PID reused!
    monkeypatch.setattr(testhost, "_process_image", lambda pid: "lynx.exe")
    assert testhost._is_our_instance(state)              # same image (case-insensitive)


def test_process_image_of_own_pid_is_python():
    # tasklist parsing against a process that really runs (this test process).
    image = testhost._process_image(os.getpid())
    if os.name == "nt":
        assert image and image.lower().startswith("python")
    else:  # pragma: no cover
        assert image is None


def test_process_image_survives_nonascii_tasklist_output(monkeypatch):
    """Regression: a localized tasklist output contains non-ASCII bytes."""
    class FakeCompleted:
        stdout = ('INFO: No Tasks running matching name "LYNX.exe".'.encode(
            "cp1252", errors="replace"))

    monkeypatch.setattr(client.subprocess, "run", lambda *a, **k: FakeCompleted())
    assert client.process_image(4242) is None

    class FakeTable:  # header with undecodable bytes, then a data row
        stdout = b"\x81\x81\x81\x81\r\nLYNX.exe\t4242\tConsole\t1\t50.000 K\r\n"

    monkeypatch.setattr(client.subprocess, "run", lambda *a, **k: FakeTable())
    assert client.process_image(4242) == "LYNX.exe"


def test_status_without_anything(capsys):
    assert testhost.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "no own instance recorded" in out
    assert "not available" in out


def test_stop_without_state_is_noop(capsys):
    assert testhost.main(["stop"]) == 0
    assert "nothing to do" in capsys.readouterr().out


def test_stop_discards_stale_state_but_kills_nothing(monkeypatch):
    testhost._write_state({"pid": 999999, "exe": str(Path("X:") / "x" / "LYNX.exe")})
    monkeypatch.setattr(testhost, "_process_image", lambda pid: None)
    assert testhost.main(["stop"]) == 0
    assert testhost._read_state() is None  # state cleaned up, no kill attempt


def test_exe_path_prefers_cli_then_env_then_state(tmp_path, monkeypatch):
    # no hard-coded paths: CLI > LYNX_EXE > state > installation search
    exe = tmp_path / "install" / "LYNX.exe"
    testhost._write_state({"pid": 1, "exe": str(tmp_path / "state" / "LYNX.exe")})
    monkeypatch.setenv("LYNX_EXE", str(exe))
    assert testhost._exe_path(str(tmp_path / "cli.exe")) == tmp_path / "cli.exe"
    assert testhost._exe_path() == exe
    monkeypatch.delenv("LYNX_EXE")
    assert testhost._exe_path() == tmp_path / "state" / "LYNX.exe"


def test_exe_path_searches_install_locations(tmp_path, monkeypatch):
    # no CLI/env/state: candidates from LOCALAPPDATA/%ProgramFiles% are checked
    found = tmp_path / "Programs" / "LYNX" / "LYNX.exe"
    found.parent.mkdir(parents=True)
    found.write_bytes(b"")
    assert testhost._exe_path() == found


def test_exe_path_none_without_any_hit(monkeypatch, capsys):
    # nothing found, no fixed default left - status stays usable
    assert testhost._exe_path() is None
    assert testhost.main(["status"]) == 0
    assert "LYNX_EXE" in capsys.readouterr().out
