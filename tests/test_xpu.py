import pytest
pytestmark = pytest.mark.integration

import torch
print('torch version:', torch.__version__)
print('torch.xpu available:', hasattr(torch, 'xpu') and torch.xpu.is_available())
try:
    import intel_extension_for_pytorch as ipex
    print('ipex version:', ipex.__version__)
except ImportError as e:
    print('ipex available:', False, e)