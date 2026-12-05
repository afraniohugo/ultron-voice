import array,threading
import pytest
from ultron_voice import live_audio as a
def test_explicit_consent_blocks_device_enumeration(monkeypatch):
    monkeypatch.setattr(a,"audio_devices",lambda:pytest.fail("device queried without consent"))
    with pytest.raises(ValueError,match="EXPLICIT_CONSENT"):a.capture_turn("F11",consent=False)
def test_only_actual_selected_device_can_capture(monkeypatch):
    monkeypatch.setattr(a,"audio_devices",lambda:{"input_devices":["F11"]})
    monkeypatch.setattr(a,"capture_pcm",lambda *x,**k:pytest.fail("capture started"))
    with pytest.raises(ValueError,match="EXPLICIT_DEVICE"):a.capture_turn("default",consent=True)
def test_gameguard_prevents_hardware_open(monkeypatch):
    monkeypatch.setattr(a,"audio_devices",lambda:{"input_devices":["F11"]})
    monkeypatch.setattr(a,"game_active",lambda:True)
    monkeypatch.setattr(a,"capture_pcm",lambda *x,**k:pytest.fail("capture started"))
    with pytest.raises(RuntimeError,match="GAMEGUARD"):a.capture_turn("F11",consent=True)
def test_cancelled_turn_does_not_capture(monkeypatch):
    monkeypatch.setattr(a,"audio_devices",lambda:{"input_devices":["F11"]})
    monkeypatch.setattr(a,"game_active",lambda:False)
    monkeypatch.setattr(a,"capture_pcm",lambda *x,**k:pytest.fail("capture started"))
    stop=threading.Event();stop.set()
    with pytest.raises(RuntimeError,match="CANCELLED"):a.capture_turn("F11",consent=True,cancel=stop)
def test_host_device_lease_cannot_be_reentered():
    with a.device_lease():
        with pytest.raises(RuntimeError,match="DEVICE_BUSY"):
            with a.device_lease():pass
    with a.device_lease():pass
def test_silence_does_not_instantiate_recognizer(monkeypatch):
    monkeypatch.setattr(a,"audio_devices",lambda:{"input_devices":["F11"]})
    monkeypatch.setattr(a,"game_active",lambda:False)
    monkeypatch.setattr(a,"capture_pcm",lambda *x,**k:bytes(64000))
    monkeypatch.setattr(a,"_model",object())
    out=a.capture_turn("F11",consent=True)
    assert out["state"]=="NO_SPEECH" and out["raw_audio_persisted"] is False
def test_clipping_and_voice_activity_are_measured():
    data=array.array("h",[32767,-32768]*16000).tobytes()
    out=a.metrics(data)
    assert out["clipped_samples"]==32000 and out["voice_activity_frames"]==100
