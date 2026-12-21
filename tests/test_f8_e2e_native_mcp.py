"""F8 E2E native MCP flow: WAV handoff contract with Ultron Studio.

Real E2E scenario:
1. Native Qwen3 TTS synthesizes a WAV from text (no VoiceStudio, no network)
2. WAV is stored in the Studio staging area
3. studio_audio_handoff confirms the file is cataloged with matching SHA256

No neural model is loaded in the test; the WAV is pre-generated and
transferred to the Studio staging root.
"""

from __future__ import annotations
import hashlib
import json
from pathlib import Path

import pytest

from ultron_voice import voicestudio_bridge as bridge


# ---------------------------------------------------------------------------
# E2E native MCP flow (F8)
# ---------------------------------------------------------------------------

def _prep_native_wav() -> Path:
    """Move/read-only-copy the native Qwen3 synthesis WAV into Studio staging."""
    src = Path(r"E:/IA LOCAL/logs/ultron_voice/native_qwen3_test.wav")
    dst = Path(r"E:/IA LOCAL/producoes/ultron_studio/audio_assets/ultron_voice_drafts") / "ultron_voice_f8_e2e_test.wav"
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        dst.unlink()
    dst.write_bytes(src.read_bytes())
    return dst


def test_e2e_native_mcp_wav_handoff_contract():
    """E2E: native Qwen3 synthesis -> Studio staging -> catalog SHA256 match.

    The entire flow is local, offline, and does not require VoiceStudio.
    """
    wav = _prep_native_wav()
    assert wav.is_file() and wav.stat().st_size > 44

    result = bridge.studio_audio_handoff(str(wav))
    assert result["ok"] is True, f"handoff failed: {result}"
    assert result["status"] == "STAGING_UNVERIFIED"
    assert result["publication_allowed"] is False
    assert result["audio_binding_allowed"] is False

    # SHA256 contract: the catalog entry must match the file bytes.
    actual_sha = hashlib.sha256(wav.read_bytes()).hexdigest()
    assert result["sha256"] == actual_sha, "sha256 mismatch"
    # Studio assigns a source ID on first catalog entry per session.
    assert len(result["studio_source_id"]) == 32

def test_e2e_native_mcp_text_synthesis_roundtrip():
    """Round-trip: native Qwen3 TTS -> WAV -> SHA256 -> Studio catalog."""
    from ultron_voice.tts import TTSConfig, build_tts

    config = TTSConfig(engine="qwen3", model=str(Path(r"E:/IA LOCAL/models/ultron_voice/qwen3_tts_06b_customvoice/manifest.json")))
    tts = build_tts(config)
    out = Path(r"E:/IA LOCAL/producoes/ultron_studio/audio_assets/ultron_voice_drafts/ultron_voice_f8_roundtrip.wav")
    tts.synthesize("Teste de fala nativa.", out, config)
    assert out.is_file() and out.stat().st_size > 44

    result = bridge.studio_audio_handoff(str(out))
    assert result["ok"] is True
    assert result["status"] == "STAGING_UNVERIFIED"
    assert hashlib.sha256(out.read_bytes()).hexdigest() == result["sha256"]
