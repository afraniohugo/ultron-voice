"""Fail-closed local process snapshot for Voice GameGuard, without tasklist latency."""
from __future__ import annotations
import os
_GAME_NAMES={"cod.exe","warzone.exe","modernwarfare.exe","cod23.exe"}
def _windows_game_active():
    import ctypes as C
    from ctypes import wintypes as W
    class Entry(C.Structure):
        _fields_=[("size",W.DWORD),("usage",W.DWORD),("pid",W.DWORD),("heap",C.c_size_t),
                  ("module",W.DWORD),("threads",W.DWORD),("parent",W.DWORD),("priority",W.LONG),
                  ("flags",W.DWORD),("name",W.WCHAR*260)]
    k=C.WinDLL("kernel32",use_last_error=True)
    k.CreateToolhelp32Snapshot.argtypes=[W.DWORD,W.DWORD];k.CreateToolhelp32Snapshot.restype=C.c_void_p
    k.Process32FirstW.argtypes=[C.c_void_p,C.POINTER(Entry)];k.Process32FirstW.restype=W.BOOL
    k.Process32NextW.argtypes=[C.c_void_p,C.POINTER(Entry)];k.Process32NextW.restype=W.BOOL
    k.CloseHandle.argtypes=[C.c_void_p];k.CloseHandle.restype=W.BOOL
    handle=k.CreateToolhelp32Snapshot(2,0)
    if handle is None or handle==C.c_void_p(-1).value:raise OSError("snapshot unavailable")
    result=False
    try:
        e=Entry();e.size=C.sizeof(e)
        if not k.Process32FirstW(handle,C.byref(e)):raise OSError("process enumeration unavailable")
        while True:
            if e.name.strip().casefold() in _GAME_NAMES:
                result=True;break
            if not k.Process32NextW(handle,C.byref(e)):
                if C.get_last_error()!=18:raise OSError("process enumeration failed")
                break
    finally:
        if not k.CloseHandle(handle):raise OSError("snapshot cleanup failed")
    return result
def game_active()->bool:
    if os.name!="nt":return False
    try:return _windows_game_active()
    except Exception:return True
