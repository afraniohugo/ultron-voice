"""Streaming voice-activity detection over bounded PCM16 mono frames.

Pure DSP in memory: no device, no model, no file. The detector adapts to a
steady noise floor and applies a hangover so short pauses do not end a turn.
It is a gate for capture, not a speaker-identification or AEC component.
"""
from __future__ import annotations

import array
import math
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class VadFrame:
    speech: bool
    voiced: bool
    rms: float
    noise_floor: float
    voiced_ms: int
    quiet_ms: int


class EnergyVad:
    """Adaptive energy detector with hangover and minimum speech duration."""

    def __init__(
        self,
        *,
        sample_rate: int = 16000,
        frame_ms: int = 20,
        speech_factor: float = 3.0,
        min_rms: float = 120.0,
        hangover_ms: int = 320,
        min_speech_ms: int = 120,
        noise_adapt: float = 0.05,
    ) -> None:
        if sample_rate not in (8000, 16000, 22050, 24000, 44100, 48000):
            raise ValueError("VAD_INVALID_SAMPLE_RATE")
        if not 10 <= frame_ms <= 100 or frame_ms % 10:
            raise ValueError("VAD_INVALID_FRAME")
        if speech_factor < 1.2 or min_rms < 1 or not 0 < noise_adapt <= 1:
            raise ValueError("VAD_INVALID_TUNING")
        if hangover_ms < 0 or min_speech_ms < 0:
            raise ValueError("VAD_INVALID_TIMING")
        self.sample_rate = sample_rate
        self.frame_samples = sample_rate * frame_ms // 1000
        self.frame_ms = frame_ms
        self.speech_factor = speech_factor
        self.min_rms = min_rms
        self.hangover_ms = hangover_ms
        self.min_speech_ms = min_speech_ms
        self.noise_adapt = noise_adapt
        self._pending = bytearray()
        self._noise: float | None = None
        self._voiced_ms = 0
        self._quiet_ms = 0
        self._hangover_left = 0

    def reset(self) -> None:
        self._pending.clear()
        self._noise = None
        self._voiced_ms = 0
        self._quiet_ms = 0
        self._hangover_left = 0

    @property
    def noise_floor(self) -> float:
        return self._noise or 0.0

    def process(self, pcm: bytes) -> list[VadFrame]:
        if not isinstance(pcm, (bytes, bytearray)) or len(pcm) % 2:
            raise ValueError("VAD_INVALID_PCM")
        self._pending.extend(pcm)
        frame_bytes = self.frame_samples * 2
        frames: list[VadFrame] = []
        while len(self._pending) >= frame_bytes:
            chunk = bytes(self._pending[:frame_bytes])
            del self._pending[:frame_bytes]
            frames.append(self._analyse(chunk))
        return frames

    def _analyse(self, chunk: bytes) -> VadFrame:
        samples = array.array("h")
        samples.frombytes(chunk)
        if sys.byteorder != "little":
            samples.byteswap()
        rms = math.sqrt(sum(float(x) * x for x in samples) / len(samples))
        if self._noise is None:
            # Calibrate conservatively: a loud first frame is usually speech,
            # not the noise floor, so never let it raise the threshold above
            # the detector's minimum.
            self._noise = max(1.0, min(rms, self.min_rms))
        threshold = max(self.min_rms, self._noise * self.speech_factor)
        voiced = rms >= threshold
        if voiced:
            self._voiced_ms += self.frame_ms
            self._quiet_ms = 0
            self._hangover_left = self.hangover_ms
        else:
            self._quiet_ms += self.frame_ms
            self._hangover_left = max(0, self._hangover_left - self.frame_ms)
            self._noise = (1 - self.noise_adapt) * self._noise + self.noise_adapt * rms
        speech = voiced or self._hangover_left > 0
        if speech and self._voiced_ms < self.min_speech_ms:
            # Short clicks stay out of the turn until minimum speech is met.
            speech = False
        return VadFrame(
            speech=speech,
            voiced=voiced,
            rms=round(rms, 2),
            noise_floor=round(self._noise, 2),
            voiced_ms=self._voiced_ms,
            quiet_ms=self._quiet_ms,
        )


__all__ = ["EnergyVad", "VadFrame"]
