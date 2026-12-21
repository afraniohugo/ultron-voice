"""Fail-closed local process snapshot for Voice GameGuard, without tasklist latency."""
from __future__ import annotations
import os
import datetime as dt
import json
from pathlib import Path
import time
GUARD_ROOT=Path(os.environ.get("ULTRON_GAMEGUARD_ROOT",r"E:\IA LOCAL\services\dual_gpu_router"))
_GAME_NAMES={"cod.exe","warzone.exe","modernwarfare.exe","cod23.exe",
    "cod22-cod.exe","cod23-cod.exe","cod24-cod.exe","blackops6.exe","blackops7.exe",
    "iw9.exe","codhq.exe","codsp.exe","r5apex.exe","valorant-win64-shipping.exe",
    "fortniteclient-win64-shipping.exe","overwatch.exe","gta5.exe","cyberpunk2077.exe",
    "rocketleague.exe","eldenring.exe","starfield.exe","helldivers2.exe","gameoverlayui.exe"}

def _shared_clear(now=None):
    """The native scan never overrides shared holds, grace or stale heartbeat."""
    try:
        state=json.loads((GUARD_ROOT/"game_guard_state.json").read_text(encoding="utf-8-sig"))
        mode=json.loads((GUARD_ROOT/"mode.json").read_text(encoding="utf-8-sig"))
        heartbeat=dt.datetime.fromisoformat(state["heartbeat_utc"])
        if heartbeat.tzinfo is None:return False
        age=(time.time() if now is None else now)-heartbeat.timestamp()
        return (0<=age<=40 and state.get("game_detected") is False
                and state.get("pre_game_active") is False and state.get("mode")=="normal"
                and state.get("desired_mode")=="normal" and mode.get("mode")=="normal")
    except (OSError,ValueError,KeyError,TypeError,AttributeError,OverflowError):
        return False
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
    if not _shared_clear():return True
    try:return _windows_game_active()
    except Exception:return True
