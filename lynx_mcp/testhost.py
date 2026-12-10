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

def cmd_start(args: argparse.Namespace) -> int:
    state = _read_state()
    if _is_our_instance(state):
        print(f"LYNX is already running (PID {state['pid']}, started by testhost).")
        return 0

    exe = _exe_path(args.exe)
    if exe is None:
        print("ERROR: LYNX.exe not found - set the path via env LYNX_EXE or "
              "--exe (checked %LOCALAPPDATA%/%ProgramFiles% under "
              "LYNX[/Programs]).", file=sys.stderr)
        return 1
    if not exe.is_file():
        print(f"ERROR: LYNX.exe not found: {exe}", file=sys.stderr)
        print("Set the path with --exe or env LYNX_EXE.", file=sys.stderr)
        return 1

    env = dict(os.environ, LYNX_CONTROL_ENABLED="1")
    argv = [str(exe)]
    # LYNX only opens a project file when it is the FIRST argument
    # (safety::startupFileArgument), so the file comes before --demo.
    demo = bool(getattr(args, "demo", False))
    if args.project_file:
        argv.append(str(args.project_file))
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
            argv, env=env, cwd=str(exe.parent),
            stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=flags, **kwargs,
        )
    _write_state({"pid": proc.pid, "exe": str(exe), "started": time.time(), "demo": demo})
    print(f"LYNX started (PID {proc.pid}), Remote Control forced via "
          f"LYNX_CONTROL_ENABLED=1{' + demo mode' if demo else ''}. Log: {_log_file()}")
    if args.no_wait:
        return 0
    info = _wait_ready(args.timeout, expect_pid=proc.pid)
    if info is None:
        print(f"WARNING: discovery file did not appear after {args.timeout}s - "
              "is the Remote Control listener running? (testhost status)",
              file=sys.stderr)
        return 1
    match = "matches" if info.get("pid") == proc.pid else "WARNING: differs"
    print(f"Ready: discovery {info['protocol']}, port {info['port']}, "
          f"listener pid {info['pid']} ({match} with {proc.pid}).")
    return 0


def cmd_stop(args: argparse.Namespace) -> int:
    state = _read_state()
    if state is None:
        print("No instance started by testhost is known (nothing to do).")
        return 0
    pid = int(state["pid"])
    if not _is_our_instance(state):
        print(f"The state file names PID {pid}, but our LYNX process is not "
              "running there anymore - state discarded, no process terminated.")
        _clear_state()
        return 0

    graceful = ["taskkill", "/PID", str(pid)]
    if not args.force:
        subprocess.run(graceful, capture_output=True, check=False)
    else:
        subprocess.run(graceful + ["/F"], capture_output=True, check=False)

    deadline = time.monotonic() + args.timeout
    while time.monotonic() < deadline:
        if _process_image(pid) is None:
            break
        time.sleep(0.25)
    else:
        # graceful attempt did not get through (e.g. a dialog) -> hard cut
        subprocess.run(graceful + ["/F"], capture_output=True, check=False)
        time.sleep(0.5)
    gone = _process_image(pid) is None
    _clear_state()
    print(f"LYNX (PID {pid}) {'terminated.' if gone else 'termination unclear - please check.'}")
    return 0 if gone else 1


def cmd_status(args: argparse.Namespace) -> int:
    state = _read_state()
    running = _is_our_instance(state)
    print(f"state file  : {_state_file()}")
    if state is None:
        print("testhost    : no own instance recorded")
    else:
        alive = "running" if running else "no longer active"
        print(f"testhost    : PID {state['pid']} ({alive}), exe={state.get('exe')}")
    exe = _exe_path()
    exe_word = (f"{exe} ({'found' if exe.is_file() else 'MISSING'})"
                if exe else "not found (set env LYNX_EXE or --exe)")
    print(f"LYNX.exe    : {exe_word}")
    disc = client.default_discovery_path()
    print(f"discovery   : {disc}")
    try:
        info = client.load_discovery(disc)
        listener_alive = info.get("pid") and _process_image(int(info["pid"])) is not None
        state_word = "LYNX Remote Control active." if listener_alive \
            else "WARNING: orphaned discovery file (listener pid not alive)."
        print(f"              protocol {info['protocol']}, port {info['port']}, "
              f"listener pid {info['pid']} - {state_word}")
    except client.DiscoveryError as exc:
        print(f"              not available: {exc}")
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
