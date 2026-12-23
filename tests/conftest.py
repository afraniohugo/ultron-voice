"""All test model leases use temporary directories, never production paths."""
import pytest
from ultron_voice import model_lock

# Tests that require torch/XPU or local E:/IA LOCAL runtime are skipped in CI.
_TORCH_TESTS = [
    "test_xpu.py", "test_xpu_model.py", "test_chatterbox_xpu.py",
    "test_chatterbox_worker_xpu.py", "test_worker_direct.py", "test_worker_cpu.py",
]
try:
    import torch  # noqa: F401
except ImportError:
    collect_ignore = _TORCH_TESTS

@pytest.fixture(autouse=True)
def isolate_model_lock(monkeypatch, tmp_path):
    monkeypatch.setattr(model_lock, "DEFAULT_LOCK", tmp_path / "model.pid")
