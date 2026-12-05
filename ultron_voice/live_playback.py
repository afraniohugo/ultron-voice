"""Bounded playback on an explicitly selected WinMM device. No default device."""
from __future__ import annotations
import ctypes as C,io,os,pathlib,tempfile,threading,time,wave
from ctypes import wintypes as W
from types import SimpleNamespace
from .gameguard import game_active
from .audio_turns import audio_turns
from .live_audio import device_lease
from .sapi import SapiTTS
class Caps(C.Structure):
    _fields_=[("wMid",W.WORD),("wPid",W.WORD),("version",W.DWORD),("name",W.WCHAR*32),
              ("formats",W.DWORD),("channels",W.WORD),("reserved",W.WORD),("support",W.DWORD)]
class Format(C.Structure):
    _fields_=[("tag",W.WORD),("channels",W.WORD),("rate",W.DWORD),("avg",W.DWORD),
              ("align",W.WORD),("bits",W.WORD),("extra",W.WORD)]
class Header(C.Structure):
    _fields_=[("data",C.c_void_p),("length",W.DWORD),("recorded",W.DWORD),("user",C.c_size_t),
              ("flags",W.DWORD),("loops",W.DWORD),("next",C.c_void_p),("reserved",C.c_size_t)]
def api():
    if os.name!="nt":raise RuntimeError("WINDOWS_AUDIO_REQUIRED")
    lib=C.WinDLL("winmm")
    lib.waveOutOpen.argtypes=[C.POINTER(C.c_void_p),W.UINT,C.POINTER(Format),C.c_size_t,C.c_size_t,W.DWORD]
    for name in ("waveOutPrepareHeader","waveOutWrite","waveOutUnprepareHeader"):
        getattr(lib,name).argtypes=[C.c_void_p,C.POINTER(Header),W.UINT]
    for name in ("waveOutReset","waveOutClose"):getattr(lib,name).argtypes=[C.c_void_p]
    lib.waveOutGetDevCapsW.argtypes=[C.c_size_t,C.POINTER(Caps),W.UINT]
    return lib
def output_devices():
    lib=api();result=[]
    for i in range(lib.waveOutGetNumDevs()):
        c=Caps()
        if lib.waveOutGetDevCapsW(i,C.byref(c),C.sizeof(c))==0:result.append({"id":i,"name":c.name})
    return result
def play_wav(data,device,*,consent=False,cancel=None):
    if consent is not True:raise ValueError("AUDIO_EXPLICIT_CONSENT_REQUIRED")
    if not isinstance(device,str) or not device:raise ValueError("AUDIO_EXPLICIT_DEVICE_REQUIRED")
    if not isinstance(data,bytes) or not 44<len(data)<=4*1024*1024:raise ValueError("AUDIO_WAV_LIMIT")
    choices=[d for d in output_devices() if d["name"]==device]
    if len(choices)!=1:raise ValueError("AUDIO_EXPLICIT_DEVICE_REQUIRED")
    cancel=cancel or threading.Event()
    with wave.open(io.BytesIO(data),"rb") as w:
        ch,sw,rate,n,kind=w.getnchannels(),w.getsampwidth(),w.getframerate(),w.getnframes(),w.getcomptype()
        if kind!="NONE" or sw!=2 or ch not in (1,2) or rate not in (16000,22050,24000,44100,48000) or not 0<n/rate<=30:
            raise ValueError("AUDIO_PCM_FORMAT_REQUIRED")
        pcm=w.readframes(n)
    if len(pcm)!=n*ch*sw:raise ValueError("AUDIO_TRUNCATED_WAV")
    with device_lease(),audio_turns.lease("playback",consent=True):
        if cancel.is_set():raise RuntimeError("AUDIO_CANCELLED")
        fmt=Format(1,ch,rate,rate*ch*sw,ch*sw,16,0);buf=C.create_string_buffer(pcm);hdr=Header(C.addressof(buf),len(pcm),0,0,0,0,None,0)
        lib=api();handle=C.c_void_p();prepared=False
        code=lib.waveOutOpen(C.byref(handle),choices[0]["id"],C.byref(fmt),0,0,0)
        if code:raise RuntimeError("AUDIO_OUTPUT_OPEN_FAILED")
        try:
            if lib.waveOutPrepareHeader(handle,C.byref(hdr),C.sizeof(hdr)):raise RuntimeError("AUDIO_OUTPUT_PREPARE_FAILED")
            prepared=True
            if lib.waveOutWrite(handle,C.byref(hdr),C.sizeof(hdr)):raise RuntimeError("AUDIO_OUTPUT_WRITE_FAILED")
            deadline=time.monotonic()+n/rate+5;guard_at=0
            while not hdr.flags&1:
                if cancel.is_set():raise RuntimeError("AUDIO_CANCELLED")
                now=time.monotonic()
                if now>deadline:raise RuntimeError("AUDIO_PLAYBACK_TIMEOUT")
                if now>=guard_at:
                    if game_active():raise RuntimeError("GAMEGUARD_ACTIVE")
                    guard_at=now+.5
                time.sleep(.02)
        finally:
            reset=lib.waveOutReset(handle)
            unprepare=lib.waveOutUnprepareHeader(handle,C.byref(hdr),C.sizeof(hdr)) if prepared else 0
            close=lib.waveOutClose(handle)
            if reset or unprepare or close:raise RuntimeError("AUDIO_OUTPUT_CLEANUP_FAILED")
    return {"state":"PLAYED","output_device":device,"duration_s":round(n/rate,3),"cleanup_confirmed":True}
def speak_reply(text,voice,device,*,consent=False,cancel=None):
    if consent is not True:raise ValueError("AUDIO_EXPLICIT_CONSENT_REQUIRED")
    if not isinstance(text,str) or not 1<=len(text.strip())<=280:raise ValueError("AUDIO_REPLY_LIMIT")
    if game_active():raise RuntimeError("GAMEGUARD_ACTIVE")
    with tempfile.TemporaryDirectory(prefix="ultron_voice_reply_") as folder:
        out=pathlib.Path(folder)/"reply.wav"
        SapiTTS().synthesize(text,out,SimpleNamespace(model=voice))
        return {**play_wav(out.read_bytes(),device,consent=True,cancel=cancel),"engine":"Windows_SAPI_CPU","scope":"fast_conversation_reply_not_neural_narration"}
