"""Stub para perth que fornece PerthImplicitWatermarker dummy antes do import real."""
import sys
from types import ModuleType

# Criar módulo perth stub
perth_stub = ModuleType('perth')

class _DummyWatermarker:
    def apply_watermark(self, wav, sample_rate):
        return wav

perth_stub.PerthImplicitWatermarker = _DummyWatermarker
perth_stub.Perth = object  # placeholder

# Inserir no sys.path antes do perth real
sys.modules['perth'] = perth_stub
sys.modules['perth.perth_net'] = ModuleType('perth.perth_net')
sys.modules['perth.perth_net.perth_net_implicit'] = ModuleType('perth.perth_net.perth_net_implicit')
sys.modules['perth.perth_net.perth_net_implicit.perth_watermarker'] = ModuleType('perth.perth_net.perth_net_implicit.perth_watermarker')
sys.modules['perth.perth_net.perth_net_implicit.perth_watermarker'].PerthImplicitWatermarker = _DummyWatermarker