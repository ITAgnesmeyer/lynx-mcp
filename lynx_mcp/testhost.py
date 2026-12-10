"""lynx-mcp test host: starts/stops LYNX.exe for tests with Remote Control.

LYNX is launched detached from the tool process with the environment variable
LYNX_CONTROL_ENABLED=1. The PID is recorded in a state file
(%LOCALAPPDATA%\\lynx-mcp\\testhost.json) so that `stop` only ever terminates
instances started by this tool - never someone else's instance.

For testing only; it is not a product hint on how to enable Remote Control in
LYNX (Settings -> General -> Remote control).

Usage:
    python -m lynx_mcp.testhost start [--exe PATH] [--project FILE] [--demo]
                                      [--no-wait] [--timeout SEC]
    python -m lynx_mcp.testhost stop  [--force] [--timeout SEC]
    python -m lynx_mcp.testhost status

Env: LYNX_EXE                 path to LYNX.exe (without it, the usual install
                               locations are searched, see _candidate_exes)
     LYNX_CONTROL_DISCOVERY   discovery file (default %APPDATA%\\LYNX\\control)

--demo starts LYNX in its developer automation mode (docs/DEMO_MODE.md in the
LYNX source): Remote Control additionally offers the ui.*/file.*/session.*
view operations (api.describe lists them). Never a normal user start.

The same three verbs exist as data-returning functions start()/stop()/
status() - that is what the MCP tool lynx_host calls (opt-in via env
LYNX_MCP_ALLOW_HOST=1).
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, TypeGuard

from . import client

PROCESS_IMAGE = "LYNX.exe"


def _candidate_exes() -> list[Path]:
    """Usual install locations - from OS variables only, no fixed drive letters.

    Per-user installers land under %LOCALAPPDATA%\\Programs, system-wide ones
    under %ProgramFiles%; LYNX installs both as <base>\\LYNX\\LYNX.exe.
    """
    cands = []
    for var in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(var)
        if base:
            cands.append(Path(base) / "LYNX" / "LYNX.exe")
            cands.append(Path(base) / "Programs" / "LYNX" / "LYNX.exe")
    return cands


def _data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
    return Path(base) / "lynx-mcp"


def _state_file() -> Path:
    return _data_dir() / "testhost.json"


def _log_file() -> Path:
    return _data_dir() / "lynx-run.log"


def _read_state() -> dict[str, Any] | None:
    try:
        state = json.loads(_state_file().read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_state(state: dict[str, Any]) -> None:
    _data_dir().mkdir(parents=True, exist_ok=True)
    _state_file().write_text(json.dumps(state, indent=2), encoding="utf-8")


def _clear_state() -> None:
    _state_file().unlink(missing_ok=True)


def _exe_path(cli_value: str | None = None) -> Path | None:
    """Resolves LYNX.exe: --exe > env LYNX_EXE > state file > install locations."""
    if cli_value:
        return Path(cli_value)
    env = os.environ.get("LYNX_EXE")
    if env:
        return Path(env)
    state = _read_state()
    if state and state.get("exe"):
        return Path(state["exe"])
    return next((c for c in _candidate_exes() if c.is_file()), None)


def _process_image(pid: int) -> str | None:
    """Image name of the process (Windows: tasklist), None if dead/unknown."""
    return client.process_image(pid)


def _is_our_instance(state: dict[str, Any] | None) -> TypeGuard[dict[str, Any]]:
    """Living proof: the recorded PID still runs AND is the same LYNX.exe."""
    if not state or not state.get("pid"):
        return False
    pid = int(state["pid"])
    image = _process_image(pid)
    expected = Path(state.get("exe", PROCESS_IMAGE)).name.lower()
    return image is not None and image.lower() == expected.lower()


def _wait_ready(timeout: float, expect_pid: int | None = None) -> dict[str, Any] | None:
    """Waits for a fresh discovery file; None on timeout.

    A file left behind (orphaned) by an earlier run is not accepted: its
    listener pid must either be ours or a live process.
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            info = client.load_discovery(client.default_discovery_path())
        except client.DiscoveryError:
            info = None
        if info is not None:
            lpid = info.get("pid")
            if expect_pid is None or lpid == expect_pid:
                return info
            if lpid and _process_image(int(lpid)) is not None:
                return info  # foreign but living instance
        time.sleep(0.25)
    return None


# --- commands ---------------------------------------------------------------

def _own_alive() -> int | None:
    """PID of a live instance that testhost itself started (0 = none)."""
    state = _read_state()
    return int(state["pid"]) if _is_our_instance(state) else None


