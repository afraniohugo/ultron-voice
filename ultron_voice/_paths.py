"""Configurable local storage paths with environment variable overrides."""
from __future__ import annotations

import os
from pathlib import Path

DEFAULT_LOCAL_ROOT = r"E:\IA LOCAL"


def local_root() -> Path:
    """Return the base local workspace root configured via ULTRON_LOCAL_ROOT."""
    return Path(os.environ.get("ULTRON_LOCAL_ROOT", DEFAULT_LOCAL_ROOT))


def env_path(env_name: str, *parts: str) -> Path:
    """Resolve a path from an explicit env var or relative to local_root()."""
    raw = os.environ.get(env_name, "").strip()
    if raw:
        return Path(raw)
    return local_root().joinpath(*parts)
