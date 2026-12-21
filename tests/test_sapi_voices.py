from types import SimpleNamespace

import pytest

from ultron_voice import sapi


@pytest.fixture(autouse=True)
def _clear_cache(monkeypatch):
    monkeypatch.setattr(sapi, "_VOICE_CACHE", None)
    monkeypatch.setattr(sapi, "_VOICE_CACHE_AT", 0.0)


def test_installed_voices_parses_and_caches(monkeypatch):
    calls = []
    # Exercise the real Windows enumeration path on any CI OS: only the platform
    # gate is simulated, the parsing/caching logic under test runs unchanged.
    monkeypatch.setattr(sapi.os, "name", "nt")

    def fake_run(*args, **kwargs):
        calls.append(1)
        return SimpleNamespace(returncode=0,
                               stdout="Microsoft Maria Desktop|pt-BR\nMicrosoft Zira|en-US\n")

    monkeypatch.setattr(sapi.subprocess, "run", fake_run)
    voices = sapi.installed_voices()
    assert [v["name"] for v in voices] == ["Microsoft Maria Desktop", "Microsoft Zira"]
    sapi.installed_voices()
    assert len(calls) == 1  # cached, no second process


def test_enumeration_failure_is_a_stable_code(monkeypatch):
    monkeypatch.setattr(sapi.os, "name", "nt")
    monkeypatch.setattr(sapi.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))
    with pytest.raises(RuntimeError, match="ENUMERATION_FAILED"):
        sapi.installed_voices(refresh=True)
