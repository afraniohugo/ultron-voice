import array
import math

import pytest

from ultron_voice.vad import EnergyVad


def _pcm(amplitude, frames, samples_per_frame=320):
    return array.array("h", [amplitude] * (frames * samples_per_frame)).tobytes()


def test_silence_is_not_speech():
    vad = EnergyVad()
    frames = vad.process(bytes(320 * 2 * 10))
    assert frames and not any(f.speech for f in frames)


def test_steady_tone_is_speech_after_minimum_duration():
    vad = EnergyVad(min_speech_ms=120)
    frames = vad.process(_pcm(3000, 10))
    assert any(f.voiced for f in frames)
    assert frames[-1].speech is True
    assert frames[-1].voiced_ms >= 120


def test_hangover_keeps_speech_then_releases():
    vad = EnergyVad(hangover_ms=100, min_speech_ms=40)
    vad.process(_pcm(3000, 5))
    tail = vad.process(bytes(320 * 2 * 20))
    assert tail[0].speech is True
    assert tail[-1].speech is False


def test_noise_floor_adapts_to_steady_noise():
    vad = EnergyVad(noise_adapt=0.2)
    first = vad.process(_pcm(200, 5))
    later = vad.process(_pcm(200, 50))
    assert later[-1].noise_floor > first[0].noise_floor


def test_impulse_shorter_than_minimum_does_not_become_speech():
    vad = EnergyVad(hangover_ms=20, min_speech_ms=200)
    frames = vad.process(_pcm(5000, 1) + bytes(320 * 2 * 5))
    assert not any(f.speech for f in frames)


def test_partial_frames_are_buffered():
    vad = EnergyVad()
    assert vad.process(_pcm(1000, 1)[:100]) == []
    frames = vad.process(_pcm(1000, 1)[100:])
    assert len(frames) == 1


def test_invalid_pcm_and_tuning_rejected():
    with pytest.raises(ValueError, match="INVALID_PCM"):
        EnergyVad().process(b"odd")
    with pytest.raises(ValueError, match="INVALID_FRAME"):
        EnergyVad(frame_ms=15)
    with pytest.raises(ValueError, match="INVALID_SAMPLE_RATE"):
        EnergyVad(sample_rate=12345)
