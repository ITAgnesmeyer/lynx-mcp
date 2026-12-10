"""CI probe: which SIDs does a GitHub Windows runner actually see? Temporary.

Zeigt: Wer besitzt eine frisch in %TEMP% erzeugte Datei, wer ist der Token-
User, und hilft icacls /setowner, damit unser Discovery-Check (client.py:
Eigentuemer == aktueller Benutzer) auf dem Runner durchlaeuft.
"""
import ctypes as ct
import os
import subprocess
import tempfile
from ctypes import wintypes as wt

P = os.path.join(tempfile.gettempdir(), "dbg-sid.json")
with open(P, "w", encoding="utf-8") as fh:
    fh.write("x")
print("TEMP env:", os.environ.get("TEMP"), "| gettempdir:", tempfile.gettempdir())

advapi = ct.WinDLL("advapi32", use_last_error=True)
kernel = ct.WinDLL("kernel32", use_last_error=True)


def sid_str(sid):
    out = wt.LPWSTR()
    ok = advapi.ConvertSidToStringSidW(sid, ct.byref(out))
    return out.value if ok else f"<ConvertSid rc {ct.get_last_error()}>"


def file_owner():
    owner, desc = ct.c_void_p(), ct.c_void_p()
    rc = advapi.GetNamedSecurityInfoW(P, 1, 0x1, ct.byref(owner), None, None, None,
                                      ct.byref(desc))
    print("GetNamedSecurityInfoW rc:", rc)
    return owner


tok = wt.HANDLE()
print("OpenProcessToken:", advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8,
                                                   ct.byref(tok)))
need = wt.DWORD()
advapi.GetTokenInformation(tok, 1, None, 0, ct.byref(need))
buf = (ct.c_char * need.value)()
ok = advapi.GetTokenInformation(tok, 1, buf, need, ct.byref(need))
print("GetTokenInformation:", ok)
token_user = ct.cast(buf, ct.POINTER(ct.c_void_p)).contents if ok else None

owner = file_owner()
print("file owner sid:", sid_str(owner))
print("token user sid:", sid_str(token_user) if token_user else "<none>")
print("equal:", advapi.EqualSid(owner, token_user))

who = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"],
                     capture_output=True, text=True, check=True).stdout
user_sid = who.split(",")[1].strip().strip('"')
r = subprocess.run(["icacls", P, "/setowner", f"*{user_sid}"],
                   capture_output=True, text=True, check=False)
print("setowner rc:", r.returncode, r.stdout.strip().splitlines()[-1:])
owner = file_owner()
print("owner now:", sid_str(owner))
print("equal now:", advapi.EqualSid(owner, token_user))
print(subprocess.run(["icacls", P], capture_output=True, text=True, check=True).stdout)
