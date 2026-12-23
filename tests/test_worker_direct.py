import pytest
pytestmark = pytest.mark.integration

import json
import tempfile
from pathlib import Path
import sys

request = {
    'status': 'READY_FOR_ISOLATED_LOCAL_CANARY',
    'source_model': 'Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice',
    'weights_license': 'Apache-2.0',
    'scope': 'laboratory_only',
    'language': 'Portuguese',
    'model_dir': r'E:\IA LOCAL\models\ultron_voice\qwen3_tts_06b_customvoice',
    'output': r'E:\IA LOCAL\logs\ultron_voice\test_output.wav',
    'speaker': 'Ryan',
    'text': 'Olá, teste.',
    'device': 'xpu'
}

with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False) as f:
    json.dump(request, f)
    request_file = f.name

sys.argv = ['neural_qwen_worker.py', request_file]

# Now run the worker code
exec(Path(r'E:\IA LOCAL\GitHub\ultron-voice\ultron_voice\neural_qwen_worker.py').read_text(encoding='utf-8'))