"""M1 tests: client.py against the mock listener (handshake, ops, paging, fence).

Negative tests from PLAN.md sec. 5/M1: stale or tampered discovery files and a
server with a wrong proof are rejected without our Q ever leaving the process.
Sec. 4 permissions: unsafe discovery files (reparse point, foreign DACL, world
readable) are refused before the content is ever parsed.
"""

import hashlib
import json
import os
import secrets
import subprocess

import pytest

from lynx_mcp import client

from .mock_lynx import MockLynx, make_read_pages, private_file


@pytest.fixture
def mock(tmp_path, monkeypatch):
    m = MockLynx()
    m.start()
    m.write_discovery(tmp_path / "connection.json")
    monkeypatch.setenv("LYNX_CONTROL_DISCOVERY", str(tmp_path / "connection.json"))
    yield m
    m.stop()


def _client(m):
    return client.LynxClient(client.default_discovery_path())


def test_handshake_and_status_roundtrip(mock):
    mock.respond("status", {"projectId": "p1", "controlEpoch": "e1",
                           "revision": 42, "bpm": 130.0})
    result = _client(mock).request("status")
    assert result["revision"] == 42
    assert mock.requests[0]["op"] == "status"
    assert mock.client_proofs_ok == [True]


def test_server_proof_verified_before_auth_sent(tmp_path, monkeypatch):
    # Replace the discovery token with a different one -> proof P fails and our
    # Q must never reach the socket.
    m = MockLynx(token=secrets.token_hex(32))
    m.start()
    p = tmp_path / "connection.json"
    m.write_discovery(p)
    info = json.loads(p.read_text())
    info["token"] = "0" * 64  # tampered / wrong
    p.write_text(json.dumps(info))
    monkeypatch.setenv("LYNX_CONTROL_DISCOVERY", str(p))
    with pytest.raises(client.ProtocolError, match="server proof"):
        _client(m).request("status")
    assert m.client_proofs_ok == []  # Q was never checked or sent
    m.stop()


def test_stale_discovery_pid_rejected(tmp_path, monkeypatch):
    m = MockLynx()
    m.start()
    p = tmp_path / "connection.json"
    m.write_discovery(p, pid=0x7FF00000)  # very unlikely to be alive
    monkeypatch.setenv("LYNX_CONTROL_DISCOVERY", str(p))
    with pytest.raises(client.DiscoveryError, match="orphaned"):
        _client(m).request("status")
    assert m.client_proofs_ok == []  # no handshake attempt at all
    m.stop()


def test_error_codes_map_to_lynxerror(mock):
    mock.error("pattern.set", "revision differs", "changed")
    with pytest.raises(client.LynxError) as excinfo:
        _client(mock).request("pattern.set", {"index": 0, "name": "X"})
    assert excinfo.value.code == "changed"
    assert not excinfo.value.uncertain


def test_uncertain_error_flagged(mock):
    mock.error("project.edit", "response time", "uncertain", uncertain=True)
    with pytest.raises(client.LynxError) as excinfo:
        _client(mock).request("project.edit", {"patch": []})
    assert excinfo.value.uncertain


def test_project_read_full_paging_with_utf8_split(mock):
    doc = json.dumps({"bpm": 130.0, "patterns": [{"name": "Chairs"},
                                                 {"name": "Bridge"}]},
                     ensure_ascii=False).encode("utf-8")
    mock.respond("project.read", make_read_pages(doc, page_size=7))  # inside umlauts
    project, meta = _client(mock).project_read_full(max_pages=50, page_limit=7)
    assert project["patterns"][0]["name"] == "Chairs"
    assert meta["documentHash"] == hashlib.sha256(doc).hexdigest()
    assert meta["revision"] == 7


def test_paging_cap_enforced(mock):
    doc = b'{"a":' + b" " * 300 + b'1}'
    mock.respond("project.read", make_read_pages(doc, page_size=8))
    with pytest.raises(client.LynxError) as excinfo:
        _client(mock).project_read_full(max_pages=4, page_limit=8)
    assert excinfo.value.code == "limit"


def test_frame_size_limit_blocks_oversized_request(mock):
    with pytest.raises(client.ProtocolError, match="size limit"):
        _client(mock).request("project.read", {"blob": "x" * (1024 * 1024)})


def test_close_after_result_one_op_per_connection(mock):
    mock.respond("status", {"projectId": "p", "controlEpoch": "e", "revision": 1})
    c = _client(mock)
    c.request("status")
    c.request("status")
    assert len(mock.requests) == 2
    assert len(mock.client_proofs_ok) == 2  # two handshakes = two connections


# --- sec. 4 discovery permissions (private_bytes) -------------------------------

GOOD = json.dumps({"protocol": "lynx-control/1", "host": "127.0.0.1",
                   "port": 1, "pid": 1, "token": "0" * 64})


def test_discovery_accepts_private_file(tmp_path):
    p = tmp_path / "connection.json"
    p.write_text(GOOD)
    assert client.load_discovery(private_file(p))["port"] == 1


def test_discovery_rejects_symlink(tmp_path):
    real = tmp_path / "real.json"
    real.write_text(GOOD)
    private_file(real)
    link = tmp_path / "connection.json"
    try:
        link.symlink_to(real)
    except (OSError, NotImplementedError):
        pytest.skip("symlinks cannot be created here")
    with pytest.raises(client.DiscoveryError, match="reparse|private|unreadable"):
        client.load_discovery(link)


@pytest.mark.skipif(os.name != "nt", reason="Windows DACL")
def test_discovery_rejects_loose_dacl(tmp_path):
    p = tmp_path / "connection.json"
    p.write_text(GOOD)
    private_file(p)
    subprocess.run(["icacls", str(p), "/grant:r", "*S-1-1-0:R"],  # Everyone
                   capture_output=True, check=True)
    with pytest.raises(client.DiscoveryError, match="other users"):
        client.load_discovery(p)


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_discovery_rejects_world_readable(tmp_path):
    p = tmp_path / "connection.json"
    p.write_text(GOOD)
    private_file(p)
    os.chmod(p, 0o644)
    with pytest.raises(client.DiscoveryError, match="private"):
        client.load_discovery(p)
