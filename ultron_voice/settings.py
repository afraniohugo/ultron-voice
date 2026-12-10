"""Persisted console preferences (devices, voice, modes).

Only UI choices live here. No tokens, transcripts or audio paths with private
content. Writes are atomic and unknown keys are ignored.
"""
from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path

DEFAULT_SETTINGS = Path(os.environ.get(
    "ULTRON_VOICE_SETTINGS",
    Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "UltronVoice" / "settings.json",
))


@dataclass
class VoiceSettings:
    input_device: str = ""
    output_device: str = ""
    voice: str = ""
    continuous: bool = False
    wake_word: str = "ultron"
    allow_public_router: bool = False
    router_model: str = ""
    session_id: str = ""

    def validated(self) -> "VoiceSettings":
        for name in ("input_device", "output_device", "voice", "wake_word", "router_model",
                     "session_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or len(value) > 200:
                raise ValueError("SETTINGS_INVALID_VALUE")
        if not isinstance(self.continuous, bool) or not isinstance(self.allow_public_router, bool):
            raise ValueError("SETTINGS_INVALID_VALUE")
        return self

    def save(self, path: str | os.PathLike[str] | None = None) -> Path:
        target = Path(path) if path is not None else DEFAULT_SETTINGS
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(self.validated()), ensure_ascii=False, indent=2, sort_keys=True)
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, target)
        return target


def load_settings(path: str | os.PathLike[str] | None = None) -> VoiceSettings:
    target = Path(path) if path is not None else DEFAULT_SETTINGS
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return VoiceSettings()
    if not isinstance(raw, dict):
        return VoiceSettings()
    known = {field.name for field in fields(VoiceSettings)}
    try:
        return VoiceSettings(**{key: value for key, value in raw.items()
                                if key in known}).validated()
    except (TypeError, ValueError):
        return VoiceSettings()


__all__ = ["VoiceSettings", "load_settings", "DEFAULT_SETTINGS"]
