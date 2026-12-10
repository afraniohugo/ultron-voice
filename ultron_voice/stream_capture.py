"""VAD-bounded streaming capture with concurrent local ASR.

Reads PCM16 mono 16 kHz from the explicit DirectShow device, ends the turn on
silence, and feeds the captured blocks to the existing Vosk engine while the
microphone is still open, so partial transcripts reach the UI in real time.
Raw audio stays in memory; nothing is written to disk.

No continuous listening and no full-duplex AEC: one bounded turn per call,
under the existing host-wide device lease and GameGuard checks.
"""
from __future__ import annotations

import queue
import subprocess
import threading
import time
from pathlib import Path

from .audio_turns import audio_turns
from .gameguard import game_active
from .live_audio import device_lease, metrics
from .vad import EnergyVad

FFMPEG = Path(r"E:\IA LOCAL\tools\media-bin\ffmpeg.exe")
FRAME_BYTES = 640          # 20 ms of 16 kHz PCM16 mono
ASR_BLOCK = 3200          # 100 ms per ASR block
MAX_CAPTURE_SECONDS = 20


class CaptureError(RuntimeError):
    pass


def _validate(device: str, max_seconds: int) -> None:
    if (not isinstance(device, str) or not device.strip() or len(device) > 200
            or device.casefold().strip() in ("default", "auto", "none")
            or any(ord(c) < 32 or c in ':="\\' for c in device)):
        raise CaptureError("AUDIO_EXPLICIT_DEVICE_REQUIRED")
    if type(max_seconds) is not int or not 2 <= max_seconds <= MAX_CAPTURE_SECONDS:
        raise CaptureError("AUDIO_CAPTURE_LIMIT")


def _command(device: str) -> list[str]:
    ffmpeg = str(FFMPEG) if FFMPEG.is_file() else "ffmpeg"
    return [ffmpeg, "-hide_banner", "-nostdin", "-v", "error",
            "-f", "dshow", "-i", "audio=" + device,
            "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le",
            "-f", "s16le", "pipe:1"]


def _default_engine():
    from backend.engine.asr.vosk_engine import VoskEngine
    return VoskEngine()


def _default_popen(command):
    return subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def _offer(target: queue.Queue, item, cancel: threading.Event, *,
           dead: threading.Event | None = None, force: bool = False) -> None:
    while True:
        if dead is not None and dead.is_set() and not force:
            return
        try:
            target.put(item, timeout=0.1)
            return
        except queue.Full:
            if cancel.is_set() and not force:
                return
            if force:
                try:
                    target.get_nowait()
                except queue.Empty:
                    pass


def _safe_metrics(pcm: bytes) -> dict:
    if not pcm or len(pcm) % 2:
        return {"peak_dbfs": -96.0, "voice_activity_frames": 0,
                "clipped_samples": 0, "duration_s": 0.0,
                "vad": "bounded_energy_detector"}
    return metrics(pcm)


