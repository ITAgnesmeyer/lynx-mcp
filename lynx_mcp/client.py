"""Client for `lynx-control/1`: discovery, HMAC handshake, ops, paging.

Ported from docs/REMOTE_CONTROL.md (state 2026-11). Hard rules:

- TCP to 127.0.0.1 only; JSON Lines, op frames <= 1 MiB / depth 64,
  handshake frames <= 1 KiB / depth 8.
- Validate the discovery file (protocol, required fields, private DACL with
  no reparse point); drop reconnects to a dead listener pid (protection
  against port reuse).
- Handshake `hello`/`challenge`/`auth`/`ready`; the server proof P is
  VERIFIED before our Q; comparison in constant time.
- One request per connection (close-after-result).
- NO automatic write retries; a lost write reply = `uncertain`.
- Never put the token in output, logs or prompts.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import socket
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

PROTOCOL = "lynx-control/1"
OP_MAX_FRAME = 1024 * 1024   # 1 MiB
OP_MAX_DEPTH = 64
HS_MAX_FRAME = 1024          # 1 KiB
HS_MAX_DEPTH = 8
PAGE_DEFAULT = 32768         # bytes per project.read page         # Bytes pro project.read-Seite
DOC_MAX_BYTES = 64 * 1024 * 1024

# Ops with write effect - never repeat automatically (PLAN.md sec. 4).
WRITE_OPS = frozenset({
    "project.edit", "pattern.create", "pattern.clone", "pattern.set",
    "pattern.replace_notes", "transport.play", "transport.stop",
    "history.undo", "history.redo",
})


class DiscoveryError(RuntimeError):
    """Discovery file is missing, orphaned, unsafe to read, or speaks another protocol."""


class ProtocolError(RuntimeError):
    """Wire format, frame limits or handshake verification violated."""


class LynxError(RuntimeError):
    """Error reported by LYNX (code invalid|busy|changed|limit|failed|uncertain)."""

    def __init__(self, message: str, code: str = "failed", uncertain: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.uncertain = uncertain


def default_discovery_path() -> Path:
    """Default path of the discovery file (env LYNX_CONTROL_DISCOVERY wins)."""
    env = os.environ.get("LYNX_CONTROL_DISCOVERY")
    if env:
        return Path(env)
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise DiscoveryError("APPDATA is not set and no --discovery was given")
    return Path(appdata) / "LYNX" / "control" / "connection.json"


def _windows_discovery_bytes(path: Path) -> bytes:
    """Windows branch of the private discovery read (ported from
    examples/remote_control.py, LYNX-SHARE): the file is opened with
    FILE_FLAG_OPEN_REPARSE_POINT, so the handle refers to the link itself
    rather than its target. Checked on that same handle: regular file with
    no reparse point, owner = current user, DACL grants SYSTEM
    (S-1-5-18) besides the owner. The read goes through exactly this handle
    (no TOCTOU window), capped at 16 KiB."""
    # guard purely for pyright's platform narrowing (ctypes.WinDLL and the
    # whole wintypes module exist only in the win32 type stubs)
    if sys.platform != "win32":
        raise DiscoveryError("the DACL check only runs on Windows")
    import ctypes as ct
    from ctypes import wintypes as wt

    kernel = ct.WinDLL("kernel32", use_last_error=True)
    advapi = ct.WinDLL("advapi32", use_last_error=True)
    kernel.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p,
                                   wt.DWORD, wt.DWORD, wt.HANDLE]
    kernel.CreateFileW.restype = wt.HANDLE
    kernel.CloseHandle.argtypes = [wt.HANDLE]
    kernel.GetCurrentProcess.restype = wt.HANDLE
    kernel.LocalFree.argtypes = [ct.c_void_p]
    kernel.GetFileInformationByHandleEx.argtypes = [wt.HANDLE, ct.c_int,
                                                    ct.c_void_p, wt.DWORD]
    kernel.ReadFile.argtypes = [wt.HANDLE, ct.c_void_p, wt.DWORD,
                                ct.POINTER(wt.DWORD), ct.c_void_p]
    advapi.OpenProcessToken.argtypes = [wt.HANDLE, wt.DWORD, ct.POINTER(wt.HANDLE)]
    advapi.GetTokenInformation.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p,
                                           wt.DWORD, ct.POINTER(wt.DWORD)]
    advapi.GetSecurityInfo.argtypes = [wt.HANDLE, ct.c_int, wt.DWORD,
                                       ct.POINTER(ct.c_void_p), ct.c_void_p,
                                       ct.POINTER(ct.c_void_p), ct.c_void_p,
                                       ct.POINTER(ct.c_void_p)]
    advapi.EqualSid.argtypes = [ct.c_void_p, ct.c_void_p]
    advapi.GetAclInformation.argtypes = [ct.c_void_p, ct.c_void_p, wt.DWORD, ct.c_int]
    advapi.GetAce.argtypes = [ct.c_void_p, wt.DWORD, ct.POINTER(ct.c_void_p)]
    advapi.ConvertSidToStringSidW.argtypes = [ct.c_void_p, ct.POINTER(wt.LPWSTR)]

    def require(cond: object, msg: str) -> None:
        # cond is object because the WinAPI calls return int (0 = failure) or
        # c_void_p.value (int | None); only a falsy value means "refuse".
        if not cond:
            raise DiscoveryError(f"discovery file is not private: {msg}")

    handle = kernel.CreateFileW(str(path), 0x80000000 | 0x00020000, 7, None, 3,
                               0x00200000, None)  # OPEN_EXISTING | OPEN_REPARSE_POINT
    if handle == wt.HANDLE(-1).value:
        if not path.is_file():
            raise DiscoveryError(
                f"discovery file not found: {path} "
                "(LYNX is not running or Remote Control is disabled)")
        raise DiscoveryError(f"discovery file cannot be opened: {path}")
    descriptor = ct.c_void_p()
    process_token = wt.HANDLE()
    try:
        attrs = (wt.DWORD * 2)()
        require(kernel.GetFileInformationByHandleEx(handle, 9, attrs, ct.sizeof(attrs)),
                "file attributes cannot be verified")
        require(not attrs[0] & (0x400 | 0x10),
                "it must be a regular file without a reparse point")
        owner, dacl = ct.c_void_p(), ct.c_void_p()
        require(advapi.GetSecurityInfo(handle, 1, 0x5, ct.byref(owner), None,
                                       ct.byref(dacl), None,
                                       ct.byref(descriptor)) == 0,
                "owner and DACL cannot be verified")
        require(dacl.value, "an explicit private DACL is required")
        require(advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8,
                                       ct.byref(process_token)),
                "the current user cannot be determined")
        needed = wt.DWORD()
        advapi.GetTokenInformation(process_token, 1, None, 0, ct.byref(needed))
        buf = ct.create_string_buffer(needed.value)
        require(advapi.GetTokenInformation(process_token, 1, buf, needed,
                                          ct.byref(needed)),
                "the user SID cannot be determined")
        current_sid = ct.cast(buf, ct.POINTER(ct.c_void_p))[0]
        require(advapi.EqualSid(owner, current_sid),
                "the file must be owned by the current user")
        info = (wt.DWORD * 3)()
        require(advapi.GetAclInformation(dacl, info, ct.sizeof(info), 2),
                "DACL entries cannot be verified")
        for index in range(info[0]):
            ace = ct.c_void_p()
            require(advapi.GetAce(dacl, index, ct.byref(ace)),
                    "a DACL entry cannot be verified")
            header = ct.cast(ace, ct.POINTER(ct.c_ubyte))
            if header[1] & 0x08:   # inherit-only: grants nothing to this file
                continue
            require(header[0] in (0, 1), "unsupported DACL entry")
            if header[0] == 1:     # deny-ACE -> nobody gains access that way
                continue
            ace_addr = ace.value or 0
            if not ace_addr:
                raise DiscoveryError(
                    "discovery file is not private: a DACL entry cannot "
                    "be verified")
            sid = ct.c_void_p(ace_addr + 8)
            if advapi.EqualSid(sid, current_sid):
                continue
            readable = wt.LPWSTR()
            require(advapi.ConvertSidToStringSidW(sid, ct.byref(readable)),
                    "a DACL SID cannot be verified")
            try:
                require(readable.value == "S-1-5-18",
                        "the file grants access to other users or groups")
            finally:
                kernel.LocalFree(ct.cast(readable, ct.c_void_p))
        data = ct.create_string_buffer(16385)
        count = wt.DWORD()
        require(kernel.ReadFile(handle, data, len(data), ct.byref(count), None),
                "the file cannot be read")
        require(count.value <= 16384, "discovery exceeds 16 KiB")
        return data.raw[:count.value]
    finally:
        if process_token:
            kernel.CloseHandle(process_token)
        if descriptor:
            kernel.LocalFree(descriptor)
        kernel.CloseHandle(handle)


def _posix_discovery_bytes(path: Path) -> bytes:
    """POSIX branch: O_NOFOLLOW, regular file, owner = current user, no
    group/other bits (mode 0600), capped at 16 KiB."""
    # getattr instead of direct attributes: under Windows this branch is dead
    # code (the NT branch runs there), and the type checker would not know
    # these names.
    o_nofollow = getattr(os, "O_NOFOLLOW", 0)
    o_nonblock = getattr(os, "O_NONBLOCK", 0)
    geteuid = getattr(os, "geteuid", None)
    if not (o_nofollow and o_nonblock and geteuid):
        raise DiscoveryError("platform without verifiable file permissions")
    fd = os.open(path, os.O_RDONLY | o_nofollow | o_nonblock)
    try:
        st = os.fstat(fd)
        if not (stat.S_ISREG(st.st_mode) and st.st_uid == geteuid()
                and not st.st_mode & 0o077):
            raise DiscoveryError(
                "discovery file is not private: it must be a regular file "
                "owned by the current user with mode 0600")
        if st.st_size > 16384:
            raise DiscoveryError("discovery exceeds 16 KiB")
        data = os.read(fd, 16385)
        if len(data) > 16384:
            raise DiscoveryError("discovery exceeds 16 KiB")
        return data
    finally:
        os.close(fd)


def _discovery_bytes(path: Path) -> bytes:
    return (_windows_discovery_bytes if os.name == "nt"
            else _posix_discovery_bytes)(path)


def load_discovery(path: Path) -> dict[str, Any]:
    """Reads and validates connection.json; raises on orphaned/foreign/unsafe files.

    The permission check (private_bytes) runs BEFORE parsing - the content of
    an unsafe file is never interpreted.
    """
    if not path.is_file():
        raise DiscoveryError(
            f"discovery file not found: {path} "
            "(LYNX is not running or Remote Control is disabled)"
        )
    try:
        raw = _discovery_bytes(path)
    except OSError as exc:
        raise DiscoveryError(f"discovery file cannot be read: {path}: {exc}") from exc
    try:
        info = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DiscoveryError(f"discovery file is unreadable: {path}: {exc}") from exc
    if not isinstance(info, dict):
        raise DiscoveryError("discovery file does not contain a JSON object")
    if info.get("protocol") != PROTOCOL:
        raise DiscoveryError(
            f"unexpected protocol {info.get('protocol')!r}, expected {PROTOCOL!r}"
        )
    if info.get("host", "127.0.0.1") != "127.0.0.1":
        raise DiscoveryError(
            f"unexpected address {info.get('host')!r}, expected 127.0.0.1"
        )
    for field in ("port", "pid", "token"):
        if field not in info:
            raise DiscoveryError(f"discovery file is missing field {field!r}")
    port, pid = info["port"], info["pid"]
    if not (isinstance(port, int) and not isinstance(port, bool)
            and 0 < port <= 65535):
        raise DiscoveryError("port is not a valid TCP port number")
    if not (isinstance(pid, int) and not isinstance(pid, bool) and pid > 0):
        raise DiscoveryError("pid is not a valid process id")
    token = info["token"]
    if not (isinstance(token, str) and len(token) == 64
            and all(c in "0123456789abcdef" for c in token)):
        raise DiscoveryError("token does not have the expected format (hex, 64 lower case)")
    return info


def process_image(pid: int) -> str | None:
    """Image name of the process, or None (dead/unknown) - Windows via tasklist.

    Serves the pid check against port reuse (PLAN.md sec. 1); tasklist output is
    localized, so decode the bytes with errors="replace".
    """
    try:
        raw = subprocess.run(
            ["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"],
            capture_output=True, check=False,
        ).stdout
    except (OSError, ValueError):
        return None
    for line in (raw or b"").decode("ascii", errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == str(int(pid)):
            return parts[0]
    return None


def _json_depth(obj: Any, limit: int) -> int:
    """Maximum nesting depth, iterative walk (recursion guard)."""
    depth = 1
    stack: list[tuple[Any, int]] = [(obj, 1)]
    while stack:
        node, d = stack.pop()
        depth = max(depth, d)
        if depth > limit:
            return depth
        if isinstance(node, dict):
            stack.extend((v, d + 1) for v in node.values())
        elif isinstance(node, list):
            stack.extend((v, d + 1) for v in node)
    return depth


def _require_hex(value: Any, length: int, what: str) -> str:
    if not (isinstance(value, str) and len(value) == length
            and all(c in "0123456789abcdef" for c in value)):
        raise ProtocolError(f"{what} does not have the expected format (hex, {length})")
    return value


class LynxClient:
    """Connects once per request (close-after-result) to the LYNX instance."""

    def __init__(self, discovery_path: Path | None = None, timeout: float = 10.0) -> None:
        self.discovery_path = discovery_path or default_discovery_path()
        self.timeout = timeout

    # --- connection + handshake --------------------------------------------

    def _info(self) -> dict[str, Any]:
        info = load_discovery(self.discovery_path)
        if process_image(int(info["pid"])) is None:
            raise DiscoveryError(
                f"discovery file is orphaned: listener pid {info['pid']} is not "
                "alive (LYNX ended without cleaning up?)"
            )
        return info

    def _connect(self, info: dict[str, Any]) -> socket.socket:
        sock = socket.create_connection(
            (info.get("host", "127.0.0.1"), int(info["port"])), timeout=self.timeout
        )
        try:
            self._handshake(sock, info["token"])
        except Exception:
            sock.close()
            raise
        return sock

    @staticmethod
    def _handshake(sock: socket.socket, token: str) -> None:
        c = secrets.token_hex(16)  # 32 hex characters
        _send_line(sock, {"type": "hello", "protocol": PROTOCOL, "nonce": c},
                   HS_MAX_FRAME, HS_MAX_DEPTH)
        ch = _recv_line(sock, HS_MAX_FRAME, HS_MAX_DEPTH)
        if ch.get("type") != "challenge" or ch.get("protocol") != PROTOCOL:
            raise ProtocolError("no challenge frame received")
        s = _require_hex(ch.get("nonce"), 32, "server nonce")
        p = _require_hex(ch.get("proof"), 64, "server proof")
        key = token.encode("ascii")  # ASCII text of the token, not its bytes
        expect = hmac.new(key, f"{PROTOCOL}\nserver\n{c}\n{s}".encode("ascii"),
                          hashlib.sha256).hexdigest()
        if not hmac.compare_digest(p, expect):
            # verify the server proof BEFORE sending our Q - otherwise no leak.
            raise ProtocolError("server proof invalid - connection dropped")
        q = hmac.new(key, f"{PROTOCOL}\nclient\n{c}\n{s}".encode("ascii"),
                     hashlib.sha256).hexdigest()
        _send_line(sock, {"type": "auth", "proof": q}, HS_MAX_FRAME, HS_MAX_DEPTH)
        rdy = _recv_line(sock, HS_MAX_FRAME, HS_MAX_DEPTH)
        if rdy.get("type") != "ready" or rdy.get("protocol") != PROTOCOL:
            raise ProtocolError("no ready frame received")

    # --- requests -----------------------------------------------------------

    def request(self, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """One request per connection; result or LynxError.

        Writes are never retried automatically; callers own that
        responsibility (PLAN.md sec. 4).
        """
        info = self._info()
        sock = self._connect(info)
        try:
            _send_line(sock, {"op": op, "args": args or {}}, OP_MAX_FRAME, OP_MAX_DEPTH)
            reply = _recv_line(sock, OP_MAX_FRAME, OP_MAX_DEPTH)
        finally:
            sock.close()
        if reply.get("ok") is True:
            result = reply.get("result")
            if not isinstance(result, dict):
                raise ProtocolError(f"{op}: result is not an object")
            return result
        raise LynxError(
            str(reply.get("error", "unknown error")),
            code=str(reply.get("code", "failed")),
            uncertain=bool(reply.get("uncertain")),
        )

    def call(self, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request(op, args)

    # --- paging over project.read -------------------------------------------

    def project_read_full(self, max_pages: int = 16,
                          page_limit: int = PAGE_DEFAULT) -> tuple[dict, dict]:
        """Read the whole document from one snapshot; returns (project_json, fence-meta).

        Fence-meta: snapshotId, documentHash, projectId, controlEpoch, revision.
        Note: full snapshots require stopped playback (per the docs) and can
        evict older snapshots.
        """
        first = self.request("project.read", {"limit": page_limit})
        chunks = [base64.b64decode(first["data"])]
        snapshot_id = first["snapshotId"]
        doc_hash = first["documentHash"]
        total = int(first["totalBytes"])
        pages = 1
        while first.get("nextOffset") is not None:
            if pages >= max_pages:
                raise LynxError(
                    f"paging cap reached ({max_pages} pages) - use a snapshot "
                    "with more pages, or lynx_snapshot", code="limit")
            first = self.request("project.read", {
                "snapshotId": snapshot_id, "expectedDocumentHash": doc_hash,
                "offset": int(first["nextOffset"]), "limit": page_limit})
            chunks.append(base64.b64decode(first["data"]))
            pages += 1
        blob = b"".join(chunks)
        if len(blob) != total or total > DOC_MAX_BYTES:
            raise ProtocolError(f"snapshot size {len(blob)} != totalBytes {total}")
        if hashlib.sha256(blob).hexdigest() != doc_hash:
            raise ProtocolError("documentHash verification failed")
        project = json.loads(blob.decode("utf-8"))
        meta = {k: first.get(k) for k in
                ("snapshotId", "documentHash", "projectId", "controlEpoch", "revision")}
        return project, meta

    def project_read_page(self, snapshot_id: str, doc_hash: str, offset: int,
                          page_limit: int = PAGE_DEFAULT) -> dict:
        return self.request("project.read", {
            "snapshotId": snapshot_id, "expectedDocumentHash": doc_hash,
            "offset": offset, "limit": page_limit})


def _send_line(sock: socket.socket, obj: dict, max_frame: int, max_depth: int) -> None:
    if _json_depth(obj, max_depth) > max_depth:
        raise ProtocolError("frame over depth limit")
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(data) + 1 > max_frame:
        raise ProtocolError("frame over size limit")
    sock.sendall(data + b"\n")


def _recv_line(sock: socket.socket, max_frame: int, max_depth: int) -> dict:
    buf = bytearray()
    while True:
        b = sock.recv(65536)
        if not b:
            raise ProtocolError("connection closed before end of frame")
        buf.extend(b)
        if b"\n" in buf:
            _, _, rest = buf.partition(b"\n")
            if rest:
                raise ProtocolError("received more than one frame per connection")
            break
        if len(buf) > max_frame:
            raise ProtocolError("frame over size limit")
    if len(buf) > max_frame:
        raise ProtocolError("frame over size limit")
    try:
        obj = json.loads(buf.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"not valid UTF-8 JSON: {exc}") from exc
    if not isinstance(obj, dict) or _json_depth(obj, max_depth) > max_depth:
        raise ProtocolError("frame is not an object / over depth limit")
    return obj
