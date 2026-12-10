"""Smoke tests for the repo skeleton (M0).

The mock listeners for handshake and ops follow in M1 (sec. 6: tests/).
"""

import lynx_mcp
from lynx_mcp import client, fence

from .mock_lynx import private_file


def test_version_present():
    assert isinstance(lynx_mcp.__version__, str) and lynx_mcp.__version__


def test_default_discovery_path(monkeypatch, tmp_path):
    monkeypatch.setenv("LYNX_CONTROL_DISCOVERY", str(tmp_path / "conn.json"))
    assert client.default_discovery_path() == tmp_path / "conn.json"


def test_load_discovery_rejects_missing(tmp_path):
    try:
        client.load_discovery(tmp_path / "nope.json")
    except client.DiscoveryError:
        return
    raise AssertionError("expected DiscoveryError")


def test_load_discovery_rejects_foreign_protocol(tmp_path):
    p = tmp_path / "conn.json"
    p.write_text('{"protocol": "lynx-control/0", "port": 1, "pid": 2, "token": "x"}')
    private_file(p)  # safe file content, so it fails on the check itself
    try:
        client.load_discovery(p)
    except client.DiscoveryError as exc:
        assert "lynx-control/1" in str(exc)
        return
    raise AssertionError("expected DiscoveryError")


def test_fence_requires_fresh_read():
    f = fence.Fence()
    try:
        f.require_fresh("project.edit")
    except fence.StaleFenceError:
        pass
    else:
        raise AssertionError("expected StaleFenceError")
    f.observe(project_id="p1", control_epoch=3, revision=10)
    f.require_fresh("project.edit")  # must not raise now
    f.mark_stale("changed")
    assert f.stale_reason == "changed"
