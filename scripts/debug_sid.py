"""CI probe: which SIDs does a GitHub Windows runner actually see? Temporary."""
import os
import subprocess
import tempfile

import ctypes as ct
from ctypes import wintypes as wt

p = os.path.join(tempfile.gettempdir(), "dbg-sid.json")
open(p, "w").write("x")
print("TEMP env:", os.environ.get("TEMP"), "| gettempdir:", tempfile.gettempdir())
advapi = ct.WinDLL("advapi32", use_last_error=True)
kernel = ct.WinDLL("kernel32", use_last_error=True)


def sid_str(sid):
    out = wt.LPWSTR()
    advapi.ConvertSidToStringSidW(sid, ct.byref(out))
    return out.value


owner, desc = ct.c_void_p(), ct.c_void_p()
r = advapi.GetNamedSecurityInfoW(p, 1, 0x1, ct.byref(owner), None, None, None, ct.byref(desc))
print("file owner sid:", sid_str(owner), "rc", r)
tok = wt.HANDLE()
advapi.OpenProcessToken(kernel.GetCurrentProcess(), 8, ct.byref(tok))
need = wt.DWORD()
advapi.GetTokenInformation(tok, 1, None, 0, ct.byref(need))
buf = ct.create_string_buffer(need.value)
advapi.GetTokenInformation(tok, 1, buf, need, ct.byref(need))
cur = ct.cast(buf, ct.POINTER(ct.c_void_p))[0]
print("token user sid:", sid_str(cur))
print("equal:", advapi.EqualSid(owner, cur))
print(subprocess.run(["whoami", "/user"], capture_output=True, text=True).stdout)
print(subprocess.run(["icacls", p], capture_output=True, text=True).stdout)
