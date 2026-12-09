"""Client für `lynx-control/1`: Discovery, HMAC-Handshake, Ops, Paging.

Portiert nach docs/REMOTE_CONTROL.md (Stand 2026-11). Harte Regeln:

- Nur TCP nach 127.0.0.1; JSON Lines, Op-Frames <= 1 MiB / Tiefe 64,
  Handshake-Frames <= 1 KiB / Tiefe 8.
- Discovery-Datei validieren (Protokoll, Pflichtfelder, private DACL ohne
  Reparse-Point); verworfene Reconnects an toter Listener-pid (Schutz gegen
  Port-Wiederverwendung).
- Handshake `hello`/`challenge`/`auth`/`ready`; Server-Proof P wird vor
  unserem Q VERIFIZIERT; Vergleich in konstanter Zeit.
- Eine Anfrage pro Verbindung (close-after-result).
- KEINE automatischen Write-Retries; verlorene Write-Antwort = `uncertain`.
- Token niemals in Ausgaben, Logs oder Prompts.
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
from pathlib import Path
from typing import Any

PROTOCOL = "lynx-control/1"
OP_MAX_FRAME = 1024 * 1024   # 1 MiB
OP_MAX_DEPTH = 64
HS_MAX_FRAME = 1024          # 1 KiB
HS_MAX_DEPTH = 8
PAGE_DEFAULT = 32768         # Bytes pro project.read-Seite
DOC_MAX_BYTES = 64 * 1024 * 1024

# Ops mit Schreibwirkung — niemals automatisch wiederholen (PLAN.md §4).
WRITE_OPS = frozenset({
    "project.edit", "pattern.create", "pattern.clone", "pattern.set",
    "pattern.replace_notes", "transport.play", "transport.stop",
    "history.undo", "history.redo",
})


class DiscoveryError(RuntimeError):
    """Discovery-Datei fehlt, ist verwaist, unberechtigbar oder fremd-protokollig."""


class ProtocolError(RuntimeError):
    """Wire-Format, Frame-Limits oder Handshake-Verifikation verletzt."""


class LynxError(RuntimeError):
    """Von LYNX gemeldeter Fehler (code invalid|busy|changed|limit|failed|uncertain)."""

    def __init__(self, message: str, code: str = "failed", uncertain: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.uncertain = uncertain


def default_discovery_path() -> Path:
    """Standardpfad der Discovery-Datei (Env LYNX_CONTROL_DISCOVERY hat Vorrang)."""
    env = os.environ.get("LYNX_CONTROL_DISCOVERY")
    if env:
        return Path(env)
    appdata = os.environ.get("APPDATA")
    if not appdata:
        raise DiscoveryError("APPDATA nicht gesetzt und kein --discovery übergeben")
    return Path(appdata) / "LYNX" / "control" / "connection.json"


def _windows_discovery_bytes(path: Path) -> bytes:
    """Windows-Zweig der privaten Discovery-Lektüre (Port aus
    examples/remote_control.py, LYNX-SHARE): die Datei wird mit
    FILE_FLAG_OPEN_REPARSE_POINT geöffnet — der Handle zeigt also auf das
    Link selbst, nicht auf sein Ziel. Am selben Handle werden geprüft:
    reguläre Datei ohne Reparse-Point, Owner = aktueller User, DACL enthält
    außer dem Owner nur SYSTEM (S-1-5-18). Gelesen wird über genau dieses
    Handle (kein TOCTOU-Fenster), kap auf 16 KiB."""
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
        # cond ist object, weil die WinAPI-Zugriffe int (0 = Fehler) oder
        # c_void_p.value (int | None) liefern; nur falsy bedeutet Ablehnung.
        if not cond:
            raise DiscoveryError(f"Discovery-Datei nicht privat: {msg}")

    handle = kernel.CreateFileW(str(path), 0x80000000 | 0x00020000, 7, None, 3,
                               0x00200000, None)  # OPEN_EXISTING | OPEN_REPARSE_POINT
    if handle == wt.HANDLE(-1).value:
        if not path.is_file():
            raise DiscoveryError(
                f"Discovery-Datei nicht gefunden: {path} "
                "(LYNX läuft nicht oder Remote Control ist deaktiviert)")
        raise DiscoveryError(f"Discovery-Datei kann nicht geöffnet werden: {path}")
    descriptor = ct.c_void_p()
    process_token = wt.HANDLE()
    try:
        attrs = (wt.DWORD * 2)()
        require(kernel.GetFileInformationByHandleEx(handle, 9, attrs, ct.sizeof(attrs)),
                "Attribute der Datei sind nicht prüfbar")
        require(not attrs[0] & (0x400 | 0x10),
                "es muss eine reguläre Datei ohne Reparse-Point sein")
        owner, dacl = ct.c_void_p(), ct.c_void_p()
        require(advapi.GetSecurityInfo(handle, 1, 0x5, ct.byref(owner), None,
                                       ct.byref(dacl), None,
                                       ct.byref(descriptor)) == 0,
                "Owner und DACL sind nicht prüfbar")
        require(dacl.value, "es braucht eine explizite private DACL")
        require(advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8,
                                       ct.byref(process_token)),
                "der aktuelle User ist nicht ermittelbar")
        needed = wt.DWORD()
        advapi.GetTokenInformation(process_token, 1, None, 0, ct.byref(needed))
        buf = ct.create_string_buffer(needed.value)
        require(advapi.GetTokenInformation(process_token, 1, buf, needed,
                                          ct.byref(needed)),
                "die User-SID ist nicht ermittelbar")
        current_sid = ct.cast(buf, ct.POINTER(ct.c_void_p))[0]
        require(advapi.EqualSid(owner, current_sid),
                "die Datei muss dem aktuellen User gehören")
        info = (wt.DWORD * 3)()
        require(advapi.GetAclInformation(dacl, info, ct.sizeof(info), 2),
                "DACL-Einträge sind nicht prüfbar")
        for index in range(info[0]):
            ace = ct.c_void_p()
            require(advapi.GetAce(dacl, index, ct.byref(ace)),
                    "ein DACL-Eintrag ist nicht prüfbar")
            header = ct.cast(ace, ct.POINTER(ct.c_ubyte))
            if header[1] & 0x08:   # inherit-only: gewährt dieser Datei nichts
                continue
            require(header[0] in (0, 1), "nicht unterstützter DACL-Eintrag")
            if header[0] == 1:     # deny-ACE -> niemand hat dadurch Zugriff
                continue
            ace_addr = ace.value or 0
            if not ace_addr:
                raise DiscoveryError(
                    "Discovery-Datei nicht privat: ein DACL-Eintrag ist "
                    "nicht prüfbar")
            sid = ct.c_void_p(ace_addr + 8)
            if advapi.EqualSid(sid, current_sid):
                continue
            readable = wt.LPWSTR()
            require(advapi.ConvertSidToStringSidW(sid, ct.byref(readable)),
                    "eine DACL-SID ist nicht prüfbar")
            try:
                require(readable.value == "S-1-5-18",
                        "die Datei gewährt Zugriff für andere User oder Gruppen")
            finally:
                kernel.LocalFree(ct.cast(readable, ct.c_void_p))
        data = ct.create_string_buffer(16385)
        count = wt.DWORD()
        require(kernel.ReadFile(handle, data, len(data), ct.byref(count), None),
                "die Datei kann nicht gelesen werden")
        require(count.value <= 16384, "Discovery überschreitet 16 KiB")
        return data.raw[:count.value]
    finally:
        if process_token:
            kernel.CloseHandle(process_token)
        if descriptor:
            kernel.LocalFree(descriptor)
        kernel.CloseHandle(handle)


def _posix_discovery_bytes(path: Path) -> bytes:
    """POSIX-Zweig: O_NOFOLLOW, reguläre Datei, Owner = aktueller User,
    keine Gruppen-/Other-Bits (mode 0600), Kap 16 KiB."""
    # getattr statt direkter Attribute: dieser Zweig ist unter Windows toter
    # Code (dort läuft der NT-Zweig), die Typprüfung kennt die Namen dann nicht.
    o_nofollow = getattr(os, "O_NOFOLLOW", 0)
    o_nonblock = getattr(os, "O_NONBLOCK", 0)
    geteuid = getattr(os, "geteuid", None)
    if not (o_nofollow and o_nonblock and geteuid):
        raise DiscoveryError("Plattform ohne prüfbare Dateirechte")
    fd = os.open(path, os.O_RDONLY | o_nofollow | o_nonblock)
    try:
        st = os.fstat(fd)
        if not (stat.S_ISREG(st.st_mode) and st.st_uid == geteuid()
                and not st.st_mode & 0o077):
            raise DiscoveryError(
                "Discovery-Datei nicht privat: es muss eine reguläre Datei des "
                "aktuellen Users mit Mode 0600 sein")
        if st.st_size > 16384:
            raise DiscoveryError("Discovery überschreitet 16 KiB")
        data = os.read(fd, 16385)
        if len(data) > 16384:
            raise DiscoveryError("Discovery überschreitet 16 KiB")
        return data
    finally:
        os.close(fd)


def _discovery_bytes(path: Path) -> bytes:
    return (_windows_discovery_bytes if os.name == "nt"
            else _posix_discovery_bytes)(path)


def load_discovery(path: Path) -> dict[str, Any]:
    """Liest und prüft connection.json; wirft bei verwaister/fremder/unsicherer Datei.

    Die Berechtigungsprüfung (private_bytes) passiert VOR dem Parsen — der
    Inhalt einer unsicheren Datei wird nie interpretiert.
    """
    if not path.is_file():
        raise DiscoveryError(
            f"Discovery-Datei nicht gefunden: {path} "
            "(LYNX läuft nicht oder Remote Control ist deaktiviert)"
        )
    try:
        raw = _discovery_bytes(path)
    except OSError as exc:
        raise DiscoveryError(f"Discovery-Datei nicht lesbar: {path}: {exc}") from exc
    try:
        info = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DiscoveryError(f"Discovery-Datei unlesbar: {path}: {exc}") from exc
    if not isinstance(info, dict):
        raise DiscoveryError("Discovery-Datei enthält kein JSON-Objekt")
    if info.get("protocol") != PROTOCOL:
        raise DiscoveryError(
            f"unerwartetes Protokoll {info.get('protocol')!r}, erwarte {PROTOCOL!r}"
        )
    if info.get("host", "127.0.0.1") != "127.0.0.1":
        raise DiscoveryError(
            f"unerwartete Adresse {info.get('host')!r}, erwarte 127.0.0.1"
        )
    for field in ("port", "pid", "token"):
        if field not in info:
            raise DiscoveryError(f"Discovery-Datei fehlt Feld {field!r}")
    port, pid = info["port"], info["pid"]
    if not (isinstance(port, int) and not isinstance(port, bool)
            and 0 < port <= 65535):
        raise DiscoveryError("port ist keine gültige TCP-Portnummer")
    if not (isinstance(pid, int) and not isinstance(pid, bool) and pid > 0):
        raise DiscoveryError("pid ist keine gültige Prozess-ID")
    token = info["token"]
    if not (isinstance(token, str) and len(token) == 64
            and all(c in "0123456789abcdef" for c in token)):
        raise DiscoveryError("token hat nicht das erwartete Format (hex, 64 klein)")
    return info


def process_image(pid: int) -> str | None:
    """Bildname des Prozesses oder None (tot/unbekannt) — Windows via tasklist.

    Dient der pid-Prüfung gegen Port-Wiederverwendung (PLAN.md §1); tasklist ist
    lokalisiert, daher bytes mit errors="replace" decodieren.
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
    """Max. Verschachtelungstiefe, iterativer Walk ( Rekursionsschutz)."""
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
        raise ProtocolError(f"{what} hat nicht das erwartete Format (hex, {length})")
    return value