def _discovery_lage() -> dict[str, Any]:
    """The discovery file as data: {discovery:..} or {discovery:{protocol,
    port,pid,listenerAlive}}; never a token."""
    disc = client.default_discovery_path()
    try:
        info = client.load_discovery(disc)
    except client.DiscoveryError as exc:
        return {"discovery": f"not available: {exc}"}
    return {"discovery": {
        "protocol": info.get("protocol"), "port": info.get("port"),
        "pid": info.get("pid"),
        "listenerAlive": bool(info.get("pid"))
        and _process_image(int(info["pid"])) is not None}}


def start(exe: str | None = None, project_file: str | None = None,
          demo: bool = False, wait: bool = True,
          timeout: float = 30.0) -> dict[str, Any]:
    """Machine-readable start (cmd_start prints this). Refuses to launch a
    second instance while a foreign LYNX still serves the discovery file."""
    own = _own_alive()
    if own:
        out: dict[str, Any] = {"ok": True, "action": "start",
                               "started": False, "already_running": True,
                               "pid": own}
        if wait:
            info = _wait_ready(timeout, expect_pid=own)
            out["ready"] = info is not None
            if info is not None:
                out.update(port=info.get("port"), listenerPid=info.get("pid"))
        return out
    exe_p = _exe_path(exe)
    if exe_p is None or not exe_p.is_file():
        where = f"at {exe_p}" if exe_p else (" (env LYNX_EXE unset, install "
                                            "locations searched: %LOCALAPPDATA%"
                                            "/%ProgramFiles% under LYNX)")
        return {"ok": False, "action": "start", "error": "no_exe",
                "detail": f"LYNX.exe not found{where} -- set env LYNX_EXE "
                          "or pass exe"}
    try:  # a live foreign listener shares the discovery file - hands off
        info = client.load_discovery(client.default_discovery_path())
        if info.get("pid") and _process_image(int(info["pid"])) is not None:
            return {"ok": False, "action": "start", "error": "foreign_running",
                    "detail": "a LYNX not started by testhost is running and "
                              f"serving remote control (PID {info['pid']}) -- "
                              "close it or work with the connect tools"}
    except client.DiscoveryError:
        pass

    env = dict(os.environ, LYNX_CONTROL_ENABLED="1")
    # LYNX only opens a project file when it is the FIRST argument
    # (safety::startupFileArgument), so the file comes before --demo.
    argv = [str(exe_p)]
    if project_file:
        argv.append(str(project_file))
    if demo:
        argv.append("--demo")
    _data_dir().mkdir(parents=True, exist_ok=True)
    with _log_file().open("ab") as log:
        flags = 0
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        else:  # pragma: no cover
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            argv, env=env, cwd=str(exe_p.parent),
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=flags, **kwargs,
        )
    _write_state({"pid": proc.pid, "exe": str(exe_p), "started": time.time(),
                  "demo": bool(demo)})
    out = {"ok": True, "action": "start", "started": True, "pid": proc.pid,
           "exe": str(exe_p), "demo": bool(demo), "log": str(_log_file())}
    if wait:
        info = _wait_ready(timeout, expect_pid=proc.pid)
        if info is None:
            out.update(ok=False, ready=False, warning="timeout",
                       detail=f"discovery did not appear within {timeout}s - "
                              "the app may still be starting; check with status")
        else:
            out.update(ready=True, protocol=info.get("protocol"),
                       port=info.get("port"), listenerPid=info.get("pid"),
                       pidMatches=info.get("pid") == proc.pid)
    return out


def stop(force: bool = False, timeout: float = 15.0) -> dict[str, Any]:
    """Terminate the instance testhost started - only that one (image check
    against PID reuse). No recorded instance is not an error."""
    state = _read_state()
    if state is None:
        return {"ok": True, "action": "stop", "terminated": False,
                "detail": "no instance started by testhost is known"}
    pid = int(state["pid"])
    if not _is_our_instance(state):
        _clear_state()
        return {"ok": True, "action": "stop", "terminated": False,
                "stale_state": True,
                "detail": f"PID {pid} is not our LYNX anymore - state "
                          "discarded, no process terminated"}

    graceful = ["taskkill", "/PID", str(pid)]
    if force:
        graceful.append("/F")
    subprocess.run(graceful, capture_output=True, check=False)

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _process_image(pid) is None:
            break
        time.sleep(0.25)
    else:
        # graceful attempt did not get through (e.g. a dialog) -> hard cut
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, check=False)
        time.sleep(0.5)
    gone = _process_image(pid) is None
    _clear_state()
    return {"ok": gone, "action": "stop", "terminated": gone, "pid": pid,
            "detail": None if gone else
            "termination unclear - please check (a dialog may hold it; "
            "force=true cuts hard)"}


