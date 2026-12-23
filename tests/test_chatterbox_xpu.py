import pytest
pytestmark = pytest.mark.integration

import sys
sys.path.insert(0, r"E:\IA LOCAL\tools\ultron_voice_chatterbox\space_src\chatterbox\src")
from chatterbox.tts import ChatterboxTTS
import torch

print("Loading Chatterbox on XPU...")
model = ChatterboxTTS.from_local(r"E:\IA LOCAL\models\ultron_voice\chatterbox_ptbr", "xpu")
print("Model loaded on:", next(model.model.parameters()).device if hasattr(model, 'model') else 'unknown')

import time
start = time.time()
wav = model.generate(
    "Teste de aceleracao GPU com Intel Arc B580.",
    audio_prompt_path=r"E:\IA LOCAL\logs\ultron_voice\neural_f3_20261122\qwen3_ptbr_lab.wav",
    language_id="pt",
    exaggeration=0.55,
    cfg_weight=0.4,
    temperature=0.8,
)
elapsed = time.time() - start
audio = wav.squeeze(0).detach().to("cpu").numpy()
print(f'Generated {len(audio)} samples in {elapsed:.2f}s')
print(f'RTF: {elapsed / (len(audio) / 24000):.2f}')
print(f'Sample rate: {model.sr}')