class LynxClient:
    """Verbindet pro Anfrage einmal (close-after-result) zur LYNX-Instanz."""

    def __init__(self, discovery_path: Path | None = None, timeout: float = 10.0) -> None:
        self.discovery_path = discovery_path or default_discovery_path()
        self.timeout = timeout

    # --- Verbindung + Handshake ---------------------------------------------

    def _info(self) -> dict[str, Any]:
        info = load_discovery(self.discovery_path)
        if process_image(int(info["pid"])) is None:
            raise DiscoveryError(
                f"Discovery-Datei verwaist: Listener-pid {info['pid']} lebt nicht "
                "(LYNX ohne Bereinigung beendet?)"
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
        c = secrets.token_hex(16)  # 32 hex-Zeichen
        _send_line(sock, {"type": "hello", "protocol": PROTOCOL, "nonce": c},
                   HS_MAX_FRAME, HS_MAX_DEPTH)
        ch = _recv_line(sock, HS_MAX_FRAME, HS_MAX_DEPTH)
        if ch.get("type") != "challenge" or ch.get("protocol") != PROTOCOL:
            raise ProtocolError("kein challenge-Frame empfangen")
        s = _require_hex(ch.get("nonce"), 32, "server nonce")
        p = _require_hex(ch.get("proof"), 64, "server proof")
        key = token.encode("ascii")  # ASCII-Text des Tokens, nicht die Bytes
        expect = hmac.new(key, f"{PROTOCOL}\nserver\n{c}\n{s}".encode("ascii"),
                          hashlib.sha256).hexdigest()
        if not hmac.compare_digest(p, expect):
            # Server-Proof VOR unserem Q prüfen — sonst kein Credential-Leak.
            raise ProtocolError("Server-Proof ungültig — Verbindung verworfen")
        q = hmac.new(key, f"{PROTOCOL}\nclient\n{c}\n{s}".encode("ascii"),
                     hashlib.sha256).hexdigest()
        _send_line(sock, {"type": "auth", "proof": q}, HS_MAX_FRAME, HS_MAX_DEPTH)
        rdy = _recv_line(sock, HS_MAX_FRAME, HS_MAX_DEPTH)
        if rdy.get("type") != "ready" or rdy.get("protocol") != PROTOCOL:
            raise ProtocolError("kein ready-Frame empfangen")

    # --- Anfragen ------------------------------------------------------------

    def request(self, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Eine Anfrage pro Verbindung; Ergebnis oder LynxError.

        Writes werden niemals automatisch wiederholt; Aufrufer tragen die
        Verantwortung (PLAN.md §4).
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
                raise ProtocolError(f"{op}: result ist kein Objekt")
            return result
        raise LynxError(
            str(reply.get("error", "unbekannter Fehler")),
            code=str(reply.get("code", "failed")),
            uncertain=bool(reply.get("uncertain")),
        )

    def call(self, op: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.request(op, args)

    # --- Paging über project.read ---------------------------------------------

    def project_read_full(self, max_pages: int = 16,
                          page_limit: int = PAGE_DEFAULT) -> tuple[dict, dict]:
        """Komplettes Dokument aus einem Snapshot lesen; (projekt_json, fence-meta).

        Fence-meta: snapshotId, documentHash, projectId, controlEpoch, revision.
        Achtung: Vollsnapshots erfordern gestopptes Playback (Doku) und können
        alte Snapshots verdrängen.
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
                    f"paging cap erreicht ({max_pages} Seiten) — Snapshot mit "
                    "mehr Seiten oder lynx_snapshot verwenden", code="limit")
            first = self.request("project.read", {
                "snapshotId": snapshot_id, "expectedDocumentHash": doc_hash,
                "offset": int(first["nextOffset"]), "limit": page_limit})
            chunks.append(base64.b64decode(first["data"]))
            pages += 1
        blob = b"".join(chunks)
        if len(blob) != total or total > DOC_MAX_BYTES:
            raise ProtocolError(f"snapshot größe {len(blob)} != totalBytes {total}")
        if hashlib.sha256(blob).hexdigest() != doc_hash:
            raise ProtocolError("documentHash-Verifikation fehlgeschlagen")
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
        raise ProtocolError("frame über Tiefe-Limit")
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(data) + 1 > max_frame:
        raise ProtocolError("frame über Größenlimit")
    sock.sendall(data + b"\n")


def _recv_line(sock: socket.socket, max_frame: int, max_depth: int) -> dict:
    buf = bytearray()
    while True:
        b = sock.recv(65536)
        if not b:
            raise ProtocolError("Verbindung vor Frame-Ende geschlossen")
        buf.extend(b)
        if b"\n" in buf:
            _, _, rest = buf.partition(b"\n")
            if rest:
                raise ProtocolError("mehr als ein Frame pro Verbindung empfangen")
            break
        if len(buf) > max_frame:
            raise ProtocolError("frame über Größenlimit")
    if len(buf) > max_frame:
        raise ProtocolError("frame über Größenlimit")
    try:
        obj = json.loads(buf.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"kein gültiges UTF-8 JSON: {exc}") from exc
    if not isinstance(obj, dict) or _json_depth(obj, max_depth) > max_depth:
        raise ProtocolError("frame kein Objekt / über Tiefenlimit")
    return obj