def status() -> dict[str, Any]:
    """Machine-readable Lage (cmd_status prints this)."""
    state = _read_state()
    own_pid = _own_alive()
    if own_pid:
        inst: Any = {"pid": own_pid, "exe": (state or {}).get("exe"),
                     "demo": bool((state or {}).get("demo", False))}
    elif state:
        inst = "recorded but no longer running"
    else:
        inst = None
    out: dict[str, Any] = {"ok": True, "action": "status", "ownInstance": inst}
    exe_p = _exe_path()
    out["exe"] = (str(exe_p) if exe_p and exe_p.is_file() else
                  "not found (set env LYNX_EXE)")
    out.update(_discovery_lage())
    return out


def cmd_start(args: argparse.Namespace) -> int:
    r = start(args.exe, args.project_file, bool(getattr(args, "demo", False)),
              wait=not args.no_wait, timeout=args.timeout)
    if r.get("error") == "no_exe":
        print(f"ERROR: {r['detail']}", file=sys.stderr)
        return 1
    if r.get("error") == "foreign_running":
        print(f"ERROR: {r['detail']}", file=sys.stderr)
        return 1
    if r.get("already_running"):
        print(f"LYNX is already running (PID {r['pid']}, started by testhost).")
        return 0
    print(f"LYNX started (PID {r['pid']}), Remote Control forced via "
          f"LYNX_CONTROL_ENABLED=1{' + demo mode' if r['demo'] else ''}. "
          f"Log: {r['log']}")
    if not r.get("ready"):
        if not r.get("warning"):
            print("READY skipped (--no-wait).")
            return 0
        print(f"WARNING: discovery file did not appear after {args.timeout}s - "
              "is the Remote Control listener running? (testhost status)",
              file=sys.stderr)
        return 1
    match = "matches" if r.get("pidMatches") else "WARNING: differs"
    print(f"Ready: discovery protocol {r['protocol']}, port {r['port']}, "
          f"listener pid {r['listenerPid']} ({match} with {r['pid']}).")
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    r = stop(force=args.force, timeout=args.timeout)
    if r.get("stale_state"):
        print("The state file names a process that is no longer ours - "
              "state discarded, no process terminated.")
        return 0
    if not r.get("terminated") and r.get("pid") is None:
        print("No instance started by testhost is known (nothing to do).")
        return 0
    print(f"LYNX (PID {r['pid']}) "
          f"{'terminated.' if r['terminated'] else 'termination unclear - please check.'}")
    return 0 if r["terminated"] else 1


def cmd_status(args: argparse.Namespace) -> int:
    r = status()
    print(f"state file  : {_state_file()}")
    own = r["ownInstance"]
    if own == "recorded but no longer running":
        print("testhost    : recorded instance is no longer active")
    elif own is None:
        print("testhost    : no own instance recorded")
    else:
        print(f"testhost    : PID {own['pid']} (running), exe={own['exe']}")
    print(f"LYNX.exe    : {r['exe']}")
    disc = r["discovery"]
    if isinstance(disc, str):
        print(f"discovery   : {disc}")
    else:
        state_word = ("LYNX Remote Control active." if disc["listenerAlive"]
                      else "WARNING: orphaned discovery file (listener pid not alive).")
        print(f"discovery   : protocol {disc['protocol']}, port {disc['port']}, "
              f"listener pid {disc['pid']} - {state_word}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="lynx_mcp.testhost",
        description="start/stop LYNX.exe for tests (Remote Control via "
                    "LYNX_CONTROL_ENABLED=1).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_start = sub.add_parser("start", help="launch LYNX detached and wait for discovery")
    p_start.add_argument("--exe",
                         help="path to LYNX.exe (default: env LYNX_EXE, else a search "
                              "of the install locations)")
    p_start.add_argument("--project", "--projekt", dest="project_file", metavar="FILE",
                         help="open this project file at startup (best effort)")
    p_start.add_argument("--demo", action="store_true",
                         help="start LYNX in developer automation mode (--demo: extra "
                              "ui.*/file.save/file.export/... view operations)")
    p_start.add_argument("--no-wait", action="store_true",
                         help="do not wait for the discovery file")
    p_start.add_argument("--timeout", type=float, default=30.0,
                         help="time to wait for discovery in seconds (default 30)")
    p_start.set_defaults(func=cmd_start)

    p_stop = sub.add_parser("stop", help="terminate the instance started by testhost")
    p_stop.add_argument("--force", action="store_true",
                        help="terminate hard right away (no close signal)")
    p_stop.add_argument("--timeout", type=float, default=15.0,
                        help="grace period before the hard cut, in seconds (default 15)")
    p_stop.set_defaults(func=cmd_stop)

    p_status = sub.add_parser("status", help="show instance, exe and discovery state")
    p_status.set_defaults(func=cmd_status)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
