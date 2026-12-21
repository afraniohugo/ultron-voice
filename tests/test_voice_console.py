import json
import threading
import time
from types import SimpleNamespace

import pytest

from ultron_voice.settings import VoiceSettings
from ultron_voice.voice_console import VoiceApp


class FakeStore:
    def __init__(self):
        self.current = None
        self.created = 0
        self.appended = []
        self.closed = False

    def history(self, session_id, limit=1, **kwargs):
        if session_id != self.current:
            raise RuntimeError("MEMORY_UNKNOWN_SESSION")
        return []

    def session_exists(self, session_id):
        return session_id == self.current

    def new_session(self, title=None, **kwargs):
        self.created += 1
        self.current = f"session{self.created}"
        return self.current

    def append(self, session_id, role, content, **kwargs):
        self.appended.append((session_id, role, content))
        return len(self.appended)

    def messages(self, session_id):
        return []

    def sessions(self):
        return []

    def close(self):
        self.closed = True


class FakeGateway:
    def __init__(self):
        self.stopped = False
        self.calls = []

    def list_tools(self):
        return [{"name": "ultron_status"}]

    def call_tool(self, name, args):
        self.calls.append((name, args))
        return {"is_error": False, "text": json.dumps({"reply": "Olá!"}), "structured": None}

    def stop(self):
        self.stopped = True


class FakeRouter:
    def capabilities(self):
        return SimpleNamespace(models=("m",), public_only=True, private_peer="unavailable",
                               local_adapter=False, max_chars=1200, guard_blocked=False)


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setattr("ultron_voice.settings.DEFAULT_SETTINGS", tmp_path / "settings.json")
    events, played = [], []

    def capture(cancel, on_level, on_partial):
        return {"transcript": "olá ultron"}

    def synth(text, cancel):
        return b"WAV"

    def playback(wav, cancel):
        played.append(wav)
        return {"state": "PLAYED"}

    instance = VoiceApp(
        settings=VoiceSettings(voice="voz", input_device="mic", output_device="saída"),
        store=FakeStore(), gateway=FakeGateway(), router=FakeRouter(),
        emit=events.append, capture=capture, synth=synth, playback=playback,
    )
    instance.events, instance.played = events, played
    yield instance
    instance.close()


def test_wiring_creates_session_without_opening_hardware(app):
    assert app.session_id == "session1"
    assert app.settings.session_id == "session1"
    assert app.running is False


def test_full_turn_uses_brain_fallback_and_plays(app):
    assert app.start_once() is True
    deadline = time.monotonic() + 10
    while app.running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert app.played == [b"WAV"]
    assert any(e.get("kind") == "brain_fallback" for e in app.events)
    assert ("session1", "assistant", "Olá!") in app.store.appended


def test_interrupt_command_and_mute(app):
    outcome = app.handle_text("pare")
    assert outcome.kind == "interrupted"
    app.muted.set()
    assert app._play(b"WAV", threading.Event()) == {"state": "MUTED"}


def test_new_session_switches_and_persists(app):
    old = app.session_id
    new = app.new_session()
    assert new != old and app.settings.session_id == new
    assert ("session", new) in [(e.get("kind"), e.get("session_id")) for e in app.events]
