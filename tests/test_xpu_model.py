import pytest
pytestmark = pytest.mark.integration

import torch
import intel_extension_for_pytorch as ipex
from qwen_tts import Qwen3TTSModel

model_dir = r'E:\IA LOCAL\models\ultron_voice\qwen3_tts_06b_customvoice'

print('Loading model on CPU...')
model = Qwen3TTSModel.from_pretrained(
    str(model_dir),
    device_map='cpu',
    dtype=torch.float32,
    attn_implementation='eager',
    local_files_only=True,
)

print('Model device before move:', next(model.model.parameters()).device)

# Move to XPU
print('Moving to XPU...')
model.model = model.model.to('xpu')
model.__dict__['device'] = torch.device('xpu')

print('Model device after move:', next(model.model.parameters()).device)
print('Model dict device:', model.__dict__.get('device', 'N/A'))

# Test generation
print('Testing generation...')
import time
t0 = time.time()
wavs, sr = model.generate_custom_voice(
    text='Olá, teste de velocidade.',
    language='Portuguese',
    speaker='Ryan',
)
elapsed = time.time() - t0
print(f'Generation time: {elapsed:.2f}s')
print(f'Output sample rate: {sr}')
print(f'Output length: {len(wavs[0]) if wavs else 0}')

# Check audio duration
if wavs:
    duration = len(wavs[0]) / sr
    print(f'Audio duration: {duration:.2f}s')
    print(f'RTF: {elapsed/duration:.2f}')