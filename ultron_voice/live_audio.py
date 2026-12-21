"""Explicit finite microphone turns using the existing local Vosk runtime.
No service, continuous listening, raw-audio files, remote ASR or biometric export.
The device lease is host-wide; echo control remains half duplex, not AEC.
"""
from __future__ import annotations
import asyncio, array, json, math, os, pathlib, re, subprocess, threading
from contextlib import contextmanager
from .capture_lab import capture_pcm
from .gameguard import game_active

FFMPEG=pathlib.Path(r"E:\IA LOCAL\tools\media-bin\ffmpeg.exe")
_model=None
_model_lock=threading.Lock()

def audio_devices():
    if not FFMPEG.is_file():raise RuntimeError("FFMPEG_REQUIRED")
    r=subprocess.run([str(FFMPEG),"-hide_banner","-list_devices","true","-f","dshow","-i","dummy"],
                     capture_output=True,timeout=8,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    text=r.stderr.decode("utf-8",errors="replace")
    inputs=[line.split(chr(34))[1] for line in text.splitlines() if chr(34)+" (audio)" in line]
    from .live_playback import output_devices
    return {"input_devices":list(dict.fromkeys(inputs)),"output_devices":output_devices(),"default_selected":False,
            "continuous_capture":False,"echo_cancellation":"not_available_half_duplex"}

@contextmanager
def device_lease():
    root=pathlib.Path(os.environ.get("LOCALAPPDATA",str(pathlib.Path.home())))/"UltronVoice"/"runtime"
    root.mkdir(parents=True,exist_ok=True)
    lock_path=root/"audio-device.lock"
    from .runtime import clear_lease_owner, recover_orphan_lease, write_lease_owner
    recover_orphan_lease(lock_path)
    with lock_path.open("a+b") as f:
        f.seek(0,2)
        if f.tell()==0:f.write(b"0");f.flush()
        f.seek(0)
        if os.name=="nt":
            import msvcrt
            try:msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
            except OSError:raise RuntimeError("AUDIO_DEVICE_BUSY") from None
            try:
                write_lease_owner(lock_path)
                yield
            finally:
                clear_lease_owner(lock_path)
                f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
        else:
            import fcntl
            try:fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except OSError:raise RuntimeError("AUDIO_DEVICE_BUSY") from None
            try:
                write_lease_owner(lock_path)
                yield
            finally:
                clear_lease_owner(lock_path)
                fcntl.flock(f,fcntl.LOCK_UN)

def metrics(pcm):
    if not pcm or len(pcm)%2:raise ValueError("AUDIO_INVALID_PCM")
    samples=array.array("h");samples.frombytes(pcm)
    if __import__("sys").byteorder!="little":samples.byteswap()
    peak=max(abs(x) for x in samples)
    speech=0
    for start in range(0,len(samples)-319,320):
        frame=samples[start:start+320]
        if math.sqrt(sum(float(x)*x for x in frame)/len(frame))>180:speech+=1
    return {"peak_dbfs":round(20*math.log10(max(peak,1)/32768),2),
            "voice_activity_frames":speech,"clipped_samples":sum(abs(x)>=32760 for x in samples),
            "duration_s":round(len(samples)/16000,3),"vad":"bounded_energy_detector"}

def capture_turn(device,seconds=5,consent=False,cancel=None):
    if consent is not True:raise ValueError("AUDIO_EXPLICIT_CONSENT_REQUIRED")
    if type(seconds) is not int or not 2<=seconds<=12:raise ValueError("AUDIO_CAPTURE_LIMIT")
    if not isinstance(device,str) or device not in audio_devices()["input_devices"]:
        raise ValueError("AUDIO_EXPLICIT_DEVICE_REQUIRED")
    if game_active():raise RuntimeError("GAMEGUARD_ACTIVE")
    cancel=cancel or threading.Event()
    with device_lease():
        if cancel.is_set():raise RuntimeError("AUDIO_CANCELLED")
        pcm=capture_pcm(device,seconds=seconds,consent=True,cancel=cancel)
        info=metrics(pcm)
        result={"state":"NO_SPEECH","transcript":"","input_device":device,**info,
                "raw_audio_persisted":False,"continuous_capture":False,
                "echo_cancellation":False,"echo_control":"half_duplex"}
        if info["voice_activity_frames"]<6:return result
        global _model
        with _model_lock:
            if _model is None:
                from backend.engine.asr.vosk_engine import VoskEngine
                _model=VoskEngine()
            def blocks():
                for i in range(0,len(pcm),6400):
                    if cancel.is_set():raise RuntimeError("AUDIO_CANCELLED")
                    yield pcm[i:i+6400]
            events=_model.transcribe_stream(blocks(),language="pt")
            text=" ".join(e["text"] for e in events if e["type"]=="final").strip()
        if cancel.is_set():raise RuntimeError("AUDIO_CANCELLED")
        if len(text)>1000:raise RuntimeError("ASR_TRANSCRIPT_LIMIT")
        result.update(state="TRANSCRIBED" if text else "SPEECH_UNRECOGNIZED",transcript=text)
        return result

async def voice_audio_devices()->str:
    """List real capture devices. Select a name explicitly; never opens capture."""
    return json.dumps(await asyncio.to_thread(audio_devices),ensure_ascii=False)

async def voice_capture_turn(device:str,seconds:int=5,consent:bool=False)->str:
    """Record one explicit 2..12s pt-BR turn from the selected device, then close it.
    Requires the user's consent for this turn. Local Vosk ASR, no raw-audio file.
    Not continuous listening or full-duplex AEC. Stops on GameGuard.
    """
    return json.dumps(await asyncio.to_thread(capture_turn,device,seconds,consent),ensure_ascii=False)

async def voice_conversation_reply(text:str,voice:str,output_device:str,consent:bool=False)->str:
    """Speak one short reply on an explicitly selected output device using fast local SAPI. Requires consent; no capture or continuous listener."""
    from .live_playback import speak_reply
    return json.dumps(await asyncio.to_thread(speak_reply,text,voice,output_device,consent=consent),ensure_ascii=False)
