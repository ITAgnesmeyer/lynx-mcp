"""Command line for lynx-mcp.

Invocation:
    lynx-mcp            (alias for `serve`, MCP server over stdio)
    python -m lynx_mcp  (same entry point)

Subcommands:
    serve   start the MCP server over stdio (stdout belongs to the protocol,
            diagnostics go to stderr)
    probe   test the connection to a running LYNX instance once and print
            describe/status (no MCP server involved)

Configuration:
    --discovery <path>  or  env LYNX_CONTROL_DISCOVERY
    default: %APPDATA%\\LYNX\\control\\connection.json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__, client


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lynx-mcp",
        description=(
            "MCP server (stdio) that exposes the local lynx-control/1 API of a "
            "running LYNX-SHARE instance as tools."
        ),
    )
    parser.add_argument(
        "--discovery",
        metavar="PATH",
        default=os.environ.get("LYNX_CONTROL_DISCOVERY"),
        help=(
            "path to the discovery file (connection.json). "
            "Default: $LYNX_CONTROL_DISCOVERY, else "
            "%%APPDATA%%\\LYNX\\control\\connection.json"
        ),
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="start the MCP server over stdio (default)")
    sub.add_parser(
        "probe",
        help="test discovery + connection once (describe/status, no MCP)",
    )
    return parser


def _serve(discovery_path: Path) -> int:
    from . import server  # late import: keeps --help dependency-free

    server.run(discovery_path=discovery_path)
    return 0


def _probe(discovery_path: Path) -> int:
    print(f"discovery file: {discovery_path}", file=sys.stderr)
    try:
        info = client.load_discovery(discovery_path)
    except client.DiscoveryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        print(
            "note: enable Remote Control in LYNX "
            "(Settings -> General -> Remote control, default: off).",
            file=sys.stderr,
        )
        return 2
    listener = client.process_image(int(info["pid"]))
    if listener is None:
        print(f"WARNING: discovery file is orphaned - listener pid {info['pid']} "
              "is not alive (LYNX ended without cleaning up?).", file=sys.stderr)
        return 2
    print(f"OK: {info['protocol']}, port {info['port']}, pid {info['pid']} "
          f"(process {info['pid']} is {listener}).", file=sys.stderr)
    conn = client.LynxClient(discovery_path)
    try:
        desc = conn.request("api.describe")
        ops = desc.get("ops") or desc.get("operations") or []
        names = sorted(o if isinstance(o, str) else o.get("name", "?") for o in ops)
        print(f"api.describe: {len(names)} ops supported.", file=sys.stderr)
        print("  " + ", ".join(names), file=sys.stderr)
        status = conn.request("status")
        shown = {k: v for k, v in status.items()
                 if k in ("projectId", "controlEpoch", "revision", "bpm", "tempo",
                          "transport", "position", "playback") or k.endswith("Count")}
        print(f"status: {json.dumps(shown)}", file=sys.stderr)
    except client.LynxError as exc:
        print(f"ERROR from LYNX [{exc.code}]: {exc}", file=sys.stderr)
        return 1
    except client.ProtocolError as exc:
        print(f"PROTOCOL ERROR: {exc}", file=sys.stderr)
        return 1
    print("Handshake + ops OK - Remote Control reachable.", file=sys.stderr)
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    discovery_path = (
        Path(args.discovery) if args.discovery else client.default_discovery_path()
    )
    command = args.command or "serve"
    if command == "probe":
        return _probe(discovery_path)
    return _serve(discovery_path)


if __name__ == "__main__":
    sys.exit(main())