def capture_and_transcribe(
    device: str,
    *,
    max_seconds: int = 15,
    silence_ms: int = 800,
    min_speech_ms: int = 300,
    consent: bool = False,
    cancel: threading.Event | None = None,
    on_level=None,
    on_partial=None,
    popen_factory=_default_popen,
    engine_factory=_default_engine,
) -> dict:
    """One bounded voice turn; returns a transcript plus honest metrics."""
    if consent is not True:
        raise CaptureError("AUDIO_EXPLICIT_CONSENT_REQUIRED")
    _validate(device, max_seconds)
    if not 200 <= silence_ms <= 3000 or not 100 <= min_speech_ms <= 2000:
        raise CaptureError("AUDIO_INVALID_ENDPOINTING")
    if game_active():
        raise CaptureError("GAMEGUARD_ACTIVE")
    cancel = cancel or threading.Event()
    if cancel.is_set():
        raise CaptureError("AUDIO_CANCELLED")
    vad = EnergyVad(hangover_ms=200, min_speech_ms=min_speech_ms)
    pcm = bytearray()
    speech_frames = 0
    blocks: queue.Queue = queue.Queue(maxsize=400)
    asr_errors: list[str] = []
    asr_dead = threading.Event()
    finals: list[str] = []
    partials = 0

    def asr_worker() -> None:
        nonlocal partials
        try:
            engine = engine_factory()

            def source():
                while True:
                    block = blocks.get()
                    if block is None:
                        return
                    if cancel.is_set():
                        raise CaptureError("AUDIO_CANCELLED")
                    yield block

            for event in engine.transcribe_stream(source(), language="pt"):
                if not isinstance(event, dict):
                    continue
                if event.get("type") == "final" and isinstance(event.get("text"), str):
                    if event["text"].strip():
                        finals.append(event["text"].strip())
                elif event.get("type") == "partial":
                    partials += 1
                    if on_partial is not None and isinstance(event.get("text"), str):
                        try:
                            on_partial(event["text"])
                        except Exception:
                            pass
        except Exception as exc:
            asr_errors.append("ASR_CANCELLED" if isinstance(exc, CaptureError)
                              else type(exc).__name__)
            asr_dead.set()

    worker = threading.Thread(target=asr_worker, name="ultron-voice-asr", daemon=True)
    worker.start()
    proc = None
    speech_started = False
    asr_pending = bytearray()
    deadline = time.monotonic() + max_seconds
    try:
        with device_lease(), audio_turns.lease("capture", consent=True):
            proc = popen_factory(_command(device))
            stdout = proc.stdout
            if stdout is None:
                raise CaptureError("AUDIO_CAPTURE_FAILED")
            guard_at = time.monotonic() + 0.5
            last_voiced = 0
            pending = bytearray()
            while True:
                if cancel.is_set():
                    raise CaptureError("AUDIO_CANCELLED")
                now = time.monotonic()
                if now >= deadline:
                    break
                if now >= guard_at:
                    if game_active():
                        raise CaptureError("GAMEGUARD_ACTIVE")
                    guard_at = now + 0.5
                chunk = stdout.read(FRAME_BYTES - len(pending))
                if not chunk:
                    break
                pending.extend(chunk)
                if len(pending) < FRAME_BYTES:
                    continue
                block = bytes(pending[:FRAME_BYTES])
                del pending[:FRAME_BYTES]
                pcm.extend(block)
                asr_pending.extend(block)
                if len(asr_pending) >= ASR_BLOCK:
                    _offer(blocks, bytes(asr_pending[:ASR_BLOCK]), cancel, dead=asr_dead)
                    del asr_pending[:ASR_BLOCK]
                for frame in vad.process(block):
                    if frame.speech:
                        speech_started = True
                        last_voiced = 0
                        speech_frames += 1
                    else:
                        last_voiced += vad.frame_ms
                    if on_level is not None:
                        try:
                            on_level({"rms": frame.rms, "speech": frame.speech,
                                      "noise_floor": frame.noise_floor})
                        except Exception:
                            pass
                if speech_started and last_voiced >= silence_ms:
                    break
    finally:
        if proc is not None:
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
            if proc.stdout is not None:
                proc.stdout.close()
        if asr_pending:
            _offer(blocks, bytes(asr_pending), cancel, force=True)
        _offer(blocks, None, cancel, force=True)
        worker.join(timeout=30)
    if cancel.is_set():
        raise CaptureError("AUDIO_CANCELLED")
    if not pcm:
        raise CaptureError("AUDIO_CAPTURE_FAILED")
    base = {"input_device": device, "raw_audio_persisted": False,
            "continuous_capture": False, "echo_control": "half_duplex",
            **_safe_metrics(bytes(pcm))}
    if not speech_started:
        return {"state": "NO_SPEECH", "transcript": "", **base}
    if asr_errors:
        return {"state": "ASR_ERROR", "code": asr_errors[0], "transcript": "",
                "partials": partials, **base}
    transcript = " ".join(finals).strip()
    return {"state": "TRANSCRIBED" if transcript else "SPEECH_UNRECOGNIZED",
            "transcript": transcript, "partials": partials,
            "speech_frames": speech_frames, **base}


__all__ = ["capture_and_transcribe", "CaptureError", "MAX_CAPTURE_SECONDS"]
