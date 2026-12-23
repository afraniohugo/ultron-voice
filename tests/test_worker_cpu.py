import pytest
pytestmark = pytest.mark.integration

import json
import tempfile
from pathlib import Path

# Create a test request
request = {
    "status": "READY_FOR_ISOLATED_LOCAL_CANARY",
    "source_model": "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice",
    "weights_license": "Apache-2.0",
    "scope": "laboratory_only",
    "model_dir": r"E:\IA LOCAL\models\ultron_voice\qwen3_tts_06b_customvoice",
    "runtime_python": r"E:\IA LOCAL\tools\ultron_voice_neural\.venv\Scripts\python.exe",
    "speaker": "Ryan",
    "language": "Portuguese",
    "instruct": "",
    "device": "cpu",
    "text": "Olá! Eu sou o Ultron. Estou pronto para ajudar.",
    "output": str(Path(tempfile.gettempdir()) / "test_cpu_output.wav")
}

# Write request to file
with tempfile.NamedTemporaryFile(mode='w', suffix='.json', delete=False, encoding='utf-8') as f:
    json.dump(request, f, ensure_ascii=False)
    request_file = f.name

print(f"Request file: {request_file}")
print(f"Output will be: {request['output']}")