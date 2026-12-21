import io
import threading

import pytest

from ultron_voice import stream_capture as sc


class FakeProc:
    def __init__(self, data):
        self.stdout = io.BytesIO(data)
        self.returncode = None

    def poll(self):
        return self.returncode

    def kill(self):
        self.returncode = -9

    def wait(self, timeout=None):
        if self.returncode is None:
            self.returncode = 0
        return self.returncode


class FakeEngine:
    def __init__(self):
        self.blocks = 0

    def transcribe_stream(self, blocks, language="pt"):
        for block in blocks:
            self.blocks += 1
            yield {"type": "partial", "text": f"parcial {self.blocks}"}
        yield {"type": "final", "text": "olá mundo"}


def _pcm(amplitude, frames):
    import array
    return array.array("h", [amplitude] * (frames * 320)).tobytes()


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sc, "game_active", lambda: False)
    monkeypatch.setattr("ultron_voice.audio_turns.game_active", lambda: False)


def test_silence_returns_no_speech():
    engine = FakeEngine()
    out = sc.capture_and_transcribe(
        "F11", max_seconds=3, consent=True,
        popen_factory=lambda command: FakeProc(bytes(320 * 2 * 20)),
        engine_factory=lambda: engine,
    )
    assert out["state"] == "NO_SPEECH" and out["transcript"] == ""
    assert out["raw_audio_persisted"] is False


def test_speech_then_silence_ends_turn_and_transcribes():
    levels, partials = [], []
    engine = FakeEngine()
    data = _pcm(3000, 20) + bytes(320 * 2 * 60)
    out = sc.capture_and_transcribe(
        "F11", max_seconds=5, silence_ms=800, consent=True,
        on_level=levels.append, on_partial=partials.append,
        popen_factory=lambda command: FakeProc(data),
        engine_factory=lambda: engine,
    )
    assert out["state"] == "TRANSCRIBED" and out["transcript"] == "olá mundo"
    assert levels and partials and engine.blocks > 0
    assert out["duration_s"] < 5  # stopped at silence, not at the deadline


def test_cancel_and_gameguard_stop_before_capture(monkeypatch):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(sc.CaptureError, match="CANCELLED"):
        sc.capture_and_transcribe("F11", consent=True, cancel=cancel)
    monkeypatch.setattr(sc, "game_active", lambda: True)
    with pytest.raises(sc.CaptureError, match="GAMEGUARD"):
        sc.capture_and_transcribe("F11", consent=True)


def test_explicit_consent_and_device_are_required():
    with pytest.raises(sc.CaptureError, match="CONSENT"):
        sc.capture_and_transcribe("F11", consent=False)
    with pytest.raises(sc.CaptureError, match="DEVICE"):
        sc.capture_and_transcribe("default", consent=True)


def test_asr_failure_is_reported_without_claiming_a_transcript():
    def broken_engine():
        raise RuntimeError("model missing")

    out = sc.capture_and_transcribe(
        "F11", max_seconds=3, consent=True,
        popen_factory=lambda command: FakeProc(_pcm(3000, 20) + bytes(320 * 2 * 60)),
        engine_factory=broken_engine,
    )
    assert out["state"] == "ASR_ERROR" and out["code"] == "RuntimeError"
    assert out["transcript"] == ""

