import pytest
pytestmark = pytest.mark.integration

import sys
sys.path.insert(0, r"E:\IA LOCAL\GitHub\ultron-voice")
from ultron_voice.chatterbox_ptbr import ChatterboxPtBrTTS
from pathlib import Path
import tempfile
import time

class Config:
    model = r"E:\IA LOCAL\models\ultron_voice\chatterbox_f4_manifest.json"

engine = ChatterboxPtBrTTS()
output_path = Path(tempfile.gettempdir()) / "test_chatterbox_xpu.wav"

print("Testing Chatterbox PT-BR via worker on XPU...")
start = time.time()
result = engine.synthesize("Teste de aceleracao GPU com Intel Arc B580.", output_path, Config())
elapsed = time.time() - start
print(f"Generated: {result}")
print(f"Time: {elapsed:.2f}s")
import wave
with wave.open(str(result), "rb") as wav:
    frames = wav.getnframes()
    sr = wav.getframerate()
    duration = frames / sr
    print(f"Audio: {frames} frames, {sr} Hz, {duration:.2f}s")
    print(f"RTF: {elapsed / duration:.2f}")